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


def _volume(w: OpenAlexWork) -> str | None:
    """OpenAlex gives many proceedings the year as volume ("2016"): that says nothing."""
    v = w.volume
    return None if v and w.year and str(v).strip() == str(w.year) else v


def _pages(s: str) -> tuple[str | None, str | None]:
    parts = [p for p in re.split(r"\s*(?:-+|–|—|:)\s*", s.strip()) if p]
    first = _num(parts[0]) if parts else None
    last = _num(parts[-1]) if len(parts) > 1 else None
    if first and last and last.isdigit() and first.isdigit() and len(last) < len(first):
        last = first[: len(first) - len(last)] + last  # 1234-56 means 1234-1256
    return first, last


def compare(
    e: BibEntry, w: OpenAlexWork, *, doi_mismatch: bool, source: str = "OpenAlex"
) -> list[tuple[str, str]]:
    """(code, detail) for each disagreement between the entry and the record from `source`."""
    out: list[tuple[str, str]] = []
    f = e.raw_fields

    # Title (a declared DOI that points elsewhere is already DOI_MISMATCH)
    if not doi_mismatch and e.title and w.title:
        score = fuzz.token_set_ratio(norm(e.title), norm(w.title))
        if score < 85:
            out.append(("TITLE_MISMATCH", f"title “{e.title}” vs {source} “{w.title}”"))

    # Year: more than one year apart is a mismatch; exactly one is usually online-first vs print
    try:
        if e.year and w.year:
            gap = abs(int(e.year) - int(w.year))
            if gap > 1:
                out.append(("METADATA_MISMATCH", f"year {e.year} vs {source} {w.year}"))
            elif gap == 1:
                out.append(
                    ("YEAR_OFF_BY_ONE", f"year {e.year} vs {source} {w.year} "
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
                ("METADATA_MISMATCH", f"first author {mine[0]['last']} vs {source} {theirs[0]}")
            )
        missing = [
            a["last"] for a in mine if not any(surname_matches(a["last"], t) for t in theirs)
        ]
        notes = []
        if missing and len(missing) < len(mine):  # all missing = a different work, said above
            shown = ", ".join(missing[:MAX_LISTED]) + (" …" if len(missing) > MAX_LISTED else "")
            notes.append(f"not among the {source} authors: {shown}")
        if len(theirs) < 100 and (
            len(mine) > len(theirs) or (not et_al and len(mine) < len(theirs))
        ):
            notes.append(f"{len(mine)} authors in the entry, {len(theirs)} in {source}")
        if notes:
            out.append(("AUTHORS_MISMATCH", "; ".join(notes)))

    # Journal
    journal = f.get("journal") or f.get("journaltitle")
    venues = [v for v in w.venues if not REPOSITORY.search(v)]
    if journal and venues and not REPOSITORY.search(journal):
        if not any(venue_matches(journal, v) for v in venues):
            out.append(("VENUE_MISMATCH", f"journal “{journal}” vs {source} “{venues[0]}”"))

    # Volume, issue, pages
    notes = []
    for name, mine_v, theirs_v in (
        ("volume", f.get("volume"), _volume(w)),
        ("issue", f.get("number") or f.get("issue"), w.issue),
    ):
        if _num(mine_v) and _num(theirs_v) and _num(mine_v) != _num(theirs_v):
            notes.append(f"{name} {mine_v} vs {source} {theirs_v}")
    if f.get("pages") and w.first_page:
        first, last = _pages(f["pages"])
        of, ol = _num(w.first_page), _num(w.last_page)
        if (first and of and first != of) or (last and ol and last != ol):
            theirs_p = w.first_page + (f"–{w.last_page}" if w.last_page else "")
            notes.append(f"pages {f['pages']} vs {source} {theirs_p}")
    if notes:
        out.append(("BIBLIO_MISMATCH", "; ".join(notes)))
    return out


# ---- the entry as written ----------------------------------------------------------------------
def raw_fields(raw: str) -> list[tuple[str, str]]:
    """(name, value-as-written) for each field of a raw BibTeX entry, in order. Values keep their
    delimiters: `{...}`, `"..."`, a number or a macro, joined with `#` as written."""
    out: list[tuple[str, str]] = []
    i = raw.find("{")
    j = raw.find("(")
    if i < 0 or (0 <= j < i):
        i = j
    if i < 0:
        return out
    comma = raw.find(",", i)
    if comma < 0:
        return out
    pos, n = comma + 1, len(raw)
    while pos < n:
        m = re.compile(r"\s*([A-Za-z][\w:.+-]*)\s*=\s*").match(raw, pos)
        if not m:
            break
        name, pos = m.group(1).lower(), m.end()
        start = pos
        while pos < n:
            c = raw[pos]
            if c == "{":
                depth = 0
                while pos < n:
                    depth += {"{": 1, "}": -1}.get(raw[pos], 0)
                    pos += 1
                    if depth == 0:
                        break
            elif c == '"':
                pos += 1
                depth = 0
                while pos < n and not (raw[pos] == '"' and depth == 0):
                    depth += {"{": 1, "}": -1}.get(raw[pos], 0)
                    pos += 1
                pos += 1
            else:
                while pos < n and raw[pos] not in ",#}\n)":
                    pos += 1
            k = pos
            while k < n and raw[k] in " \t\r\n":
                k += 1
            if k < n and raw[k] == "#":
                pos = k + 1
                while pos < n and raw[pos] in " \t\r\n":
                    pos += 1
                continue
            break
        out.append((name, raw[start:pos].strip()))
        while pos < n and raw[pos] in " \t\r\n,":
            pos += 1
    return out


def unprotected_caps(raw_title: str) -> list[str]:
    """Words whose capitals most BibTeX styles will lower-case: acronyms and mixed case (BERT,
    ImageNet, SQuAD) written outside braces. The first character of a word does not count."""
    v = raw_title.strip()
    if v[:1] in '{"' and v[-1:] in '}"':
        v = v[1:-1]
    found: list[str] = []
    depth, word, protected = 0, "", False

    def flush() -> None:
        w = word.strip(".,:;!?()[]'`")
        if not protected and len(w) > 1 and any(ch.isupper() for ch in w[1:]) and w not in found:
            if not w.startswith("\\") and any(ch.isalpha() for ch in w):
                found.append(w)

    for ch in v:
        if ch == "{":
            depth += 1
            protected = True
            continue
        if ch == "}":
            depth = max(0, depth - 1)
            continue
        if ch.isspace() or ch in "-/":
            flush()
            word, protected = "", depth > 0
            continue
        if depth == 0 and ch == "$":
            flush()
            word, protected = "", True
            continue
        word += ch
        if depth > 0:
            protected = True
    flush()
    return found


# ---- suggested corrections ---------------------------------------------------------------------
def _written(e: BibEntry, name: str) -> str | None:
    """A field's value as the author wrote it, without the outer delimiters."""
    v = dict(raw_fields(e.raw_text)).get(name) if e.raw_text else None
    if v is None:
        v = e.raw_fields.get(name)
        return v if isinstance(v, str) and not v.startswith("[NameParts") else None
    v = v.strip()
    return v[1:-1] if v[:1] in '{"' and v[-1:] in '}"' else v


def _bib_name(display: str) -> str:
    parts = display.split()
    return f"{parts[-1]}, {' '.join(parts[:-1])}" if len(parts) > 1 else display


def corrections(e: BibEntry, w: OpenAlexWork, codes: set[str]) -> dict[str, tuple[str | None, str]]:
    """Field → (current, suggested) from the reference record, for the disagreements in `codes`
    and for identifiers the entry lacks. Empty when nothing should change."""
    f = e.raw_fields
    out: dict[str, tuple[str | None, str]] = {}
    if "TITLE_MISMATCH" in codes and w.title:
        out["title"] = (_written(e, "title") or e.title, w.title)
    if ("AUTHORS_MISMATCH" in codes or "METADATA_MISMATCH" in codes) and w.authors:
        mine = [a for a in e.authors if norm(a["last"]) not in ("others", "et al", "")]
        first_wrong = bool(mine) and not surname_matches(mine[0]["last"], w.authors[0])
        if "AUTHORS_MISMATCH" in codes or first_wrong:
            out["author"] = (_written(e, "author"), " and ".join(_bib_name(a) for a in w.authors))
    if w.year and e.year:
        try:
            if abs(int(e.year) - int(w.year)) > 1:
                out["year"] = (e.year, str(w.year))
        except ValueError:
            pass
    venues = [v for v in w.venues if not REPOSITORY.search(v)]
    journal_field = "journaltitle" if "journaltitle" in f else "journal"
    if "VENUE_MISMATCH" in codes and venues:
        out[journal_field] = (_written(e, journal_field) or f.get(journal_field), venues[0])
    is_article = e.entry_type.lower() == "article"
    for name, mine_v, theirs_v in (
        ("volume", _written(e, "volume"), _volume(w)),
        ("number", _written(e, "number") or _written(e, "issue"), w.issue),
    ):
        if theirs_v and (
            (mine_v and _num(mine_v) != _num(theirs_v)) or (not mine_v and is_article)
        ):
            out[name] = (mine_v, str(theirs_v))
    if w.first_page:
        theirs_p = w.first_page + (f"--{w.last_page}" if w.last_page else "")
        if f.get("pages"):
            first, last = _pages(f["pages"])
            of, ol = _num(w.first_page), _num(w.last_page)
            if (first and of and first != of) or (last and ol and last != ol):
                out["pages"] = (_written(e, "pages") or f["pages"], theirs_p)
        elif is_article:
            out["pages"] = (None, theirs_p)
    if not e.doi and w.doi and not w.doi.startswith("10.48550/"):
        out["doi"] = (None, w.doi)
    return out


def render_corrected(e: BibEntry, fix: dict[str, tuple[str | None, str]], source: str) -> str:
    """The entry with the suggested values, other fields kept exactly as written."""
    fields = raw_fields(e.raw_text) if e.raw_text else []
    if not fields:
        fields = [(k, "{" + v + "}") for k, v in e.raw_fields.items()]
    names = [n for n, _ in fields]
    lines = [f"% texclaim: values from {source}; check them before replacing your entry"]
    for name, (old, _new) in fix.items():
        lines.append(f"%   {name}: {old if old else '(missing)'}")
    lines.append(f"@{e.entry_type}{{{e.key},")
    width = max(len(n) for n in [*names, *fix]) if names or fix else 0
    body = [(n, "{" + _escape(fix[n][1]) + "}" if n in fix else v) for n, v in fields]
    body += [(n, "{" + _escape(new) + "}") for n, (_old, new) in fix.items() if n not in names]
    if "number" in fix and "issue" in names:  # do not keep both
        body = [(n, v) for n, v in body if n != "issue"]
    lines += [f"  {n.ljust(width)} = {v}," for n, v in body]
    lines.append("}")
    return "\n".join(lines)


def _escape(v: str) -> str:
    return v.replace("&", r"\&").replace("%", r"\%").replace("#", r"\#")
