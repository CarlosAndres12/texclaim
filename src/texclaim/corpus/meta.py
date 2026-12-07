"""Document metadata and precedence (PLAN_V4 §6.5).

Every document of a folder gets an effective date, a version, a kind (amendment or not) and a
"family" (its name without version words and full dates), inferred from the file name, an email's
Date header or an "Effective date:" line on the first page. A person can change any of it, mark a
document authoritative, exclude it or say what it supersedes (`texclaim doc set`, the API and
the web app); those choices live in `.texclaim/verdicts.json` under `documents`.

Rules: in a family, the document with the highest version (draft < none < v1 < v2 … < final <
signed), then the latest date, supersedes the others, and a superseded document is not used
while its successor is in the folder. An amendment outranks the agreement it amends (both are
used; the prompt says which one prevails). Bare years are not stripped from the family, so
"audit-2022" and "audit-2023" are two periods, not two versions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import PurePosixPath

_MONTHS = {
    "jan": 1, "january": 1, "enero": 1, "feb": 2, "february": 2, "febrero": 2, "mar": 3,
    "march": 3, "marzo": 3, "apr": 4, "april": 4, "abril": 4, "may": 5, "mayo": 5, "jun": 6,
    "june": 6, "junio": 6, "jul": 7, "july": 7, "julio": 7, "aug": 8, "august": 8, "agosto": 8,
    "sep": 9, "sept": 9, "september": 9, "septiembre": 9, "setiembre": 9, "oct": 10,
    "october": 10, "octubre": 10, "nov": 11, "november": 11, "noviembre": 11, "dec": 12,
    "december": 12, "diciembre": 12,
}  # fmt: skip
_FULL_DATE = re.compile(r"(?<!\d)((?:19|20)\d\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
                        r"(?!\d)")  # fmt: skip
_YEAR_MONTH = re.compile(r"(?<!\d)((?:19|20)\d\d)[-_.](0[1-9]|1[0-2])(?![\d])")
_QUARTER = re.compile(
    r"(?<![a-z0-9])(?:q([1-4])[-_ ]?((?:19|20)\d\d)|((?:19|20)\d\d)[-_ ]?q([1-4]))"
    r"(?![a-z0-9])",
    re.I,
)
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)")
_VERSION = re.compile(
    r"(?<![a-z])(?:v|ver|version|rev|revision|r)[-_. ]?(\d+(?:\.\d+)?)(?![\d])", re.I
)
_STAGES = {"draft": 0, "borrador": 0, "preliminary": 0, "provisional": 0, "final": 900,
           "definitivo": 900, "definitiva": 900, "approved": 950, "aprobado": 950,
           "signed": 1000, "firmado": 1000, "executed": 1000}  # fmt: skip
_AMEND = re.compile(
    r"(?<![a-z])(amendment|amended|addendum|adenda|enmienda|modificaci[oó]n|"
    r"modificacion|novaci[oó]n|variation|change[-_ ]order)(?![a-z])",
    re.I,
)
_COPY = re.compile(r"(?:\(\d+\)|[-_ ]copy|[-_ ]copia)$", re.I)
_TEXT_DATE = re.compile(
    r"(?:effective(?: date| from| as of)?|dated?|fecha(?: de entrada en vigor| efectiva)?|"
    r"en vigor desde|as of)\s*[:\-]?\s*(\d{1,2}\s+(?:de\s+)?[A-Za-zé]+\.?(?:\s+de)?\s+\d{4}|"
    r"[A-Za-z]+\.?\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
    re.I,
)


@dataclass
class DocMeta:
    ref: str  # the document as the user names it: "<folder>/<path in the folder>"
    date: str = ""  # ISO date (or YYYY-MM, YYYY)
    version: str = ""
    stage: int = 500  # draft 0 … none 500 … final 900 … signed 1000; v2 = 502
    amendment: bool = False
    family: str = ""
    authoritative: bool = False
    exclude: bool = False
    supersedes: list[str] = field(default_factory=list)  # refs, set by a person
    superseded_by: str = ""  # ref of the successor, when one is in the folder
    amends: list[str] = field(default_factory=list)  # refs of the agreements it amends
    how: dict = field(default_factory=dict)  # field -> "file name" | "email" | "text" | "you"

    def to_json(self) -> dict:
        out = {
            "ref": self.ref, "date": self.date or None, "version": self.version or None,
            "amendment": self.amendment, "authoritative": self.authoritative,
            "exclude": self.exclude, "supersedes": self.supersedes,
            "superseded_by": self.superseded_by or None, "amends": self.amends,
            "how": self.how,
        }  # fmt: skip
        return out

    @property
    def used(self) -> bool:
        return not self.exclude and not self.superseded_by


def _iso(y: int, m: int | None = None, d: int | None = None) -> str:
    try:
        if d:
            return date(y, m or 1, d).isoformat()
    except ValueError:
        return f"{y:04d}"
    return f"{y:04d}-{m:02d}" if m else f"{y:04d}"


def date_from_name(name: str) -> str:
    stem = PurePosixPath(name).stem
    if m := _FULL_DATE.search(stem):
        return _iso(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m := _YEAR_MONTH.search(stem):
        return _iso(int(m.group(1)), int(m.group(2)))
    if m := _QUARTER.search(stem):
        q = int(m.group(1) or m.group(4))
        y = int(m.group(2) or m.group(3))
        return _iso(y, q * 3)
    years = _YEAR.findall(stem)
    return years[-1] if years else ""


def date_from_text(text: str) -> str:
    """'Effective date: 1 March 2024', 'Fecha: 3 de mayo de 2023', 'Dated 2024-01-31' on the
    first page."""
    m = _TEXT_DATE.search(text[:3000])
    if not m:
        return ""
    s = m.group(1).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        y, mo, d = (int(x) for x in s.split("-"))
        return _iso(y, mo, d)
    if mm := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s):  # day first (Europe)
        return _iso(int(mm.group(3)), int(mm.group(2)), int(mm.group(1)))
    words = re.findall(r"[A-Za-zé]+|\d+", s)
    nums = [int(w) for w in words if w.isdigit()]
    month = next((_MONTHS[w.lower().rstrip(".")] for w in words
                  if w.lower().rstrip(".") in _MONTHS), None)  # fmt: skip
    year = next((n for n in nums if n > 1900), None)
    day = next((n for n in nums if 1 <= n <= 31), None)
    if year and month:
        return _iso(year, month, day)
    return ""


def version_of(name: str) -> tuple[str, int]:
    """('v2', 502), ('final', 900), ('', 500)."""
    stem = PurePosixPath(name).stem.lower()
    words = re.split(r"[^a-záéíóúñ0-9.]+", stem)
    for w in reversed(words):
        if w in _STAGES:
            return w, _STAGES[w]
    if m := _VERSION.search(stem):
        try:
            n = float(m.group(1))
        except ValueError:
            n = 0
        return f"v{m.group(1)}", 500 + int(n * 10) if n < 40 else 899
    return "", 500


def family_of(name: str) -> str:
    """The name without extension, version words, stage words, full dates and copy marks."""
    stem = PurePosixPath(name).stem.lower()
    stem = _COPY.sub("", stem)
    stem = _FULL_DATE.sub(" ", stem)
    stem = _YEAR_MONTH.sub(" ", stem)
    stem = _VERSION.sub(" ", stem)
    words = [w for w in re.split(r"[^a-záéíóúñ0-9]+", stem) if w and w not in _STAGES]
    return " ".join(words)


def infer(ref: str, file_meta: dict, first_page: str) -> DocMeta:
    name = ref.rsplit("!", 1)[-1].rsplit("/", 1)[-1]
    m = DocMeta(ref)
    if d := date_from_name(name):
        m.date, m.how["date"] = d, "file name"
    if file_meta.get("date") and (not m.date or len(m.date) < 10):
        m.date, m.how["date"] = str(file_meta["date"]), "email"
    if not m.date or len(m.date) == 4:
        if d := date_from_text(first_page):
            m.date, m.how["date"] = d, "text"
    m.version, m.stage = version_of(name)
    if m.version:
        m.how["version"] = "file name"
    m.amendment = bool(_AMEND.search(PurePosixPath(name).stem))
    fam = family_of(name)
    if m.amendment:
        fam = " ".join(w for w in fam.split() if not _AMEND.fullmatch(w))
        fam = re.sub(r"\b(no|n|number|num|núm)\s*\d+\b|\b\d+\b$", "", fam).strip()
    m.family = fam
    return m


def apply_precedence(docs: list[DocMeta], overrides: dict[str, dict]) -> dict[str, DocMeta]:
    """Person's choices first, then the inferred supersedes and amends relations."""
    by_ref = {d.ref: d for d in docs}
    for ref, o in overrides.items():
        d = by_ref.get(ref)
        if d is None or not isinstance(o, dict):
            continue
        for k in ("date", "version"):
            if o.get(k):
                setattr(d, k, str(o[k])[:40])
                d.how[k] = "you"
        if "version" in o and o.get("version"):
            d.stage = version_of(f"x {o['version']}")[1]
        for k in ("authoritative", "exclude"):
            if k in o:
                setattr(d, k, bool(o[k]))
                d.how[k] = "you"
        if isinstance(o.get("supersedes"), list):
            d.supersedes = [str(x) for x in o["supersedes"] if str(x) in by_ref and x != ref]
            d.how["supersedes"] = "you"
    live = [d for d in docs if not d.exclude]
    # a person's supersedes
    for d in live:
        for old in d.supersedes:
            if old in by_ref and old != d.ref:
                by_ref[old].superseded_by = d.ref
    # inferred: one family, the highest version, then the latest date, wins
    fams: dict[str, list[DocMeta]] = {}
    for d in live:
        if d.family and not d.amendment and "supersedes" not in d.how:
            fams.setdefault((d.family + "|" + _folder_dir(d.ref)), []).append(d)
    for members in fams.values():
        if len(members) < 2:
            continue
        if not any(x.version or (x.date and len(x.date) >= 7) for x in members):
            continue
        ranked = sorted(members, key=lambda x: (x.stage, _date_key(x.date), x.ref))
        best = ranked[-1]
        for x in ranked[:-1]:
            if (
                not x.superseded_by
                and not x.authoritative
                and (x.stage, _date_key(x.date)) != (best.stage, _date_key(best.date))
            ):
                x.superseded_by = best.ref  # fmt: skip
    # amendments: the agreements of the same family (or every non-amendment in the folder when
    # the family is empty)
    for d in live:
        if not d.amendment:
            continue
        base = [x.ref for x in live if not x.amendment and x.family and d.family
                and (x.family == d.family or x.family.startswith(d.family)
                     or d.family.startswith(x.family))]  # fmt: skip
        d.amends = base
    return by_ref


def _date_key(d: str) -> str:
    return (d or "").ljust(10, "0")


def _folder_dir(ref: str) -> str:
    """Members of one archive or one directory form their own families."""
    head = ref.rsplit("!", 1)[0] if "!" in ref else ref
    return head.rsplit("/", 1)[0] if "/" in head else ""


def describe(d: DocMeta) -> list[str]:
    """Short words for the prompt and the report: dated 2024-03-01, v2, amendment, authoritative,
    supersedes …"""
    out = []
    if d.date:
        out.append(f"dated {d.date}")
    if d.version:
        out.append(d.version)
    if d.authoritative:
        out.append("authoritative")
    if d.amendment:
        out.append(
            "amendment"
            + (f" to {', '.join(_short(x) for x in d.amends[:2])}" if d.amends else "")
            + " (prevails over the agreement)"
        )
    return out


def _short(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]
