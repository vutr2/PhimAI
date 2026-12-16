"""P02 on real PostgreSQL (RLS, runtime role) and the real ClamAV daemon.

Object storage is an in-memory fake implementing the ``ObjectStore`` port; the R2 adapter has its
own tests (test_r2_storage.py), which need the owner's dev bucket. The parser runs for real in its
sandboxed child process.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from phimai.core.config import Settings
from phimai.core.errors import ConflictError, NotFoundError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.task_names import MEMORY_INGEST_DOCUMENT
from phimai.persistence import projects as repo
from phimai.persistence.database import create_task_db_engine
from phimai.persistence.rls import user_scope
from phimai.projects.service import (
    PROCESS_UPLOAD_TASK,
    PURGE_PROJECT_TASK,
    InvalidUploadError,
    ProcessOutcome,
    ProjectService,
    ScanRetryNeededError,
    UploadProcessor,
)
from phimai.security.clamav import ClamdScanner
from phimai.security.sandbox import ParseOutput, run_parser
from phimai.security.upload_policy import FileType, UploadKind
from phimai.storage.ports import ObjectInfo, ObjectTooLargeError, SignedRequest

pytestmark = pytest.mark.integration

# The standard antivirus test string (not malware); every scanner reports it.
EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
SCRIPT = "Cảnh 1. NỘI - NHÀ MAI - ĐÊM\nMai mở cửa sổ.\n".encode()


@dataclass
class MemoryStore:
    objects: dict[str, tuple[bytes, str]] = field(default_factory=dict)
    signed: list[str] = field(default_factory=list)

    def presign_upload(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> SignedRequest:
        self.signed.append(key)
        return SignedRequest(
            method="PUT",
            url=f"https://storage.invalid/{key}?sig=fake",
            headers={"Content-Type": content_type, "Content-Length": str(size_bytes)},
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        )

    def presign_download(
        self, key: str, *, filename: str, content_type: str, ttl_seconds: int
    ) -> SignedRequest:
        assert key in self.objects
        return SignedRequest(
            method="GET",
            url=f"https://storage.invalid/{key}?sig=fake",
            headers={},
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        )

    def head(self, key: str) -> ObjectInfo | None:
        if key not in self.objects:
            return None
        data, content_type = self.objects[key]
        return ObjectInfo(size_bytes=len(data), content_type=content_type)

    def read(self, key: str, *, max_bytes: int) -> bytes:
        data = self.objects[key][0]
        if len(data) > max_bytes:
            raise ObjectTooLargeError(key)
        return data

    def write(self, key: str, data: bytes, *, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    def keys(self, area: str) -> set[str]:
        return {key for key in self.objects if key.startswith(area + "/")}


@dataclass
class Harness:
    service: ProjectService
    store: MemoryStore
    owner: AsyncEngine
    run_id: str
    engine: AsyncEngine
    scanner: ClamdScanner
    settings: Settings

    async def sent(self) -> list[TaskEnvelope]:
        """Queue messages for this test's users, in outbox order (read as the schema owner).

        The relay builds each message from its operation row; this mirrors that, without
        publishing anything.
        """
        async with self.owner.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT o.task_type, o.id, o.subject_id, o.owner_id, o.project_id "
                        "FROM outbox_events e JOIN operations o ON o.id = e.operation_id "
                        "JOIN users u ON u.id = e.owner_id WHERE u.subject LIKE :prefix "
                        "ORDER BY e.id"
                    ),
                    {"prefix": f"{self.run_id}%"},
                )
            ).all()
        return [
            TaskEnvelope(
                task_type=r[0], operation_id=r[1], job_id=r[2], tenant_id=r[3], project_id=r[4]
            )
            for r in rows
        ]

    def processor(
        self,
        parser: Callable[[FileType, bytes], ParseOutput] = run_parser,
        scanner: ClamdScanner | None = None,
    ) -> UploadProcessor:
        return UploadProcessor(self.engine, self.store, scanner or self.scanner, parser)

    async def upload(
        self,
        user: UUID,
        project: UUID,
        data: bytes,
        *,
        kind: UploadKind = UploadKind.SCRIPT,
        filename: str = "kich-ban.txt",
        content_type: str = "text/plain",
        stored_type: str | None = None,
    ) -> UUID:
        """Create the upload, put the bytes where the client would, and confirm it."""
        ticket = await self.service.create_upload(
            user,
            project,
            kind=kind,
            filename=filename,
            content_type=content_type,
            size_bytes=len(data),
        )
        self.store.write(
            ticket.upload.quarantine_key, data, content_type=stored_type or content_type
        )
        await self.service.complete_upload(user, project, ticket.upload.id)
        return ticket.upload.id


@pytest.fixture
def scanner(settings: Settings) -> ClamdScanner:
    if settings.clamav_host is None:
        pytest.fail("PHIMAI_CLAMAV_HOST is required: start the clamav compose service")
    scanner = ClamdScanner(settings.clamav_host, settings.clamav_port, 30)
    assert scanner.ping(), "ClamAV is not answering; wait for the clamav service to be healthy"
    return scanner


@pytest.fixture
def harness(
    runtime: AsyncEngine,
    owner: AsyncEngine,
    run_id: str,
    scanner: ClamdScanner,
    settings: Settings,
) -> Harness:
    store = MemoryStore()
    service = ProjectService(runtime, store)
    return Harness(service, store, owner, run_id, runtime, scanner, settings)


def in_new_loop(harness: Harness, work: Callable[[AsyncEngine], Awaitable[None]]) -> None:
    """Run DB work from the parser thread (its own event loop, so its own unpooled engine)."""

    async def run() -> None:
        engine = create_task_db_engine(harness.settings)
        try:
            await work(engine)
        finally:
            await engine.dispose()

    asyncio.run(run())


async def _status(harness: Harness, user: UUID, project: UUID, upload: UUID) -> str:
    return (await harness.service.get_upload(user, project, upload)).status


# ---- isolation -------------------------------------------------------------------------------


async def test_other_user_sees_nothing(harness: Harness, two_users: tuple[UUID, UUID]) -> None:
    alice, bob = two_users
    svc = harness.service
    project = await svc.create_project(alice, "  Phim của Alice ")
    assert project.title == "Phim của Alice"
    upload = await harness.upload(alice, project.id, SCRIPT)
    assert await harness.processor().process((await harness.sent())[-1]) is ProcessOutcome.READY
    asset_id = (await svc.get_project(alice, project.id)).assets[0].id

    assert await svc.list_projects(bob) == []
    attempts = [
        svc.get_project(bob, project.id),
        svc.delete_project(bob, project.id),
        svc.get_upload(bob, project.id, upload),
        svc.complete_upload(bob, project.id, upload),
        svc.download(bob, asset_id),
        svc.create_upload(
            bob,
            project.id,
            kind=UploadKind.SCRIPT,
            filename="x.txt",
            content_type="text/plain",
            size_bytes=3,
        ),
    ]
    for attempt in attempts:
        with pytest.raises(NotFoundError):
            await attempt
    # Alice is unaffected.
    assert (await svc.get_project(alice, project.id)).project.status == "active"
    assert (await svc.download(alice, asset_id)).method == "GET"


async def test_rls_blocks_direct_sql_across_users(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    project = await harness.service.create_project(alice, "A")
    await harness.upload(alice, project.id, SCRIPT)
    await harness.processor().process((await harness.sent())[-1])
    async with user_scope(harness.engine, bob) as conn:
        for table in ("projects", "project_versions", "uploads", "assets", "documents"):
            count = (
                await conn.execute(
                    text(f"SELECT count(*) FROM {table} WHERE project_id = :p"),  # noqa: S608
                    {"p": project.id},
                )
                if table != "projects"
                else await conn.execute(
                    text("SELECT count(*) FROM projects WHERE id = :p"), {"p": project.id}
                )
            ).scalar_one()
            assert count == 0, table
    # Bob cannot write into Alice's project even with her IDs.
    with pytest.raises(DBAPIError):
        async with user_scope(harness.engine, bob) as conn:
            await repo.insert_upload(
                conn,
                owner_id=alice,
                project_id=project.id,
                kind="script",
                file_type="txt",
                filename="x.txt",
                content_type="text/plain",
                declared_size=3,
                quarantine_key=f"quarantine/{alice}/{project.id}/{'0' * 32}",
                ttl_seconds=600,
            )
    with pytest.raises(DBAPIError):
        async with user_scope(harness.engine, bob) as conn:
            await repo.insert_upload(
                conn,
                owner_id=bob,
                project_id=project.id,
                kind="script",
                file_type="txt",
                filename="x.txt",
                content_type="text/plain",
                declared_size=3,
                quarantine_key=f"quarantine/{bob}/{project.id}/{'0' * 32}",
                ttl_seconds=600,
            )


# ---- happy paths -----------------------------------------------------------------------------


async def test_script_upload_becomes_canonical_version(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "Đêm mưa")
    assert project.current_version == 1
    upload = await harness.upload(alice, project.id, SCRIPT)
    assert await _status(harness, alice, project.id, upload) == "uploaded"
    envelope = (await harness.sent())[-1]
    assert envelope.task_type == PROCESS_UPLOAD_TASK
    assert (envelope.tenant_id, envelope.job_id, envelope.project_id) == (alice, upload, project.id)

    assert await harness.processor().process(envelope) is ProcessOutcome.READY

    detail = await harness.service.get_project(alice, project.id)
    assert detail.project.current_version == 2
    assert [v.version for v in detail.versions] == [1, 2]
    assert detail.versions[0].script_document_id is None
    assert detail.versions[1].script_document_id is not None
    (asset,) = detail.assets
    assert (asset.kind, asset.filename, asset.size_bytes) == (
        "script_source",
        "kich-ban.txt",
        len(SCRIPT),
    )
    async with user_scope(harness.engine, alice) as conn:
        body = (
            await conn.execute(
                text("SELECT body FROM documents WHERE id = :d"),
                {"d": detail.versions[1].script_document_id},
            )
        ).scalar_one()
    assert body == "Cảnh 1. NỘI - NHÀ MAI - ĐÊM\nMai mở cửa sổ."
    assert harness.store.keys("quarantine") == set()
    assert harness.store.keys("assets") == {asset.object_key}


async def test_reference_image_is_reencoded(harness: Harness, two_users: tuple[UUID, UUID]) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "Ảnh")
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"
    buffer = io.BytesIO()
    Image.new("RGB", (120, 80), (10, 20, 30)).save(buffer, "JPEG", exif=exif.tobytes())
    await harness.upload(
        alice,
        project.id,
        buffer.getvalue(),
        kind=UploadKind.REFERENCE_IMAGE,
        filename="mai.jpg",
        content_type="image/jpeg",
    )
    assert await harness.processor().process((await harness.sent())[-1]) is ProcessOutcome.READY
    detail = await harness.service.get_project(alice, project.id)
    (asset,) = detail.assets
    assert (asset.kind, asset.width, asset.height) == ("reference_image", 120, 80)
    stored = harness.store.objects[asset.object_key][0]
    assert b"SecretCam" not in stored
    assert detail.project.current_version == 1  # images do not create script versions


# ---- rejections ------------------------------------------------------------------------------


async def test_eicar_rejected_as_malware(harness: Harness, two_users: tuple[UUID, UUID]) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "V")
    upload = await harness.upload(alice, project.id, EICAR)
    outcome = await harness.processor().process((await harness.sent())[-1])
    assert outcome is ProcessOutcome.REJECTED
    row = await harness.service.get_upload(alice, project.id, upload)
    assert (row.status, row.reject_reason, row.asset_id) == ("rejected", "malware", None)
    assert harness.store.objects == {}
    assert (await harness.service.get_project(alice, project.id)).assets == []
    async with user_scope(harness.engine, alice) as conn:
        detail = (
            await conn.execute(
                text(
                    "SELECT detail FROM audit_events WHERE user_id = :u "
                    "AND action = 'upload.rejected'"
                ),
                {"u": alice},
            )
        ).scalar_one()
    assert detail["reason"] == "malware"
    assert "Eicar" in detail["signature"]


async def test_disguised_pdf_rejected(harness: Harness, two_users: tuple[UUID, UUID]) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "P")
    upload = await harness.upload(alice, project.id, b"%PDF-1.7\nnot text")
    assert await harness.processor().process((await harness.sent())[-1]) is ProcessOutcome.REJECTED
    row = await harness.service.get_upload(alice, project.id, upload)
    assert row.reject_reason == "type_mismatch"


async def test_size_and_type_mismatch_rejected_at_complete(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    svc = harness.service
    project = await svc.create_project(alice, "M")
    ticket = await svc.create_upload(
        alice,
        project.id,
        kind=UploadKind.SCRIPT,
        filename="a.txt",
        content_type="text/plain",
        size_bytes=10,
    )
    harness.store.write(ticket.upload.quarantine_key, b"12345678901", content_type="text/plain")
    row = await svc.complete_upload(alice, project.id, ticket.upload.id)
    assert (row.status, row.reject_reason) == ("rejected", "size_mismatch")
    assert await harness.sent() == []

    ticket = await svc.create_upload(
        alice,
        project.id,
        kind=UploadKind.SCRIPT,
        filename="b.txt",
        content_type="text/plain",
        size_bytes=3,
    )
    harness.store.write(ticket.upload.quarantine_key, b"abc", content_type="text/html")
    row = await svc.complete_upload(alice, project.id, ticket.upload.id)
    assert (row.status, row.reject_reason) == ("rejected", "type_mismatch")
    assert harness.store.keys("quarantine") == set()


@pytest.mark.parametrize(
    ("kind", "filename", "content_type", "size"),
    [
        (UploadKind.SCRIPT, "a.txt", "text/plain", 10 * 1024 * 1024 + 1),
        (UploadKind.REFERENCE_IMAGE, "a.png", "image/png", 8 * 1024 * 1024 + 1),
        (UploadKind.REFERENCE_IMAGE, "a.svg", "image/svg+xml", 10),
        (UploadKind.SCRIPT, "a.txt", "text/plain", 0),
        (UploadKind.SCRIPT, "\x00/", "text/plain", 10),
    ],
)
async def test_upload_request_validated(
    harness: Harness,
    two_users: tuple[UUID, UUID],
    kind: UploadKind,
    filename: str,
    content_type: str,
    size: int,
) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "L")
    with pytest.raises(InvalidUploadError):
        await harness.service.create_upload(
            alice,
            project.id,
            kind=kind,
            filename=filename,
            content_type=content_type,
            size_bytes=size,
        )
    assert harness.store.signed == []


async def test_database_rejects_oversize_even_if_service_is_bypassed(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "DB")
    with pytest.raises(DBAPIError):
        async with user_scope(harness.engine, alice) as conn:
            await repo.insert_upload(
                conn,
                owner_id=alice,
                project_id=project.id,
                kind="reference_image",
                file_type="png",
                filename="a.png",
                content_type="image/png",
                declared_size=8 * 1024 * 1024 + 1,
                quarantine_key=f"quarantine/{alice}/{project.id}/{'0' * 32}",
                ttl_seconds=600,
            )


# ---- retries, duplicates, races --------------------------------------------------------------


async def test_complete_before_upload_conflicts(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "C")
    ticket = await harness.service.create_upload(
        alice,
        project.id,
        kind=UploadKind.SCRIPT,
        filename="a.txt",
        content_type="text/plain",
        size_bytes=3,
    )
    with pytest.raises(ConflictError):
        await harness.service.complete_upload(alice, project.id, ticket.upload.id)


async def test_duplicate_messages_process_once(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "D")
    upload = await harness.upload(alice, project.id, SCRIPT)
    await harness.service.complete_upload(alice, project.id, upload)  # client retry
    sent = await harness.sent()
    assert len(sent) == 1  # the retry reuses the active operation: no second job
    # At-least-once delivery: the same message processed twice, concurrently.
    results = await asyncio.gather(
        harness.processor().process(sent[0]), harness.processor().process(sent[0])
    )
    assert sorted(results) == sorted([ProcessOutcome.READY, ProcessOutcome.SKIPPED])
    detail = await harness.service.get_project(alice, project.id)
    assert len(detail.assets) == 1
    assert detail.project.current_version == 2
    # A ready upload is not re-queued (the promotion added only its memory ingestion job).
    await harness.service.complete_upload(alice, project.id, upload)
    tasks = [e.task_type for e in await harness.sent()]
    assert tasks.count(PROCESS_UPLOAD_TASK) == 1
    assert tasks.count(MEMORY_INGEST_DOCUMENT) == 1


async def test_envelope_for_other_project_is_ignored(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    project = await harness.service.create_project(alice, "E")
    upload = await harness.upload(alice, project.id, SCRIPT)
    forged = (await harness.sent())[-1].model_copy(update={"tenant_id": bob})
    assert await harness.processor().process(forged) is ProcessOutcome.SKIPPED
    wrong_project = (await harness.sent())[-1].model_copy(update={"project_id": uuid4()})
    assert await harness.processor().process(wrong_project) is ProcessOutcome.SKIPPED
    assert await _status(harness, alice, project.id, upload) in {"uploaded", "processing"}


async def test_stale_worker_is_fenced(harness: Harness, two_users: tuple[UUID, UUID]) -> None:
    """A slow first attempt loses its lease; its late promotion must not land."""
    alice, _ = two_users
    project = await harness.service.create_project(alice, "F")
    upload = await harness.upload(alice, project.id, SCRIPT)

    def slow_parser(file_type: FileType, data: bytes) -> ParseOutput:
        # Meanwhile the lease expires and another worker re-claims the upload.
        async def reclaim(engine: AsyncEngine) -> None:
            async with user_scope(engine, alice) as conn:
                assert await repo.claim_upload(conn, upload, 0) is not None

        in_new_loop(harness, reclaim)
        return run_parser(file_type, data)

    outcome = await harness.processor(parser=slow_parser).process((await harness.sent())[-1])
    assert outcome is ProcessOutcome.SKIPPED
    detail = await harness.service.get_project(alice, project.id)
    assert detail.assets == []
    assert detail.project.current_version == 1
    assert harness.store.keys("assets") == set()
    row = await harness.service.get_upload(alice, project.id, upload)
    assert (row.status, row.attempts) == ("processing", 2)


async def test_version_cas_conflict(harness: Harness, two_users: tuple[UUID, UUID]) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "G")
    async with user_scope(harness.engine, alice) as conn:
        assert await repo.add_version(conn, alice, project.id, 1, None) == 2
    with pytest.raises(ConflictError):
        async with user_scope(harness.engine, alice) as conn:
            await repo.add_version(conn, alice, project.id, 1, None)


async def test_scanner_down_returns_upload_for_retry(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    project = await harness.service.create_project(alice, "S")
    upload = await harness.upload(alice, project.id, SCRIPT)
    dead = ClamdScanner("127.0.0.1", 1, 1)
    with pytest.raises(ScanRetryNeededError):
        await harness.processor(scanner=dead).process((await harness.sent())[-1])
    assert await _status(harness, alice, project.id, upload) == "uploaded"
    assert harness.store.keys("assets") == set()
    # The retry with a working scanner succeeds.
    assert await harness.processor().process((await harness.sent())[-1]) is ProcessOutcome.READY


# ---- deletion --------------------------------------------------------------------------------


async def test_delete_blocks_access_and_in_flight_promotion(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, _ = two_users
    svc = harness.service
    project = await svc.create_project(alice, "H")
    first = await harness.upload(alice, project.id, SCRIPT)
    await harness.processor().process((await harness.sent())[-1])
    asset_id = (await svc.get_project(alice, project.id)).assets[0].id
    second = await harness.upload(alice, project.id, SCRIPT)

    def delete_during_parse(file_type: FileType, data: bytes) -> ParseOutput:
        in_new_loop(
            harness,
            lambda engine: ProjectService(engine, harness.store).delete_project(alice, project.id),
        )
        return run_parser(file_type, data)

    outcome = await harness.processor(parser=delete_during_parse).process(
        (await harness.sent())[-1]
    )
    assert outcome in {ProcessOutcome.CANCELLED, ProcessOutcome.SKIPPED}
    purge = (await harness.sent())[-1]
    assert purge.task_type == PURGE_PROJECT_TASK

    for attempt in (
        svc.get_project(alice, project.id),
        svc.get_upload(alice, project.id, first),
        svc.download(alice, asset_id),
        svc.delete_project(alice, project.id),
    ):
        with pytest.raises(NotFoundError):
            await attempt
    assert await svc.list_projects(alice) == []
    async with user_scope(harness.engine, alice) as conn:
        states: dict[UUID, str] = dict(
            (
                await conn.execute(
                    text("SELECT id, status FROM uploads WHERE project_id = :p"),
                    {"p": project.id},
                )
            ).all()
        )
    assert states[second] == "cancelled"
    # No new asset was added after the tombstone.
    async with user_scope(harness.engine, alice) as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM assets WHERE project_id = :p"), {"p": project.id}
            )
        ).scalar_one()
    assert count == 1

    # Purge removes the files and the canonical text; running it again does nothing.
    processor = harness.processor()
    assert purge.project_id is not None
    assert await processor.purge_project(alice, purge.project_id) == 1
    assert harness.store.objects == {}
    async with user_scope(harness.engine, alice) as conn:
        documents = (
            await conn.execute(
                text("SELECT count(*) FROM documents WHERE project_id = :p"), {"p": project.id}
            )
        ).scalar_one()
    assert documents == 0
    assert await processor.purge_project(alice, purge.project_id) == 0


async def test_purge_ignores_active_and_foreign_projects(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    alice, bob = two_users
    project = await harness.service.create_project(alice, "I")
    await harness.upload(alice, project.id, SCRIPT)
    await harness.processor().process((await harness.sent())[-1])
    processor = harness.processor()
    assert await processor.purge_project(alice, project.id) == 0  # still active
    await harness.service.delete_project(alice, project.id)
    assert await processor.purge_project(bob, project.id) == 0  # not Bob's
    assert harness.store.keys("assets") != set()


async def test_promoted_script_queues_memory_ingestion_with_the_document(
    harness: Harness, two_users: tuple[UUID, UUID]
) -> None:
    """P04 hook: the document and its ingestion job commit together (transactional outbox)."""
    alice, _ = two_users
    project = await harness.service.create_project(alice, "Bộ nhớ")
    await harness.upload(alice, project.id, SCRIPT)
    assert await harness.processor().process((await harness.sent())[-1]) is ProcessOutcome.READY
    ingest = [e for e in await harness.sent() if e.task_type == MEMORY_INGEST_DOCUMENT]
    assert len(ingest) == 1
    versions = (await harness.service.get_project(alice, project.id)).versions
    documents = {v.script_document_id for v in versions if v.script_document_id is not None}
    assert {ingest[0].job_id} == documents
    assert ingest[0].project_id == project.id
