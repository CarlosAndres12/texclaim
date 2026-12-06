"""Claim keys: `K-` + a hash of the claim's words, stable while the words are unchanged.

The hash covers the text without citation markers (`[@key]`) and without the cited/uncited
prefix that unit hashes carry, so adding or removing a citation keeps the key. The n-th identical
text in reading order gets `#n` (the first has no suffix).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

_MARKER = re.compile(r"\s*\[@[^\]]*\]")
_SPACE_BEFORE = re.compile(r"\s+([.,;:!?)\]}])")


def key_text(text_norm: str) -> str:
    """The claim's words as the key sees them: citation markers out, spacing normalised."""
    t = _MARKER.sub("", text_norm or "")
    t = " ".join(t.split())
    return _SPACE_BEFORE.sub(r"\1", t).strip()


def base_key(text_norm: str) -> str:
    return "K-" + hashlib.sha256(key_text(text_norm).encode()).hexdigest()[:10]


def assign_keys(claims: Iterable) -> None:
    """Set `claim_key` and `ordinal` on claim records given in reading order."""
    seen: dict[str, int] = {}
    for c in claims:
        b = base_key(c.text_norm)
        n = seen.get(b, 0) + 1
        seen[b] = n
        c.ordinal = n
        c.claim_key = b if n == 1 else f"{b}#{n}"


def split_key(key: str) -> tuple[str, int]:
    base, _, n = key.partition("#")
    return base, int(n) if n.isdigit() else 1
