"""The signed-in user's own account. Read through RLS as the runtime role."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends

from phimai.core.contracts import StrictModel
from phimai.identity.service import IdentityService
from phimai_api.auth import CurrentPrincipal, get_identity_service

router = APIRouter(tags=["account"])


class MeResponse(StrictModel):
    user_id: UUID
    identity_provider: Literal["descope", "test"]
    status: Literal["active", "disabled"]
    created_at: datetime


@router.get("/me", response_model=MeResponse)
async def me(
    principal: CurrentPrincipal,
    identity: Annotated[IdentityService, Depends(get_identity_service)],
) -> MeResponse:
    record = await identity.profile(principal)
    return MeResponse(
        user_id=record.id,
        identity_provider=record.identity_provider,
        status=record.status,
        created_at=record.created_at,
    )
