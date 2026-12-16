"""Narrative chunker: chapter, act and scene boundaries first, then a token budget.

Pure and deterministic. Input is canonical text (``core.text.normalize_canonical_text``);
every chunk keeps exact ``[char_start, char_end)`` offsets into that text, so provenance
survives re-chunking.

1. Split at heading lines (Vietnamese and English): ``Cảnh 3``, ``NỘI``/``NGOẠI``,
   ``INT.``/``EXT.``, ``Chương``, ``Hồi``, ``Màn``, ``Phần``, ``Chapter``, ``Act``, ``Scene``.
   A section never spans two headings, so a chunk never mixes scenes.
2. A section within ``max_tokens`` is one chunk. A larger one is split at paragraphs, then at
   sentence ends, then at whitespace, packing up to ``target_tokens``. Consecutive pieces of one
   section overlap by about ``overlap_tokens`` to keep context across the cut.
"""

from __future__ import annotations

import hashlib
import itertools
import re
from dataclasses import dataclass

from phimai.rag.tokens import estimate_tokens

CHUNKER_VERSION = "narrative-v1"

# Slug lines need their separator ("NỘI - NHÀ", "INT. HOUSE"), so prose such as "Nội dung..."
# is not a heading; numbers must be whole words, so "Chương cuối" is not one either.
_HEADING = re.compile(
    r"^[ \t]*(?:"
    r"(?:cảnh|scene)[ \t]*\d+"
    r"|(?:nội|ngoại|int|ext|i/e)(?:\.|[ \t]*[-\u2013\u2014:/])"  # hyphen, en and em dash
    r"|(?:chương|chapter|hồi|màn|act|phần|part)[ \t]+[\divxlc]+\b"
    r")",
    re.IGNORECASE | re.MULTILINE,
)
_PARAGRAPH = re.compile(r"\n[ \t]*\n+")
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
_LABEL_MAX = 120


@dataclass(frozen=True, slots=True)
class ChunkingPolicy:
    """Proposed defaults (handouts §6: 400 to 800 tokens, 50 to 100 overlap); not measured."""

    target_tokens: int = 600
    max_tokens: int = 800
    overlap_tokens: int = 80

    def __post_init__(self) -> None:
        if not 0 <= self.overlap_tokens < self.target_tokens <= self.max_tokens:
            raise ValueError("need 0 <= overlap < target <= max tokens")


@dataclass(frozen=True, slots=True)
class TextChunk:
    ordinal: int
    text: str
    char_start: int
    char_end: int
    token_count: int
    scene_label: str | None
    content_sha256: str


@dataclass(frozen=True, slots=True)
class _Span:
    start: int
    end: int


def chunk_text(text: str, policy: ChunkingPolicy | None = None) -> list[TextChunk]:
    policy = policy or ChunkingPolicy()
    chunks: list[TextChunk] = []
    for section, label in _sections(text):
        for span in _split_section(text, section, policy):
            piece = text[span.start : span.end]
            chunks.append(
                TextChunk(
                    ordinal=len(chunks),
                    text=piece,
                    char_start=span.start,
                    char_end=span.end,
                    token_count=estimate_tokens(piece),
                    scene_label=label,
                    content_sha256=hashlib.sha256(piece.encode("utf-8")).hexdigest(),
                )
            )
    return chunks


def _trim(text: str, start: int, end: int) -> _Span | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return _Span(start, end) if end > start else None


def _sections(text: str) -> list[tuple[_Span, str | None]]:
    starts = [m.start() for m in _HEADING.finditer(text)]
    if not starts or starts[0] != 0:
        starts.insert(0, 0)
    bounds = [*starts, len(text)]
    sections = []
    for start, end in itertools.pairwise(bounds):
        span = _trim(text, start, end)
        if span is None:
            continue
        first_line = text[span.start : span.end].split("\n", 1)[0].strip()
        label = first_line[:_LABEL_MAX] if _HEADING.match(first_line) else None
        sections.append((span, label))
    return sections


def _units(text: str, span: _Span, policy: ChunkingPolicy) -> list[_Span]:
    """Paragraphs, then sentences, then whitespace-separated runs, each within max_tokens."""

    def split(s: _Span, pattern: re.Pattern[str]) -> list[_Span]:
        out, cursor = [], s.start
        for m in pattern.finditer(text, s.start, s.end):
            piece = _trim(text, cursor, m.start())
            if piece:
                out.append(piece)
            cursor = m.end()
        tail = _trim(text, cursor, s.end)
        if tail:
            out.append(tail)
        return out

    def fits(s: _Span) -> bool:
        return estimate_tokens(text[s.start : s.end]) <= policy.max_tokens

    result: list[_Span] = []
    for paragraph in split(span, _PARAGRAPH):
        if fits(paragraph):
            result.append(paragraph)
            continue
        for sentence in split(paragraph, _SENTENCE_END):
            if fits(sentence):
                result.append(sentence)
            else:
                result.extend(_hard_split(text, sentence, policy))
    return result


def _hard_split(text: str, span: _Span, policy: ChunkingPolicy) -> list[_Span]:
    """Last resort for a sentence longer than max_tokens: cut at whitespace."""
    words = [_Span(m.start(), m.end()) for m in re.finditer(r"\S+", text[span.start : span.end])]
    pieces, first = [], 0
    for i in range(1, len(words) + 1):
        candidate = text[span.start + words[first].start : span.start + words[i - 1].end]
        if i == len(words) or estimate_tokens(candidate) >= policy.target_tokens:
            pieces.append(_Span(span.start + words[first].start, span.start + words[i - 1].end))
            first = i
    return pieces


def _split_section(text: str, section: _Span, policy: ChunkingPolicy) -> list[_Span]:
    if estimate_tokens(text[section.start : section.end]) <= policy.max_tokens:
        return [section]
    units = _units(text, section, policy)
    chunks: list[_Span] = []
    first = 0
    while first < len(units):
        last = first
        while last + 1 < len(units):
            candidate = text[units[first].start : units[last + 1].end]
            if estimate_tokens(candidate) > policy.target_tokens:
                break
            last += 1
        chunks.append(_Span(units[first].start, units[last].end))
        if last + 1 >= len(units):
            break
        # Overlap: start the next chunk with trailing units worth about overlap_tokens.
        nxt = last + 1
        while (
            nxt - 1 > first
            and estimate_tokens(text[units[nxt - 1].start : units[last].end])
            <= policy.overlap_tokens
        ):
            nxt -= 1
        first = nxt
    return chunks
