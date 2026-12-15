"""Projects, uploads and downloads (P02).

Every route derives the user from the verified session (``CurrentPrincipal``); ids in the path
are looked up through RLS, so another user's id behaves exactly like a missing one (404).
Signed URLs are returned once, in the response body, and never logged or cached.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from pydantic import Field

from phimai.core.contracts import StrictModel
from phimai.core.errors import DependencyUnavailableError
from phimai.persistence.projects import AssetRow, ProjectRow, UploadRow
from phimai.projects.service import ProjectService
from phimai.security.upload_policy import UploadKind
from phimai.storage.ports import SignedRequest
from phimai_api.auth import CurrentPrincipal
from phimai_api.dependencies import AppContainer, get_container

router = APIRouter(tags=["projects"])


def get_project_service(
    container: Annotated[AppContainer, Depends(get_container)],
) -> ProjectService:
    if container.projects is None:
        raise DependencyUnavailableError("project service not wired")
    return container.projects


Projects = Annotated[ProjectService, Depends(get_project_service)]


class ProjectCreate(StrictModel):
    title: str = Field(min_length=1, max_length=120)


class ProjectOut(StrictModel):
    id: UUID
    title: str
    current_version: int
    created_at: datetime
    updated_at: datetime


class VersionOut(StrictModel):
    version: int
    script_document_id: UUID | None
    created_at: datetime


class AssetOut(StrictModel):
    id: UUID
    kind: Literal["script_source", "reference_image"]
    filename: str
    content_type: str
    size_bytes: int
    width: int | None
    height: int | None
    created_at: datetime


class ProjectDetailOut(ProjectOut):
    versions: list[VersionOut]
    assets: list[AssetOut]


class ProjectList(StrictModel):
    items: list[ProjectOut]


class UploadCreate(StrictModel):
    kind: UploadKind
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    size_bytes: int = Field(ge=1)


UploadStatus = Literal["pending", "uploaded", "processing", "ready", "rejected", "cancelled"]


class UploadOut(StrictModel):
    id: UUID
    project_id: UUID
    kind: UploadKind
    filename: str
    content_type: str
    size_bytes: int
    status: UploadStatus
    reject_reason: str | None
    asset_id: UUID | None
    expires_at: datetime
    created_at: datetime


class SignedRequestOut(StrictModel):
    method: Literal["PUT", "GET"]
    url: str
    headers: dict[str, str]
    expires_at: datetime


class UploadTicketOut(StrictModel):
    upload: UploadOut
    request: SignedRequestOut


def _project(row: ProjectRow) -> ProjectOut:
    return ProjectOut(
        id=row.id,
        title=row.title,
        current_version=row.current_version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _asset(row: AssetRow) -> AssetOut:
    return AssetOut.model_validate(
        {
            "id": row.id,
            "kind": row.kind,
            "filename": row.filename,
            "content_type": row.content_type,
            "size_bytes": row.size_bytes,
            "width": row.width,
            "height": row.height,
            "created_at": row.created_at,
        }
    )


def _upload(row: UploadRow) -> UploadOut:
    return UploadOut.model_validate(
        {
            "id": row.id,
            "project_id": row.project_id,
            "kind": row.kind,
            "filename": row.filename,
            "content_type": row.content_type,
            "size_bytes": row.declared_size,
            "status": row.status,
            "reject_reason": row.reject_reason,
            "asset_id": row.asset_id,
            "expires_at": row.expires_at,
            "created_at": row.created_at,
        }
    )


def _signed(request: SignedRequest) -> SignedRequestOut:
    return SignedRequestOut(
        method=request.method,
        url=request.url,
        headers=dict(request.headers),
        expires_at=request.expires_at,
    )


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreate, principal: CurrentPrincipal, service: Projects
) -> ProjectOut:
    return _project(await service.create_project(principal.user_id, body.title))


@router.get("/projects", response_model=ProjectList)
async def list_projects(principal: CurrentPrincipal, service: Projects) -> ProjectList:
    rows = await service.list_projects(principal.user_id)
    return ProjectList(items=[_project(row) for row in rows])


@router.get("/projects/{project_id}", response_model=ProjectDetailOut)
async def get_project(
    project_id: UUID, principal: CurrentPrincipal, service: Projects
) -> ProjectDetailOut:
    detail = await service.get_project(principal.user_id, project_id)
    base = _project(detail.project)
    return ProjectDetailOut(
        **base.model_dump(),
        versions=[
            VersionOut(
                version=v.version,
                script_document_id=v.script_document_id,
                created_at=v.created_at,
            )
            for v in detail.versions
        ],
        assets=[_asset(a) for a in detail.assets],
    )


@router.delete(
    "/projects/{project_id}", status_code=status.HTTP_202_ACCEPTED, response_class=Response
)
async def delete_project(
    project_id: UUID, principal: CurrentPrincipal, service: Projects
) -> Response:
    await service.delete_project(principal.user_id, project_id)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post(
    "/projects/{project_id}/uploads",
    response_model=UploadTicketOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_upload(
    project_id: UUID, body: UploadCreate, principal: CurrentPrincipal, service: Projects
) -> UploadTicketOut:
    ticket = await service.create_upload(
        principal.user_id,
        project_id,
        kind=body.kind,
        filename=body.filename,
        content_type=body.content_type,
        size_bytes=body.size_bytes,
    )
    return UploadTicketOut(upload=_upload(ticket.upload), request=_signed(ticket.request))


@router.get("/projects/{project_id}/uploads/{upload_id}", response_model=UploadOut)
async def get_upload(
    project_id: UUID, upload_id: UUID, principal: CurrentPrincipal, service: Projects
) -> UploadOut:
    return _upload(await service.get_upload(principal.user_id, project_id, upload_id))


@router.post(
    "/projects/{project_id}/uploads/{upload_id}/complete",
    response_model=UploadOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def complete_upload(
    project_id: UUID, upload_id: UUID, principal: CurrentPrincipal, service: Projects
) -> UploadOut:
    return _upload(await service.complete_upload(principal.user_id, project_id, upload_id))


@router.get("/assets/{asset_id}/download", response_model=SignedRequestOut)
async def download_asset(
    asset_id: UUID, principal: CurrentPrincipal, service: Projects
) -> SignedRequestOut:
    return _signed(await service.download(principal.user_id, asset_id))
