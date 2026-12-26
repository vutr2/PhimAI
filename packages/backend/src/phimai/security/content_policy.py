"""Content policy checked before any generation (handouts §8: "validate and moderate").

``BasicContentPolicy`` is a placeholder rule set, not a moderation model. It refuses sexual
content, and in particular anything that pairs minors with sexual terms. A moderation model
(provider, terms and cost approved by the owner) replaces it before real generation (P08/P13,
ADR 0014). The final media is checked again before publication.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

_MINORS = re.compile(
    r"\b(trẻ em|trẻ con|bé gái|bé trai|học sinh tiểu học|vị thành niên|child|children|minor|kid)\b",
    re.IGNORECASE,
)
_SEXUAL = re.compile(
    r"\b(khiêu dâm|tình dục|khỏa thân|làm tình|sex|sexual|nude|porn)\b", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    allowed: bool
    code: str | None = None


class ContentPolicy(Protocol):
    def check(self, text: str) -> PolicyDecision: ...


class BasicContentPolicy:
    def check(self, text: str) -> PolicyDecision:
        sexual = _SEXUAL.search(text) is not None
        if sexual and _MINORS.search(text) is not None:
            return PolicyDecision(allowed=False, code="sexual_minors")
        if sexual:
            return PolicyDecision(allowed=False, code="sexual_content")
        return PolicyDecision(allowed=True)
