"""Queue payload contract (handouts §12).

Payloads carry only IDs, type, schema version, scope, expected version, operation ID and
reservation ID: never tokens, secrets, document text or binary data. Workers must re-validate
scope, authorization and cancellation against PostgreSQL before acting (P03).
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import Field

from phimai.core.contracts import StrictModel


class TaskEnvelope(StrictModel):
    schema_version: Literal[1] = 1
    task_type: str = Field(pattern=r"^phimai\.[a-z_]+\.[a-z_]+$", max_length=100)
    operation_id: UUID
    job_id: UUID
    tenant_id: UUID
    project_id: UUID | None = None
    expected_version: int | None = Field(default=None, ge=0)
    reservation_id: UUID | None = None
