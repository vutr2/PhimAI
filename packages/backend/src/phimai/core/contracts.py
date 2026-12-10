"""Shared typed contracts used across modules and composition roots."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from phimai.core.errors import ErrorCode


class StrictModel(BaseModel):
    """Base for all boundary contracts: unknown fields rejected, instances immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ErrorBody(StrictModel):
    code: ErrorCode
    message: str = Field(max_length=500)
    request_id: str | None = None


class ErrorResponse(StrictModel):
    error: ErrorBody


class DependencyCheck(Protocol):
    """Readiness probe for one essential dependency. Raises on failure; returns None if healthy."""

    @property
    def name(self) -> str: ...

    async def check(self) -> None: ...
