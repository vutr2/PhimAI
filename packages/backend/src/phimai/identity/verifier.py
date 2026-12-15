"""Session-token verifiers. Each returns a ``VerifiedSubject`` or raises; none trusts the client.

``DescopeSessionVerifier`` wraps the pinned Descope Python SDK (descope==2.20.0, ADR 0007):
the SDK checks the signature against the project's published keys, ``exp``/``nbf`` (5 s leeway),
the audience when the token names this project, and that the token is a session token (``drn``
"DS"), so refresh tokens are refused. The SDK does not check ``iss``; this module does.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Protocol

import httpx
import jwt
from descope import AuthException, DescopeClientAsync, RateLimitException
from descope.exceptions import ERROR_TYPE_SERVER_ERROR

from phimai.core.errors import AuthenticationUnavailableError, UnauthenticatedError
from phimai.identity.principal import SUBJECT_PATTERN, IdentityProvider, VerifiedSubject

logger = logging.getLogger("phimai.identity")

# A Descope session JWT is ~1 KB; custom claims can grow it. Anything larger is refused unparsed.
MAX_TOKEN_LENGTH = 8192
# A token prefix, not a credential.
TEST_TOKEN_PREFIX = "test."  # noqa: S105  # nosec B105
_JWT_SHAPE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")


class SessionVerifier(Protocol):
    async def verify(self, token: str) -> VerifiedSubject: ...

    async def aclose(self) -> None: ...


def _issuer_matches(issuer: Any, project_id: str) -> bool:
    """Descope issues ``iss`` as the project ID or as a URL ending in ``/<project ID>``."""
    if not isinstance(issuer, str):
        return False
    return issuer == project_id or issuer.endswith(f"/{project_id}")


class DescopeSessionVerifier:
    def __init__(
        self,
        project_id: str,
        *,
        public_key: dict[str, Any] | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        # public_key pins one signing key (tests). In service the SDK fetches and caches the
        # project's keys (10 min TTL, 1 h maximum staleness).
        self._project_id = project_id
        self._client = DescopeClientAsync(
            project_id=project_id, public_key=public_key, timeout_seconds=timeout_seconds
        )

    async def verify(self, token: str) -> VerifiedSubject:
        if not token or len(token) > MAX_TOKEN_LENGTH or not _JWT_SHAPE.fullmatch(token):
            raise UnauthenticatedError("malformed session token")
        try:
            claims = await self._client.validate_session(token)
        except (RateLimitException, httpx.HTTPError) as exc:
            logger.warning(
                "descope key fetch failed", extra={"fields": {"error": type(exc).__name__}}
            )
            raise AuthenticationUnavailableError("descope unreachable") from None
        except AuthException as exc:
            if exc.error_type == ERROR_TYPE_SERVER_ERROR:
                logger.warning(
                    "descope key fetch failed", extra={"fields": {"status": exc.status_code}}
                )
                raise AuthenticationUnavailableError("descope key fetch failed") from None
            raise UnauthenticatedError(f"token rejected: {exc.error_type}") from None
        except (jwt.PyJWTError, ValueError, TypeError, KeyError) as exc:
            raise UnauthenticatedError(f"token rejected: {type(exc).__name__}") from None

        if not _issuer_matches(claims.get("iss"), self._project_id):
            raise UnauthenticatedError("token issued for another project")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not SUBJECT_PATTERN.fullmatch(subject):
            raise UnauthenticatedError("token subject missing or invalid")
        return VerifiedSubject(IdentityProvider.DESCOPE, subject)

    async def aclose(self) -> None:
        await self._client.aclose()


class TestIdentityVerifier:
    """Deterministic identity for local development and automated tests.

    Accepts ``Bearer test.<subject>``. Settings refuse this mode outside local/test environments,
    and the composition root only builds it from those settings.
    """

    __test__ = False  # not a pytest test class

    async def verify(self, token: str) -> VerifiedSubject:
        if not token.startswith(TEST_TOKEN_PREFIX):
            raise UnauthenticatedError("not a test identity token")
        subject = token.removeprefix(TEST_TOKEN_PREFIX)
        if not SUBJECT_PATTERN.fullmatch(subject):
            raise UnauthenticatedError("invalid test subject")
        return VerifiedSubject(IdentityProvider.TEST, subject)

    async def aclose(self) -> None:
        return None


class UnconfiguredVerifier:
    """Descope mode without a project ID: every protected request fails closed with 503."""

    async def verify(self, token: str) -> VerifiedSubject:
        raise AuthenticationUnavailableError("descope project ID not configured")

    async def aclose(self) -> None:
        return None
