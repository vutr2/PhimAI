"""The authenticated caller, as derived server-side. Never built from client-supplied values."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

# Descope user IDs and test subjects: letters, digits, "_" and "-". Bounded so a token cannot
# smuggle arbitrary text into the database, logs or cache keys.
SUBJECT_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class IdentityProvider(StrEnum):
    DESCOPE = "descope"
    TEST = "test"


@dataclass(frozen=True, slots=True)
class VerifiedSubject:
    """Output of a token verifier: who the identity provider says the caller is."""

    provider: IdentityProvider
    subject: str

    def __post_init__(self) -> None:
        if not SUBJECT_PATTERN.fullmatch(self.subject):
            raise ValueError("invalid subject")


@dataclass(frozen=True, slots=True)
class Principal:
    """Internal identity. ``user_id`` is the tenant key: one personal account per user (ADR 0007).

    The provider subject is kept for audit correlation only; authorization uses ``user_id``.
    """

    user_id: UUID
    provider: IdentityProvider
    subject: str
