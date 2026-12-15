"""Authentication dependency: ``Authorization: Bearer <session JWT>`` -> ``Principal``.

Identity is derived only from the verified token; no route accepts a user ID from the client.
Every API response is already ``Cache-Control: private, no-store`` (SecurityHeadersMiddleware).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from phimai.core.errors import AuthenticationUnavailableError, UnauthenticatedError
from phimai.identity.principal import Principal
from phimai.identity.service import IdentityService
from phimai_api.dependencies import AppContainer, get_container

_bearer = HTTPBearer(auto_error=False, description="Descope session JWT")


def get_identity_service(
    container: Annotated[AppContainer, Depends(get_container)],
) -> IdentityService:
    if container.identity is None:
        raise AuthenticationUnavailableError("identity service not wired")
    return container.identity


async def get_principal(
    identity: Annotated[IdentityService, Depends(get_identity_service)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthenticatedError("missing bearer token")
    return await identity.authenticate(credentials.credentials)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
