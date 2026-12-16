"""Token estimate used for chunk budgets until the embedding model is chosen.

Not a tokenizer. Vietnamese is written as space-separated syllables with diacritics, which
subword tokenizers usually split into more than one token. The estimate takes the larger of
1.6 tokens per word and 1 token per 4 characters, so it errs towards smaller chunks. Replace it
with the chosen model's tokenizer once the embedding provider is approved, and re-measure
(handouts §6: "measure Vietnamese retrieval").
"""

from __future__ import annotations

import math

ESTIMATOR_VERSION = "heuristic-v1"
_TOKENS_PER_WORD = 1.6
_CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    if not text.strip():
        return 0
    words = len(text.split())
    return max(math.ceil(words * _TOKENS_PER_WORD), math.ceil(len(text) / _CHARS_PER_TOKEN))
