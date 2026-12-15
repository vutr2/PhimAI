"""Authentication service: token -> verified subject -> internal user -> Principal."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from phimai.core.errors import ForbiddenError, NotFoundError
from phimai.identity.principal import Principal
from phimai.identity.verifier import SessionVerifier
from phimai.persistence.users import UserRecord


class UserDirectory(Protocol):
    async def resolve(self, provider: str, subject: str) -> UUID | None: ...

    async def get(self, user_id: UUID) -> UserRecord | None: ...


class IdentityService:
    def __init__(self, verifier: SessionVerifier, directory: UserDirectory) -> None:
        self._verifier = verifier
        self._directory = directory

    async def authenticate(self, token: str) -> Principal:
        verified = await self._verifier.verify(token)
        user_id = await self._directory.resolve(verified.provider.value, verified.subject)
        if user_id is None:
            raise ForbiddenError("account disabled")
        return Principal(user_id=user_id, provider=verified.provider, subject=verified.subject)

    async def profile(self, principal: Principal) -> UserRecord:
        record = await self._directory.get(principal.user_id)
        if record is None:
            # Row vanished (deleted) between authentication and read: treat as not found.
            raise NotFoundError("user row not visible")
        return record

    async def aclose(self) -> None:
        await self._verifier.aclose()
