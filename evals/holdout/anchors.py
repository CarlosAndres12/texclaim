"""Quote anchors: map a labeler's exact quote to the texclaim statement (claim) it comes from.

A quote is matched against every claim of a checked document (its `state.db`), on a normalised
token sequence (LaTeX and Markdown markup, citations and table separators removed, lower case):

1. exact: the quote's tokens are a contiguous run of the claim's tokens (or the claim's tokens of
   the quote's, for a quote that spans a whole short statement plus markup);
2. fuzzy: otherwise the claim whose best-aligned window has the highest similarity
   (`difflib.SequenceMatcher` ratio on tokens), if it is at least `FUZZY_MIN`.

When several claims match equally, `occurrence` (1-based, in document order) picks one. A quote
that matches nothing is *unreachable*; callers report how many ends were unreachable.
"""

from __future__ import annotations

import difflib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

FUZZY_MIN = 0.80

_CITE = re.compile(r"\\(?:[a-zA-Z]*cite[a-zA-Z]*|ref|eqref|label|autoref|cref|Cref)\*?"
                   r"(?:\[[^\]]*\])*\{[^}]*\}")  # fmt: skip
_PCITE = re.compile(r"\[@[^\]]*\]|@\w[\w:.-]*")
_CMD = re.compile(r"\\[a-zA-Z]+\*?")
_TOKEN = re.compile(r"[0-9]+(?:[.,][0-9]+)*%?|[^\W\d_]+", re.UNICODE)


def tokens(text: str) -> list[str]:
    """Normalised tokens: words and numbers, lower case, without markup or citations."""
    t = text or ""
    t = _CITE.sub(" ", t)
    t = _PCITE.sub(" ", t)
    t = t.replace("\\%", "%").replace("~", " ").replace("\\\\", " ")
    t = _CMD.sub(" ", t)
    t = re.sub(r"\[b\]|\*\*|__|[{}$&|`*_#>]", " ", t)
    return [m.group(0).lower().replace(",", ".") for m in _TOKEN.finditer(t)]


@dataclass
class Claim:
    key: str
    pos: int  # document order
    line: int
    unit_kind: str
    role: str
    section: str
    text: str
    toks: list[str]


def load_claims(db: Path) -> list[Claim]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT claim_key, line_start, unit_kind, role, section_path, text_norm, raw_latex "
            "FROM claims WHERE claim_key IS NOT NULL ORDER BY claim_pk"
        ).fetchall()
    finally:
        conn.close()
    out = []
    for i, r in enumerate(rows):
        toks = tokens(r["raw_latex"] or "") or tokens(r["text_norm"] or "")
        alt = tokens(r["text_norm"] or "")
        if len(alt) > len(toks):
            toks = alt
        out.append(Claim(r["claim_key"], i, r["line_start"], r["unit_kind"] or "",
                         r["role"] or "", r["section_path"] or "", r["text_norm"] or "",
                         toks))  # fmt: skip
    return out


def _contains(hay: list[str], needle: list[str]) -> bool:
    n = len(needle)
    if not n or n > len(hay):
        return False
    first = needle[0]
    return any(hay[i] == first and hay[i : i + n] == needle for i in range(len(hay) - n + 1))


def _similarity(claim: list[str], quote: list[str]) -> float:
    """Best ratio of the quote against a window of the claim of the quote's length (or the whole
    claim when it is shorter)."""
    if not claim or not quote:
        return 0.0
    n = len(quote)
    if len(claim) <= n:
        return difflib.SequenceMatcher(None, claim, quote, autojunk=False).ratio()
    best = 0.0
    step = max(1, n // 4)
    for i in range(0, len(claim) - n + 1, step):
        r = difflib.SequenceMatcher(None, claim[i : i + n], quote, autojunk=False).ratio()
        best = max(best, r)
    tail = difflib.SequenceMatcher(None, claim[-n:], quote, autojunk=False).ratio()
    return max(best, tail)


class Index:
    """Claims of one document, for repeated lookups."""

    def __init__(self, claims: list[Claim]):
        self.claims = claims
        self.by_key = {c.key: c for c in claims}

    def find(self, quote: str, occurrence: int | None = 1) -> Claim | None:
        q = tokens(quote)
        if not q:
            return None
        exact = [c for c in self.claims if _contains(c.toks, q)]
        if not exact:
            exact = [c for c in self.claims if len(c.toks) >= 3 and _contains(q, c.toks)
                     and len(c.toks) >= 0.6 * len(q)]  # fmt: skip
        if exact:
            k = max(1, int(occurrence or 1))
            return exact[min(k, len(exact)) - 1]
        scored = [(c, _similarity(c.toks, q)) for c in self.claims]
        scored = [(c, s) for c, s in scored if s >= FUZZY_MIN]
        if not scored:
            return None
        best = max(s for _c, s in scored)
        tied = [c for c, s in scored if s >= best - 1e-9]
        k = max(1, int(occurrence or 1))
        return tied[min(k, len(tied)) - 1]

    def end(self, anchor) -> Claim | None:
        """An anchor: a quote string or {"quote": ..., "occurrence": n}."""
        if isinstance(anchor, str):
            return self.find(anchor)
        if not isinstance(anchor, dict):
            return None
        return self.find(str(anchor.get("quote") or ""), anchor.get("occurrence") or 1)
