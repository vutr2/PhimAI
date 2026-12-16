"""Pure retrieval helpers: query terms, rank fusion, de-duplication and token-budget packing."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

# Vietnamese (and a few English) function words: they match almost every chunk under the
# "simple" text-search configuration and drown the meaningful syllables. Proposed list; tune it
# with the retrieval evaluation.
STOPWORDS = frozenset(
    {
        "là", "và", "của", "có", "không", "được", "cho", "với", "các", "những", "một", "này",
        "đó", "thì", "mà", "ở", "trong", "đã", "sẽ", "đang", "rằng", "để", "khi", "như",
        "về", "từ", "ra", "vào", "lại", "cũng", "nên", "nhưng", "hay", "hoặc", "gì", "nào",
        "ai", "sao", "bị", "rất", "lắm", "vẫn", "còn", "đi", "đến", "thế", "điều",
        "the", "a", "an", "of", "and", "to", "in", "is", "what", "who",
    }
)  # fmt: skip
_WORD = re.compile(r"\w+")
MAX_TERMS = 32
RRF_K = 60


def query_terms(text: str, max_terms: int = MAX_TERMS) -> list[str]:
    """Lower-cased NFC word tokens without stop words, de-duplicated, in order."""
    seen: dict[str, None] = {}
    for token in _WORD.findall(unicodedata.normalize("NFC", text).lower()):
        if token not in STOPWORDS and token not in seen and not token.isdigit():
            seen[token] = None
        if len(seen) >= max_terms:
            break
    return list(seen)


def tsquery_text(terms: Sequence[str]) -> str | None:
    """OR of terms for ``to_tsquery``. Terms are word characters only, so no operator injection."""
    if not terms:
        return None
    if any(not _WORD.fullmatch(t) for t in terms):
        raise ValueError("terms must be word characters only")
    return " | ".join(terms)


def reciprocal_rank_fusion[K](
    rankings: Sequence[Sequence[K]],
    k: int = RRF_K,
    weights: Sequence[float] | None = None,
) -> dict[K, float]:
    """Combine ranked lists by rank only: cosine and ts_rank scores are not comparable.

    ``weights`` scale each list's contribution (default 1.0 each).
    """
    if weights is not None and len(weights) != len(rankings):
        raise ValueError("one weight per ranking")
    fused: dict[K, float] = {}
    for index, ranking in enumerate(rankings):
        weight = 1.0 if weights is None else weights[index]
        for position, key in enumerate(ranking):
            fused[key] = fused.get(key, 0.0) + weight / (k + position + 1)
    return fused


@dataclass(frozen=True, slots=True)
class Span:
    key: UUID
    record_id: UUID
    char_start: int
    char_end: int


def drop_overlaps(ranked: Sequence[Span], max_overlap: float = 0.5) -> list[UUID]:
    """Keep the better of two chunks of one record that share more than ``max_overlap`` of the
    shorter one (consecutive chunks overlap by design)."""
    kept: list[Span] = []
    for span in ranked:
        duplicate = False
        for other in kept:
            if other.record_id != span.record_id:
                continue
            shared = min(span.char_end, other.char_end) - max(span.char_start, other.char_start)
            shorter = min(span.char_end - span.char_start, other.char_end - other.char_start)
            if shorter > 0 and shared / shorter > max_overlap:
                duplicate = True
                break
        if not duplicate:
            kept.append(span)
    return [s.key for s in kept]


def pack(token_counts: Sequence[int], budget: int) -> tuple[list[int], int, bool]:
    """Greedy, order-preserving selection within the budget.

    Returns the chosen indexes, the tokens used, and whether anything was left out. Items that
    do not fit are skipped and smaller later ones may still fit.
    """
    chosen: list[int] = []
    used = 0
    truncated = False
    for index, tokens in enumerate(token_counts):
        if used + tokens <= budget:
            chosen.append(index)
            used += tokens
        else:
            truncated = True
    return chosen, used, truncated
