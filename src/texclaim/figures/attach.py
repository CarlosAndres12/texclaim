"""Which sentences are about which figure: references and captions.

A sentence refers to a figure through `\\ref`/`\\cref`/`\\autoref` of its label (or a subfigure's),
a pandoc-crossref `@fig:label`, or "Figure 3" / "Fig. 3" / "figura 3" by number. A caption is
checked against its own figure. "Figure 2 of [@x]" is a figure in a cited work and is left out.
"""

from __future__ import annotations

import hashlib
import re

from texclaim.figures import Figure
from texclaim.models import CitationRec, ClaimRec

_REF = re.compile(
    r"\\(?:[cC]ref|[vV]ref|autoref|ref|nameref|subref|cpageref|Cpageref|labelcref|crefrange)\*?"
    r"\s*\{([^}]*)\}"
)
_NUM = re.compile(
    r"\b(?:figures?|figs?\.?|figuras?)\s*~?\s*(\d+)((?:\s*(?:,|and|y|&|or|o)\s*\d+)*)", re.I
)
_OF_CITED = re.compile(
    r"^\s*[a-z]?\)?\s*(?:of|in|from|de|en|del)\s+(?:\[@|\\\w*cite|[A-Z]\w+ et al)"
)


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def label_index(figures: list[Figure]) -> dict[str, Figure]:
    out: dict[str, Figure] = {}
    for f in figures:
        for lab in [f.label, *f.aliases]:
            if lab:
                out.setdefault(lab, f)
    return out


def referenced(claim: ClaimRec, figures: list[Figure], by_label: dict[str, Figure],
               by_number: dict[str, Figure]) -> list[Figure]:  # fmt: skip
    found: list[Figure] = []
    for m in _REF.finditer(claim.raw_latex or ""):
        for lab in m.group(1).split(","):
            f = by_label.get(lab.strip())
            if f and f not in found:
                found.append(f)
    for cit in claim.citations:  # pandoc-crossref: [@fig:x] / @fig:x arrive as citations
        f = by_label.get(cit.bib_key)
        if f and f not in found:
            found.append(f)
    for m in _NUM.finditer(claim.text_norm or ""):
        if _OF_CITED.match(claim.text_norm[m.end() :]):
            continue
        for n in [m.group(1), *re.findall(r"\d+", m.group(2) or "")]:
            f = by_number.get(n)
            if f and f not in found:
                found.append(f)
    if claim.unit_kind == "caption":
        t = norm(claim.text_norm)
        if len(t) >= 10:
            for f in figures:
                if t in norm(" ".join([f.caption, *f.sub_captions])) and f not in found:
                    found.append(f)
    return found


MIN_CAPTION_WORDS = 3


def caption_claims(claims: list[ClaimRec], figures: list[Figure]) -> list[ClaimRec]:
    """A statement for each caption the parser left out (shorter than an internal statement, or
    internal checks off): the caption is checked against its own figure."""
    from texclaim.parser.claim_extractor import section_role

    have = {
        f.fid
        for c in claims
        for f in figures
        if (c.unit_kind == "caption" and len(norm(c.text_norm)) >= 10
            and norm(c.text_norm) in norm(f.caption))
        or (len(norm(f.caption)) >= 10 and norm(f.caption) in norm(c.text_norm))
    }  # fmt: skip
    out = []
    for f in figures:
        text = f.caption.strip()
        if f.fid in have or len(re.findall(r"\w+", text)) < MIN_CAPTION_WORDS:
            continue
        a, b = f.cap_span or (0, 0)
        section = f.section or _section_near(claims, f)
        out.append(ClaimRec(
            claim_hash=hashlib.sha256(("caption\0" + text).encode()).hexdigest(),
            file_path=f.file_path, line_start=f.cap_line or f.line, line_end=f.cap_line or f.line,
            char_start=a, char_end=b, section_path=section, unit_kind="caption",
            raw_latex=text, text_norm=text, context_norm="", origin="uncited",
            role=section_role(section),
        ))  # fmt: skip
    return out


def _section_near(claims: list[ClaimRec], f: Figure) -> str:
    before = [c for c in claims if c.file_path == f.file_path and c.line_start <= f.line]
    return max(before, key=lambda c: c.line_start).section_path if before else ""


def attach(claims: list[ClaimRec], figures: list[Figure]) -> int:
    """Add a `@fig:<id>` citation to every statement about a figure (and drop the citations
    pandoc-crossref made of figure labels); captions without a statement get one. Returns the
    number of pairs."""
    if not figures:
        return 0
    for new in caption_claims(claims, figures):  # in reading order, after the line before it
        at = max((i + 1 for i, c in enumerate(claims) if c.file_path == new.file_path
                  and c.line_start <= new.line_start), default=len(claims))  # fmt: skip
        claims.insert(at, new)
    by_label = label_index(figures)
    by_number = {f.number: f for f in figures if f.number}
    pairs = 0
    for c in claims:
        if c.unit_kind == "table_row":
            continue
        figs = referenced(c, figures, by_label, by_number)
        if any(k.bib_key in by_label for k in c.citations):
            c.citations = [k for k in c.citations if k.bib_key not in by_label]
            if c.origin == "cited" and not c.citations:
                c.origin = "uncited"  # its only "citations" were figure references
        for f in figs:
            if any(k.bib_key == f.key for k in c.citations):
                continue
            c.citations.append(
                CitationRec(
                    f.key, "", None, None, [f.key], c.text_norm, c.char_start, c.char_start
                )  # fmt: skip
            )
            pairs += 1
    return pairs
