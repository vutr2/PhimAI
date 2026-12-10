"""Versioned API metadata. Discloses no environment, host or dependency detail."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter

from phimai import __version__
from phimai.core.contracts import StrictModel

router = APIRouter(tags=["meta"])


class MetaResponse(StrictModel):
    service: Literal["phimai-api"]
    api_version: Literal["v1"]
    build_version: str


@router.get("/meta", response_model=MetaResponse)
async def meta() -> MetaResponse:
    return MetaResponse(service="phimai-api", api_version="v1", build_version=__version__)
