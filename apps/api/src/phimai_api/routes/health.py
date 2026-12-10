"""Liveness and readiness probes.

Liveness: the process serves requests (no dependency calls). Readiness: essential dependencies
(Postgres with pgvector, cache Redis, broker Redis) answer within a timeout. External AI providers
are deliberately excluded. Failure detail is logged server-side, never returned.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from phimai.core.contracts import DependencyCheck, StrictModel
from phimai_api.dependencies import AppContainer, get_container

logger = logging.getLogger("phimai_api.health")
router = APIRouter(tags=["health"])

CheckStatus = Literal["ok", "unavailable"]


class LivenessResponse(StrictModel):
    status: Literal["ok"]


class ReadinessResponse(StrictModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckStatus]


async def _run_check(check: DependencyCheck, limit_seconds: float) -> CheckStatus:
    try:
        await asyncio.wait_for(check.check(), timeout=limit_seconds)
    except Exception as exc:  # noqa: BLE001 - any failure means not ready; detail is logged only
        logger.warning(
            "readiness check failed",
            extra={
                "fields": {"check": check.name, "error_type": type(exc).__name__, "error": str(exc)}
            },
        )
        return "unavailable"
    return "ok"


@router.get("/healthz", response_model=LivenessResponse)
async def liveness() -> LivenessResponse:
    return LivenessResponse(status="ok")


@router.get(
    "/readyz",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
)
async def readiness(
    container: Annotated[AppContainer, Depends(get_container)],
) -> JSONResponse:
    timeout = container.settings.dependency_check_timeout_seconds
    checks = container.readiness_checks
    statuses = await asyncio.gather(*(_run_check(check, timeout) for check in checks))
    results = {check.name: status for check, status in zip(checks, statuses, strict=True)}
    ready = all(status == "ok" for status in statuses)
    body = ReadinessResponse(status="ready" if ready else "not_ready", checks=results)
    return JSONResponse(status_code=200 if ready else 503, content=body.model_dump(mode="json"))
