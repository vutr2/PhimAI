"""MemoryWriter: the single entry point for canonical context (handouts §6).

Order of events for every write:
1. validate the typed write, apply the trust/approval policy, normalize the text;
2. in one transaction: lock the active project, store the canonical record and its structured
   facts, and queue its indexing operation (transactional outbox);
3. chunking and embedding happen later, in the indexing job (``memory.indexer``).

So canonical context is always saved before chunking, and a write is readable at once through
``get_record`` (read-your-writes on structured state), whatever the indexing status.
"""

from __future__ import annotations

import hashlib
from typing import ClassVar
from uuid import UUID

from phimai.core.errors import ErrorCode, NotFoundError, PhimAIError
from phimai.core.text import normalize_canonical_text
from phimai.execution.jobs import JobQueue
from phimai.execution.task_names import MEMORY_INDEX_CONTEXT
from phimai.memory.schemas import (
    POLICIES,
    SCRIPT_SUBJECT,
    Approval,
    ContextKind,
    ContextWrite,
    Fact,
    KindPolicy,
    Trust,
    WrittenContext,
)
from phimai.observability.redaction import redact_text
from phimai.persistence import memory as repo
from phimai.persistence import projects as projects_repo
from phimai.persistence.database import DatabaseEngine, DbConnection
from phimai.persistence.memory import ContextRecordRow
from phimai.persistence.rls import user_scope

INDEX_MAX_ATTEMPTS = 5


class InvalidContextError(PhimAIError):
    code: ClassVar[ErrorCode] = ErrorCode.VALIDATION
    http_status: ClassVar[int] = 422
    safe_message: ClassVar[str] = "Invalid context."


def _resolve_approval(write: ContextWrite, policy: KindPolicy) -> tuple[Approval, str | None]:
    if policy.always_approved:
        if write.approved_by not in (None, "owner"):
            raise InvalidContextError("owner input is approved by the owner only")
        return Approval.APPROVED, "owner"
    if write.approved_by is None:
        return Approval.DRAFT, None
    if write.approved_by not in policy.approvers:
        raise InvalidContextError(f"{write.kind} cannot be approved by {write.approved_by}")
    return Approval.APPROVED, write.approved_by


def _render(write: ContextWrite) -> tuple[str, list[dict[str, str]]]:
    facts = [
        Fact(
            subject=f.subject,
            attribute=f.attribute,
            value=normalize_canonical_text(f.value),
        )
        for f in write.facts
    ]
    parts = [normalize_canonical_text(write.body)] if write.body else []
    # Facts are also rendered into the canonical text, so they are searchable.
    parts.extend(f"{f.subject} | {f.attribute}: {f.value}" for f in facts if f.value)
    body = "\n".join(p for p in parts if p)
    if not body:
        raise InvalidContextError("empty context")
    if redact_text(body) != body:
        raise InvalidContextError("context contains credentials or signed URLs")
    return body, [f.model_dump() for f in facts]


class MemoryWriter:
    def __init__(self, engine: DatabaseEngine, jobs: JobQueue | None = None) -> None:
        self._engine = engine
        self._jobs = jobs or JobQueue()

    async def write(self, owner_id: UUID, project_id: UUID, write: ContextWrite) -> WrittenContext:
        if write.kind is ContextKind.USER_UPLOAD:
            raise InvalidContextError("uploaded documents are ingested from storage")
        if write.subject_key == SCRIPT_SUBJECT:
            raise InvalidContextError("the script subject is reserved for uploaded scripts")
        policy = POLICIES[write.kind]
        approval, approver = _resolve_approval(write, policy)
        body, facts = _render(write)
        sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
        async with user_scope(self._engine, owner_id) as conn:
            if await projects_repo.get_project(conn, project_id, lock=True) is None:
                raise NotFoundError("project not visible")
            await repo.ensure_memory_state(conn, owner_id, project_id)
            latest = await repo.latest_record(conn, project_id, write.subject_key)
            if (
                latest is not None
                and latest.content_sha256 == sha
                and latest.kind == write.kind
                and latest.approval == approval
                and latest.index_status != "failed"
            ):
                # Same content, kind and approval: reuse it (no new version, no new indexing).
                return WrittenContext(latest.id, latest.version, approval, created=False)
            version = await repo.next_record_version(conn, project_id, write.subject_key)
            record_id = await repo.insert_context_record(
                conn,
                owner_id=owner_id,
                project_id=project_id,
                kind=write.kind,
                subject_key=write.subject_key,
                version=version,
                trust=policy.trust,
                approval=approval,
                approved_by=approver,
                operation_id=write.operation_id,
                document_id=None,
                body=body,
                facts=facts,
                char_count=len(body),
                content_sha256=sha,
            )
            await self._queue_indexing(conn, owner_id, project_id, record_id)
            await projects_repo.audit(
                conn,
                owner_id,
                "memory.context_written",
                {"record_id": str(record_id), "kind": write.kind, "version": version},
            )
        return WrittenContext(record_id, version, approval, created=True)

    async def record_document(
        self, owner_id: UUID, project_id: UUID, document_id: UUID
    ) -> WrittenContext | None:
        """Register an uploaded script as canonical context. Idempotent; None if not available."""
        async with user_scope(self._engine, owner_id) as conn:
            existing = await repo.get_record_for_document(conn, document_id)
            if existing is not None:
                return WrittenContext(
                    existing.id, existing.version, Approval(existing.approval), created=False
                )
            if await projects_repo.get_project(conn, project_id, lock=True) is None:
                return None  # deleted meanwhile: nothing to ingest
            document = await repo.get_script_document(conn, project_id, document_id)
            if document is None:
                return None
            project_version, char_count, sha = document
            await repo.ensure_memory_state(conn, owner_id, project_id)
            record_id = await repo.insert_context_record(
                conn,
                owner_id=owner_id,
                project_id=project_id,
                kind=ContextKind.USER_UPLOAD,
                subject_key=SCRIPT_SUBJECT,
                # Script versions follow project versions, so an older upload indexed late
                # can never replace a newer one.
                version=project_version,
                trust=Trust.USER,
                approval=Approval.APPROVED,
                approved_by="owner",
                operation_id=None,
                document_id=document_id,
                body=None,
                facts=(),
                char_count=char_count,
                content_sha256=sha,
            )
            await self._queue_indexing(conn, owner_id, project_id, record_id)
        return WrittenContext(record_id, project_version, Approval.APPROVED, created=True)

    async def _queue_indexing(
        self, conn: DbConnection, owner_id: UUID, project_id: UUID, record_id: UUID
    ) -> None:
        # Follow-up of an already admitted request: never refused by admission control.
        await self._jobs.enqueue(
            conn,
            owner_id=owner_id,
            task_type=MEMORY_INDEX_CONTEXT,
            subject_id=record_id,
            project_id=project_id,
            max_attempts=INDEX_MAX_ATTEMPTS,
            admission=False,
        )

    async def get_record(self, owner_id: UUID, record_id: UUID) -> ContextRecordRow:
        async with user_scope(self._engine, owner_id) as conn:
            record = await repo.get_context_record(conn, record_id)
        if record is None:
            raise NotFoundError("context record not visible")
        return record

    async def index_version(self, owner_id: UUID, project_id: UUID) -> int:
        async with user_scope(self._engine, owner_id) as conn:
            return await repo.get_index_version(conn, project_id)
