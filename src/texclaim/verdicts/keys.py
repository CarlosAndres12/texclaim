"""Claim keys: `K-` + a hash of the claim's words, stable while the words are unchanged.

The hash covers the text without citation markers (`[@key]`) and without the cited/uncited
prefix that unit hashes carry, so adding or removing a citation keeps the key. The n-th identical
text in reading order gets `#n` (the first has no suffix).

Multi-document projects (phase 30): ordinals count within each document, and a text that an
earlier document already holds gets the later document's tag (`K-<hash>@<tag>[#n]`), so keys stay
unique and adding a document rarely re-keys the statements of another one. A text that only one
document holds keeps the plain key, and a project with one manuscript is keyed exactly as before.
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
    claims = list(claims)
    if any(getattr(c, "document", "") for c in claims):
        _assign_multi(claims)
        return
    seen: dict[str, int] = {}
    for c in claims:
        b = base_key(c.text_norm)
        n = seen.get(b, 0) + 1
        seen[b] = n
        c.ordinal = n
        c.claim_key = b if n == 1 else f"{b}#{n}"


def _assign_multi(claims: list) -> None:
    from texclaim.documents import tag

    owner: dict[str, str] = {}  # base key -> the first document holding the text
    seen: dict[tuple[str, str], int] = {}
    for c in claims:
        doc = getattr(c, "document", "") or ""
        b = base_key(c.text_norm)
        first = owner.setdefault(b, doc)
        base = b if first == doc else f"{b}@{tag(doc)}"
        n = seen.get((doc, b), 0) + 1
        seen[(doc, b)] = n
        c.ordinal = n
        c.claim_key = base if n == 1 else f"{base}#{n}"


def split_key(key: str) -> tuple[str, int]:
    base, _, n = key.partition("#")
    return base, int(n) if n.isdigit() else 1
