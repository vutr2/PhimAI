"""Typed memory writes and the trust/approval policy (handouts §6).

Every meaningful input and approved agent result enters memory through one ``ContextWrite``.
The policy is deterministic code, never model output: the caller (API route or graph node)
states who approved a record, and the kind decides whether that approver is allowed.
Schemas carry observable results only: there is no field for hidden reasoning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import Field

from phimai.core.contracts import StrictModel

MAX_BODY_CHARS = 200_000  # direct writes; uploaded documents are referenced, not copied
MAX_FACTS = 200
SUBJECT_KEY_REGEX = r"^[a-z_]{1,32}(:[\w.-]{1,64})?$"  # e.g. "plan", "character:mai"
SUBJECT_PATTERN = re.compile(SUBJECT_KEY_REGEX)
SCRIPT_SUBJECT = "script"  # reserved for uploaded script documents (ordered by project version)


class ContextKind(StrEnum):
    USER_PROMPT = "user_prompt"
    USER_UPLOAD = "user_upload"
    USER_REVISION = "user_revision"
    USER_PREFERENCE = "user_preference"
    DIRECTOR_PLAN = "director_plan"
    PRODUCER_SCENE_SUMMARY = "producer_scene_summary"
    PRODUCER_ASSET_METADATA = "producer_asset_metadata"
    VERIFIER_FACTS = "verifier_facts"
    VERIFIER_REPAIR_NOTE = "verifier_repair_note"


class Trust(StrEnum):
    USER = "user"  # the project owner's own input (still untrusted as instructions)
    AGENT = "agent"  # Director, Producer or Verifier output


class Approval(StrEnum):
    DRAFT = "draft"  # labelled; never replaces approved canon
    APPROVED = "approved"


Approver = Literal["owner", "verifier"]


@dataclass(frozen=True, slots=True)
class KindPolicy:
    trust: Trust
    approvers: frozenset[str]  # who may approve; empty = always draft
    always_approved: bool = False  # the owner's own inputs are canon for their project


POLICIES: dict[ContextKind, KindPolicy] = {
    ContextKind.USER_PROMPT: KindPolicy(Trust.USER, frozenset({"owner"}), always_approved=True),
    ContextKind.USER_UPLOAD: KindPolicy(Trust.USER, frozenset({"owner"}), always_approved=True),
    ContextKind.USER_REVISION: KindPolicy(Trust.USER, frozenset({"owner"}), always_approved=True),
    ContextKind.USER_PREFERENCE: KindPolicy(Trust.USER, frozenset({"owner"}), always_approved=True),
    ContextKind.DIRECTOR_PLAN: KindPolicy(Trust.AGENT, frozenset({"verifier", "owner"})),
    ContextKind.PRODUCER_SCENE_SUMMARY: KindPolicy(Trust.AGENT, frozenset({"verifier"})),
    ContextKind.PRODUCER_ASSET_METADATA: KindPolicy(Trust.AGENT, frozenset({"verifier"})),
    ContextKind.VERIFIER_FACTS: KindPolicy(Trust.AGENT, frozenset({"verifier"})),
    ContextKind.VERIFIER_REPAIR_NOTE: KindPolicy(Trust.AGENT, frozenset()),
}


class Fact(StrictModel):
    """One structured fact: subject ``character:mai``, attribute ``hair``, value ``tóc ngắn``."""

    subject: str = Field(pattern=r"^[a-z_]{1,32}:[\w.-]{1,64}$")
    attribute: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    value: str = Field(min_length=1, max_length=500)


class ContextWrite(StrictModel):
    kind: ContextKind
    subject_key: str = Field(pattern=SUBJECT_KEY_REGEX)
    body: str | None = Field(default=None, min_length=1, max_length=MAX_BODY_CHARS)
    facts: tuple[Fact, ...] = Field(default=(), max_length=MAX_FACTS)
    approved_by: Approver | None = None
    operation_id: UUID | None = None  # the operation that produced it (provenance), if any


@dataclass(frozen=True, slots=True)
class WrittenContext:
    record_id: UUID
    version: int
    approval: Approval
    created: bool  # False when an identical earlier write was reused
