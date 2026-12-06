"""Compare a .bib entry with the OpenAlex record of the same work (PLAN §13.1).

Every check is deterministic and errs on the side of silence: a field is compared only when both
sides have it, and formats that commonly differ (abbreviated journal names, two-part Spanish
surnames, `e123` article numbers, online-first vs print years) are accepted.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from texclaim.parser.bib_parser import BibEntry
from texclaim.sources.identity import norm
from texclaim.sources.openalex_client import OpenAlexWork

# Repositories and preprint servers: a journal name never matches them, so they say nothing
REPOSITORY = re.compile(
    r"arxiv|ssrn|biorxiv|medrxiv|research ?square|zenodo|preprints|repositor|europe pmc|"
    r"pubmed|semantic scholar|hal |hal$|osf|figshare|researchgate|digital commons|dspace",
    re.I,
)
STOP = {"of", "the", "and", "on", "in", "for", "de", "la", "el", "y", "et", "des", "du", "a", "an"}
MAX_LISTED = 4


def _tokens(s: str) -> list[str]:
    return norm(s).split()


def surname_matches(last: str, display_name: str) -> bool:
    """`last` (from the .bib) appears in an OpenAlex display name; any part of a compound surname
    counts, so "Pérez García" matches "Juan Pérez" and "J. García"."""
    parts = _tokens(last)
    # drop particles (de, la, van…) unless they are the whole surname, as in "Du" or "Le"
    mine = [t for t in parts if len(t) > 1 and t not in STOP] or parts
    theirs = set(_tokens(display_name))
    return bool(mine) and any(t in theirs for t in mine)


def _abbrev_match(short: str, full: str) -> bool:
    """`Phys. Rev. Lett.` ~ `Physical Review Letters`: each word of the short form starts a word
    of the full name, in order."""
    a = [t for t in _tokens(short) if t not in STOP]
    b = [t for t in _tokens(full) if t not in STOP]
    if not a or not b or len(a) > len(b):
        return False
    i = 0
    for t in a:
        while i < len(b) and not b[i].startswith(t):
            i += 1
        if i == len(b):
            return False
        i += 1
    return True


def venue_matches(journal: str, venue: str) -> bool:
    j, v = norm(journal), norm(venue)
    if not j or not v:
        return True
    return (
        fuzz.token_set_ratio(j, v) >= 85
        or fuzz.partial_ratio(j, v) >= 92
        or _abbrev_match(journal, venue)
        or _abbrev_match(venue, journal)
    )


def _num(s: str | None) -> str | None:
    if not s:
        return None
    s = re.sub(r"[^0-9a-z]", "", str(s).lower())
    return s.lstrip("0") or s or None


def _pages(s: str) -> tuple[str | None, str | None]:
    parts = [p for p in re.split(r"\s*(?:-+|–|—|:)\s*", s.strip()) if p]
    first = _num(parts[0]) if parts else None
    last = _num(parts[-1]) if len(parts) > 1 else None
    if first and last and last.isdigit() and first.isdigit() and len(last) < len(first):
        last = first[: len(first) - len(last)] + last  # 1234-56 means 1234-1256
    return first, last


def compare(e: BibEntry, w: OpenAlexWork, *, doi_mismatch: bool) -> list[tuple[str, str]]:
    """(code, detail) for each disagreement between the entry and the OpenAlex record."""
    out: list[tuple[str, str]] = []
    f = e.raw_fields

    # Title (a declared DOI that points elsewhere is already DOI_MISMATCH)
    if not doi_mismatch and e.title and w.title:
        score = fuzz.token_set_ratio(norm(e.title), norm(w.title))
        if score < 85:
            out.append(("TITLE_MISMATCH", f"title “{e.title}” vs OpenAlex “{w.title}”"))

    # Year: more than one year apart is a mismatch; exactly one is usually online-first vs print
    try:
        if e.year and w.year:
            gap = abs(int(e.year) - int(w.year))
            if gap > 1:
                out.append(("METADATA_MISMATCH", f"year {e.year} vs OpenAlex {w.year}"))
            elif gap == 1:
                out.append(
                    ("YEAR_OFF_BY_ONE", f"year {e.year} vs OpenAlex {w.year} "
                     "(often online-first vs print; check which one the style wants)")
                )  # fmt: skip
    except ValueError:
        pass

    # Authors: first author, then everyone, then how many
    mine = [a for a in e.authors if norm(a["last"]) not in ("others", "et al", "")]
    et_al = len(mine) < len(e.authors)
    theirs = w.authors or w.surnames
    if mine and theirs:
        if not surname_matches(mine[0]["last"], theirs[0]):
            out.append(
                ("METADATA_MISMATCH", f"first author {mine[0]['last']} vs OpenAlex {theirs[0]}")
            )
        missing = [
            a["last"] for a in mine if not any(surname_matches(a["last"], t) for t in theirs)
        ]
        notes = []
        if missing and len(missing) < len(mine):  # all missing = a different work, said above
            shown = ", ".join(missing[:MAX_LISTED]) + (" …" if len(missing) > MAX_LISTED else "")
            notes.append(f"not among the OpenAlex authors: {shown}")
        if len(theirs) < 100 and (
            len(mine) > len(theirs) or (not et_al and len(mine) < len(theirs))
        ):
            notes.append(f"{len(mine)} authors in the entry, {len(theirs)} in OpenAlex")
        if notes:
            out.append(("AUTHORS_MISMATCH", "; ".join(notes)))

    # Journal
    journal = f.get("journal") or f.get("journaltitle")
    venues = [v for v in w.venues if not REPOSITORY.search(v)]
    if journal and venues and not REPOSITORY.search(journal):
        if not any(venue_matches(journal, v) for v in venues):
            out.append(("VENUE_MISMATCH", f"journal “{journal}” vs OpenAlex “{venues[0]}”"))

    # Volume, issue, pages
    notes = []
    for name, mine_v, theirs_v in (
        ("volume", f.get("volume"), w.volume),
        ("issue", f.get("number") or f.get("issue"), w.issue),
    ):
        if _num(mine_v) and _num(theirs_v) and _num(mine_v) != _num(theirs_v):
            notes.append(f"{name} {mine_v} vs OpenAlex {theirs_v}")
    if f.get("pages") and w.first_page:
        first, last = _pages(f["pages"])
        of, ol = _num(w.first_page), _num(w.last_page)
        if (first and of and first != of) or (last and ol and last != ol):
            theirs_p = w.first_page + (f"–{w.last_page}" if w.last_page else "")
            notes.append(f"pages {f['pages']} vs OpenAlex {theirs_p}")
    if notes:
        out.append(("BIBLIO_MISMATCH", "; ".join(notes)))
    return out
