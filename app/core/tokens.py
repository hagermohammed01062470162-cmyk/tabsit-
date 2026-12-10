"""Token estimation.

Chunk sizes are expressed in tokens, but this project deliberately avoids
depending on a tokenizer at chunk time (the embedder must stay swappable).
One token is approximated as ``chars_per_token`` characters of whitespace
collapsed text; the default of 3.0 was measured on Arabic text with the
XLM-R tokenizer used by ``intfloat/multilingual-e5-base``.
"""

from __future__ import annotations

import math


def estimate_tokens(text: str, chars_per_token: float = 3.0) -> int:
    """Return the approximate token count of ``text``."""
    if chars_per_token <= 0:
        raise ValueError("chars_per_token must be positive")
    compact = " ".join(text.split())
    if not compact:
        return 0
    return max(1, math.ceil(len(compact) / chars_per_token))
