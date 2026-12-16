"""Canonical text form shared by upload parsing (P02) and memory writes (P04).

One implementation, so character offsets stored with chunks always refer to the same text:
NFC, ``\\n`` line endings, no control characters except newline and tab, no trailing spaces on
lines, no leading or trailing blank space.
"""

from __future__ import annotations

import unicodedata


def normalize_canonical_text(raw: str) -> str:
    text = unicodedata.normalize("NFC", raw.replace("\r\n", "\n").replace("\r", "\n"))
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()
