"""Projects and uploads application service (P02).

API side (``ProjectService``): create, list, read and delete projects; issue upload URLs;
confirm uploads; issue download URLs. Worker side (``UploadProcessor``): validate, scan, parse
and promote one upload, or purge a deleted project's files.

Identity comes from the caller's Principal; every database access runs in ``user_scope`` so RLS
applies. Object storage and the scanner are reached only after ownership is confirmed in SQL.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from phimai.core.errors import (
    ConflictError,
    DependencyUnavailableError,
    ErrorCode,
    NotFoundError,
    PhimAIError,
)
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import JobQueue
from phimai.execution.task_names import MEMORY_INGEST_DOCUMENT
from phimai.persistence import projects as repo
from phimai.persistence.database import DatabaseEngine, DbConnection
from phimai.persistence.projects import AssetRow, ProjectRow, UploadRow, VersionRow
from phimai.persistence.rls import user_scope
from phimai.security.clamav import ClamdScanner, ScannerUnavailableError
from phimai.security.sandbox import ParseOutput, run_parser
from phimai.security.upload_policy import (
    MAX_BYTES,
    FileType,
    RejectReason,
    UploadKind,
    UploadRejectedError,
    check_content,
    sanitize_filename,
    type_for_declared,
)
from phimai.storage.ports import (
    DOWNLOAD_URL_TTL_SECONDS,
    UPLOAD_URL_TTL_SECONDS,
    ObjectStore,
    ObjectTooLargeError,
    SignedRequest,
    new_object_key,
)

logger = logging.getLogger("phimai.projects")

PROCESS_UPLOAD_TASK = "phimai.memory.process_upload"
PURGE_PROJECT_TASK = "phimai.maintenance.purge_project"
# Attempts per operation (P03). Upload processing retries while the scanner is unavailable.
PROCESS_UPLOAD_MAX_ATTEMPTS = 7
PURGE_PROJECT_MAX_ATTEMPTS = 5
INGEST_DOCUMENT_MAX_ATTEMPTS = 5
CLAIM_LEASE_SECONDS = 600
MAX_STORED_BYTES = 16 * 1024 * 1024


class InvalidUploadError(PhimAIError):
    """The upload request itself is not acceptable (type, size or name)."""

    code = ErrorCode.VALIDATION
    http_status = 422
    safe_message = "Upload not accepted: unsupported file type, name or size."


class StorageNotConfiguredError(DependencyUnavailableError):
    safe_message = "File storage is not available."


@dataclass(frozen=True, slots=True)
class ProjectDetail:
    project: ProjectRow
    versions: list[VersionRow]
    assets: list[AssetRow]


@dataclass(frozen=True, slots=True)
class UploadTicket:
    upload: UploadRow
    request: SignedRequest


class ProjectService:
    def __init__(
        self,
        engine: DatabaseEngine,
        store: ObjectStore | None,
        jobs: JobQueue | None = None,
    ) -> None:
        self._engine = engine
        self._store = store
        self._jobs = jobs or JobQueue()

    def _require_store(self) -> ObjectStore:
        if self._store is None:
            raise StorageNotConfiguredError("object storage not configured")
        return self._store

    # ---- projects --------------------------------------------------------------------------

    async def create_project(self, user_id: UUID, title: str) -> ProjectRow:
        async with user_scope(self._engine, user_id) as conn:
            project = await repo.insert_project(conn, user_id, title.strip())
            await repo.audit(conn, user_id, "project.created", {"project_id": str(project.id)})
        return project

    async def list_projects(self, user_id: UUID) -> list[ProjectRow]:
        async with user_scope(self._engine, user_id) as conn:
            return await repo.list_projects(conn)

    async def get_project(self, user_id: UUID, project_id: UUID) -> ProjectDetail:
        async with user_scope(self._engine, user_id) as conn:
            project = await repo.get_project(conn, project_id)
            if project is None:
                raise NotFoundError("project not visible")
            versions = await repo.list_versions(conn, project_id)
            assets = await repo.list_assets(conn, project_id)
        return ProjectDetail(project, versions, assets)

    async def delete_project(self, user_id: UUID, project_id: UUID) -> None:
        async with user_scope(self._engine, user_id) as conn:
            if not await repo.tombstone_project(conn, project_id):
                raise NotFoundError("project not visible")
            await repo.audit(conn, user_id, "project.deleted", {"project_id": str(project_id)})
            # Files are removed by the worker; the tombstone already blocks every access and
            # write. Queued in the same transaction (outbox), and never refused by admission.
            await self._jobs.enqueue(
                conn,
                owner_id=user_id,
                task_type=PURGE_PROJECT_TASK,
                subject_id=project_id,
                project_id=project_id,
                max_attempts=PURGE_PROJECT_MAX_ATTEMPTS,
                admission=False,
            )

    # ---- uploads ---------------------------------------------------------------------------

    async def create_upload(
        self,
        user_id: UUID,
        project_id: UUID,
        *,
        kind: UploadKind,
        filename: str,
        content_type: str,
        size_bytes: int,
    ) -> UploadTicket:
        store = self._require_store()
        name = sanitize_filename(filename)
        if not name:
            raise InvalidUploadError("empty filename")
        try:
            file_type = type_for_declared(kind, name, content_type)
        except UploadRejectedError as exc:
            raise InvalidUploadError(str(exc)) from None
        if not 1 <= size_bytes <= MAX_BYTES[kind]:
            raise InvalidUploadError("size outside limit")
        key = new_object_key("quarantine", user_id, project_id)
        async with user_scope(self._engine, user_id) as conn:
            if await repo.get_project(conn, project_id) is None:
                raise NotFoundError("project not visible")
            upload = await repo.insert_upload(
                conn,
                owner_id=user_id,
                project_id=project_id,
                kind=kind.value,
                file_type=file_type.value,
                filename=name,
                content_type=content_type,
                declared_size=size_bytes,
                quarantine_key=key,
                ttl_seconds=UPLOAD_URL_TTL_SECONDS,
            )
        request = store.presign_upload(
            key,
            content_type=content_type,
            size_bytes=size_bytes,
            ttl_seconds=UPLOAD_URL_TTL_SECONDS,
        )
        return UploadTicket(upload, request)

    async def get_upload(self, user_id: UUID, project_id: UUID, upload_id: UUID) -> UploadRow:
        async with user_scope(self._engine, user_id) as conn:
            if await repo.get_project(conn, project_id) is None:
                raise NotFoundError("project not visible")
            upload = await repo.get_upload(conn, project_id, upload_id)
        if upload is None:
            raise NotFoundError("upload not visible")
        return upload

    async def complete_upload(self, user_id: UUID, project_id: UUID, upload_id: UUID) -> UploadRow:
        """The client says the file is uploaded: verify it exists, then queue processing."""
        store = self._require_store()
        upload = await self.get_upload(user_id, project_id, upload_id)
        if upload.status == "pending":
            info = await asyncio.to_thread(store.head, upload.quarantine_key)
            if info is None:
                raise ConflictError("file not uploaded yet")
            reason: RejectReason | None = None
            if info.size_bytes != upload.declared_size:
                reason = RejectReason.SIZE_MISMATCH
            elif (info.content_type or "").split(";")[0].strip() != upload.content_type:
                reason = RejectReason.TYPE_MISMATCH
            async with user_scope(self._engine, user_id) as conn:
                if reason is not None:
                    updated = await repo.set_upload_status(
                        conn,
                        upload_id,
                        status="rejected",
                        from_statuses=("pending",),
                        reject_reason=reason.value,
                    )
                else:
                    updated = await repo.set_upload_status(
                        conn, upload_id, status="uploaded", from_statuses=("pending",)
                    )
                    if updated is not None:  # status change and its job commit together
                        await self._enqueue_processing(conn, user_id, project_id, upload_id)
            if reason is not None:
                await asyncio.to_thread(_delete_quietly, store, upload.quarantine_key)
            if updated is not None:
                return updated
            upload = await self.get_upload(user_id, project_id, upload_id)
        if upload.status == "uploaded" or _lease_expired(upload):
            # A repeated "complete" reuses the active operation; it creates a new one only when
            # the previous one ended (for example dead-lettered), which lets the client retry.
            async with user_scope(self._engine, user_id) as conn:
                await self._enqueue_processing(conn, user_id, project_id, upload_id)
        return upload

    async def _enqueue_processing(
        self, conn: DbConnection, user_id: UUID, project_id: UUID, upload_id: UUID
    ) -> None:
        await self._jobs.enqueue(
            conn,
            owner_id=user_id,
            task_type=PROCESS_UPLOAD_TASK,
            subject_id=upload_id,
            project_id=project_id,
            max_attempts=PROCESS_UPLOAD_MAX_ATTEMPTS,
        )

    async def download(self, user_id: UUID, asset_id: UUID) -> SignedRequest:
        store = self._require_store()
        async with user_scope(self._engine, user_id) as conn:
            asset = await repo.get_downloadable_asset(conn, asset_id)
        if asset is None:
            raise NotFoundError("asset not visible")
        return store.presign_download(
            asset.object_key,
            filename=asset.filename,
            content_type=asset.content_type,
            ttl_seconds=DOWNLOAD_URL_TTL_SECONDS,
        )


def _lease_expired(upload: UploadRow) -> bool:
    if upload.status != "processing" or upload.claimed_at is None:
        return False
    return datetime.now(UTC) - upload.claimed_at > timedelta(seconds=CLAIM_LEASE_SECONDS)


def _delete_quietly(store: ObjectStore, key: str) -> None:
    """Best effort; a quarantine lifecycle rule removes leftovers (ADR 0009)."""
    try:
        store.delete(key)
    except Exception as exc:  # noqa: BLE001 - cleanup must not undo a committed decision
        logger.warning("object delete failed", extra={"fields": {"error": type(exc).__name__}})


class ProcessOutcome(StrEnum):
    READY = "ready"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class ScanRetryNeededError(Exception):
    """The scanner is unavailable; the upload went back to 'uploaded' for a later retry."""


class UploadProcessor:
    """Worker-side processing of one upload. Every step re-checks state in PostgreSQL."""

    def __init__(
        self,
        engine: DatabaseEngine,
        store: ObjectStore,
        scanner: ClamdScanner,
        parser: Callable[[FileType, bytes], ParseOutput] = run_parser,
        *,
        jobs: JobQueue | None = None,
    ) -> None:
        self._engine = engine
        self._store = store
        self._scanner = scanner
        self._parse = parser
        self._jobs = jobs or JobQueue()

    async def process(self, envelope: TaskEnvelope) -> ProcessOutcome:
        user_id, upload_id = envelope.tenant_id, envelope.job_id
        async with user_scope(self._engine, user_id) as conn:
            upload = await repo.claim_upload(conn, upload_id, CLAIM_LEASE_SECONDS)
        if upload is None or upload.project_id != envelope.project_id:
            return ProcessOutcome.SKIPPED
        try:
            stored, output = await self._validate(upload)
        except UploadRejectedError as exc:
            await self._reject(upload, exc)
            return ProcessOutcome.REJECTED
        except ScanRetryNeededError:
            async with user_scope(self._engine, user_id) as conn:
                await repo.set_upload_status(
                    conn,
                    upload.id,
                    status="uploaded",
                    from_statuses=("processing",),
                    expected_attempts=upload.attempts,
                )
            raise
        return await self._promote(upload, stored, output)

    async def _validate(self, upload: UploadRow) -> tuple[bytes, ParseOutput]:
        kind = UploadKind(upload.kind)
        file_type = FileType(upload.file_type)
        try:
            data = await asyncio.to_thread(
                self._store.read, upload.quarantine_key, max_bytes=MAX_BYTES[kind]
            )
        except ObjectTooLargeError:
            raise UploadRejectedError(RejectReason.TOO_LARGE) from None
        if len(data) != upload.declared_size:
            raise UploadRejectedError(RejectReason.SIZE_MISMATCH)
        check_content(file_type, data, kind)
        try:
            scan = await asyncio.to_thread(self._scanner.scan, data)
        except ScannerUnavailableError as exc:
            raise ScanRetryNeededError(str(exc)) from exc
        if not scan.clean:
            raise UploadRejectedError(RejectReason.MALWARE, scan.signature or "")
        output = await asyncio.to_thread(self._parse, file_type, data)
        if kind is UploadKind.REFERENCE_IMAGE:
            if output.image_b64 is None:
                raise UploadRejectedError(RejectReason.PARSE_FAILED, "no image output")
            stored = base64.b64decode(output.image_b64)
            if len(stored) > MAX_STORED_BYTES:
                raise UploadRejectedError(RejectReason.TOO_LARGE, "re-encoded image")
            return stored, output
        if output.text is None:
            raise UploadRejectedError(RejectReason.PARSE_FAILED, "no text output")
        return data, output

    async def _reject(self, upload: UploadRow, exc: UploadRejectedError) -> None:
        async with user_scope(self._engine, upload.owner_id) as conn:
            updated = await repo.set_upload_status(
                conn,
                upload.id,
                status="rejected",
                from_statuses=("processing",),
                reject_reason=exc.reason.value,
                expected_attempts=upload.attempts,
            )
            if updated is not None:
                detail: dict[str, str] = {"upload_id": str(upload.id), "reason": exc.reason}
                if exc.reason is RejectReason.MALWARE:
                    detail["signature"] = exc.detail[:200]
                await repo.audit(conn, upload.owner_id, "upload.rejected", detail)
        await asyncio.to_thread(_delete_quietly, self._store, upload.quarantine_key)

    async def _promote(
        self, upload: UploadRow, stored: bytes, output: ParseOutput
    ) -> ProcessOutcome:
        asset_key = new_object_key("assets", upload.owner_id, upload.project_id)
        content_type = output.content_type or upload.content_type
        await asyncio.to_thread(self._store.write, asset_key, stored, content_type=content_type)
        try:
            outcome = await self._commit_promotion(upload, asset_key, stored, content_type, output)
        except _SupersededError:
            outcome = ProcessOutcome.SKIPPED
        if outcome is not ProcessOutcome.READY:
            await asyncio.to_thread(_delete_quietly, self._store, asset_key)
        if outcome is not ProcessOutcome.SKIPPED:
            await asyncio.to_thread(_delete_quietly, self._store, upload.quarantine_key)
        return outcome

    async def _commit_promotion(
        self,
        upload: UploadRow,
        asset_key: str,
        stored: bytes,
        content_type: str,
        output: ParseOutput,
    ) -> ProcessOutcome:
        kind = UploadKind(upload.kind)
        outcome = ProcessOutcome.CANCELLED
        async with user_scope(self._engine, upload.owner_id) as conn:
            project = await repo.get_project(conn, upload.project_id, lock=True)
            if project is not None:
                asset = await repo.insert_asset(
                    conn,
                    owner_id=upload.owner_id,
                    project_id=upload.project_id,
                    kind="script_source" if kind is UploadKind.SCRIPT else "reference_image",
                    object_key=asset_key,
                    filename=upload.filename,
                    content_type=content_type,
                    size_bytes=len(stored),
                    sha256=hashlib.sha256(stored).hexdigest(),
                    width=output.width,
                    height=output.height,
                )
                version = None
                if kind is UploadKind.SCRIPT and output.text is not None:
                    document_id = await repo.insert_document(
                        conn,
                        owner_id=upload.owner_id,
                        project_id=upload.project_id,
                        asset_id=asset.id,
                        body=output.text,
                        page_count=output.pages,
                        sha256=hashlib.sha256(output.text.encode()).hexdigest(),
                    )
                    version = await repo.add_version(
                        conn,
                        upload.owner_id,
                        upload.project_id,
                        project.current_version,
                        document_id,
                    )
                    # Memory ingestion (P04) is queued with the document, atomically.
                    await self._jobs.enqueue(
                        conn,
                        owner_id=upload.owner_id,
                        task_type=MEMORY_INGEST_DOCUMENT,
                        subject_id=document_id,
                        project_id=upload.project_id,
                        expected_version=version,
                        max_attempts=INGEST_DOCUMENT_MAX_ATTEMPTS,
                        admission=False,
                    )
                updated = await repo.set_upload_status(
                    conn,
                    upload.id,
                    status="ready",
                    from_statuses=("processing",),
                    asset_id=asset.id,
                    expected_attempts=upload.attempts,
                )
                if updated is None:
                    # Fenced out by a newer claim: undo everything this attempt wrote.
                    raise _SupersededError
                detail = {"upload_id": str(upload.id), "asset_id": str(asset.id)}
                if version is not None:
                    detail["version"] = str(version)
                await repo.audit(conn, upload.owner_id, "upload.accepted", detail)
                outcome = ProcessOutcome.READY
            else:
                await repo.set_upload_status(
                    conn,
                    upload.id,
                    status="cancelled",
                    from_statuses=("processing",),
                    expected_attempts=upload.attempts,
                )
        return outcome

    async def purge_project(self, user_id: UUID, project_id: UUID) -> int:
        return await ProjectPurger(self._engine, self._store).purge_project(user_id, project_id)


class ProjectPurger:
    """Removes a deleted project's stored files and canonical text. Idempotent.

    Needs no scanner, and object storage only when files remain to be deleted.
    """

    def __init__(self, engine: DatabaseEngine, store: ObjectStore | None) -> None:
        self._engine = engine
        self._store = store

    async def purge_project(self, user_id: UUID, project_id: UUID) -> int:
        async with user_scope(self._engine, user_id) as conn:
            if not await repo.deleted_project_exists(conn, project_id):
                return 0
            assets = await repo.assets_to_purge(conn, project_id)
            leftovers = await repo.quarantine_keys(conn, project_id)
        if assets or leftovers:
            if self._store is None:
                raise StorageNotConfiguredError("object storage needed to purge files")
            for asset in assets:
                await asyncio.to_thread(self._store.delete, asset.object_key)
            for key in leftovers:  # unprocessed or cancelled uploads; missing keys are no-ops
                await asyncio.to_thread(self._store.delete, key)
        async with user_scope(self._engine, user_id) as conn:
            for asset in assets:
                await repo.mark_asset_purged(conn, asset.id)
            documents = await repo.purge_documents(conn, project_id)
            await repo.audit(
                conn,
                user_id,
                "project.purged",
                {"project_id": str(project_id), "assets": len(assets), "documents": documents},
            )
        return len(assets)


class _SupersededError(Exception):
    pass
