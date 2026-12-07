"""Deterministic document checks (PLAN_V4 §6.6): free, no model, the non-academic counterpart of
the bibliography checks.

- CLAUSE_NOT_FOUND: a clause, article or section the statement names that the reference document
  (or a linked source's anchor) does not have;
- UNDEFINED_TERM: a capitalised term used as a defined term ("the Termination Fee") that the
  source neither defines nor mentions;
- AMOUNT_NOT_IN_SOURCE / DATE_NOT_IN_SOURCE: an amount, percentage, period or date of the
  statement that appears nowhere in its source and cannot be computed from the source's own
  amounts, periods and dates (a monthly fee × 12, a start date + a term);
- ARITHMETIC_MISMATCH: "fell 0.8 points from 12.4% to 11.8%" inside the document;
- DATE_ARITHMETIC: "from 1 March 2025 for 24 months, until 1 March 2028" inside a sentence;
- BROKEN_LINK / BROKEN_ANCHOR: a relative link to a missing file, a `#anchor` with no heading.

They are reported with the bibliography checks (`integrity[]`, group `document`), in English or
Spanish, and never change a verdict.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from texclaim.reporting.integrity import Issue

DOC_CODES = {
    "CLAUSE_NOT_FOUND": "error", "UNDEFINED_TERM": "warning", "AMOUNT_NOT_IN_SOURCE": "warning",
    "DATE_NOT_IN_SOURCE": "warning", "ARITHMETIC_MISMATCH": "error", "DATE_ARITHMETIC": "error",
    "BROKEN_LINK": "error", "BROKEN_ANCHOR": "warning",
}  # fmt: skip

# ---- numbers -------------------------------------------------------------------------------
_NUM = r"\d{1,3}(?:[,.   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_MULT = (r"(?:million|millions|billion|thousand|mn|bn|m|k|millones|mill[oó]n|"
         r"mil millones|millardos?|mil)\b")  # fmt: skip
_CUR_BEFORE = r"(?:US\$|USD|EUR|GBP|[$€£])"
_CUR_AFTER = r"(?:€|euros?|dollars?|USD|EUR|GBP|pounds?|d[oó]lares|libras)\b"
_AMOUNT = re.compile(
    rf"(?P<c1>{_CUR_BEFORE})\s?(?P<n1>{_NUM})(?:\s?(?P<m1>{_MULT}))?"
    rf"|(?<![\w.,])(?P<n2>{_NUM})\s?(?:(?P<m2>{_MULT})\s?(?:de\s+)?)?(?P<c2>{_CUR_AFTER})",
    re.I,
)
_PERCENT = re.compile(rf"(?<![\w.,])(?P<n>{_NUM})\s?(?:%|per ?cent\b|percent\b|por ciento\b)", re.I)
_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "eighteen": 18,
    "twenty": 20, "twenty-four": 24, "thirty": 30, "thirty-six": 36, "forty-five": 45,
    "sixty": 60, "ninety": 90, "uno": 1, "un": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4,
    "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "doce": 12,
    "quince": 15, "veinte": 20, "veinticuatro": 24, "treinta": 30, "sesenta": 60, "noventa": 90,
}  # fmt: skip
_UNIT = (r"(?P<u>(?:business |working |calendar )?(?:days?|weeks?|months?|years?)|"
         r"d[ií]as(?: h[aá]biles| naturales)?|semanas?|mes(?:es)?|años?)")  # fmt: skip
_DURATION = re.compile(
    rf"(?:(?P<w>{'|'.join(sorted(_WORDS, key=len, reverse=True))})\s*)?(?:\(\s*)?"
    rf"(?P<n>\d{{1,4}})?(?:\s*\))?[\s-]*{_UNIT}\b",
    re.I,
)


def parse_number(s: str, language: str = "en") -> float | None:
    s = s.replace(" ", "").replace(" ", "").replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s:
        parts = s.split(",")
        if all(len(p) == 3 for p in parts[1:]) and (len(parts) > 2 or language != "es"):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 or (language == "es" and len(parts[1]) == 3):
            s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


_SCALE = {"thousand": 1e3, "k": 1e3, "mil": 1e3, "million": 1e6, "millions": 1e6, "mn": 1e6,
          "m": 1e6, "millones": 1e6, "millón": 1e6, "millon": 1e6, "billion": 1e9, "bn": 1e9,
          "mil millones": 1e9, "millardo": 1e9, "millardos": 1e9}  # fmt: skip


def _decimals(s: str) -> int:
    m = re.search(r"[.,](\d{1,2})$", s.strip())
    return len(m.group(1)) if m else 0


@dataclass
class Quantity:
    kind: str  # amount | percent | duration
    value: float  # amounts in units; durations in days (months = 30.44, years = 365.25)
    text: str
    tol: float  # how far a source value may be and still count as the same (rounding)
    unit: str = ""  # duration unit: day | week | month | year


def amounts(text: str, language: str = "en") -> list[Quantity]:
    out = []
    for m in _AMOUNT.finditer(text or ""):
        raw = m.group("n1") or m.group("n2")
        v = parse_number(raw, language)
        if v is None:
            continue
        mult = (m.group("m1") or m.group("m2") or "").lower()
        scale = _SCALE.get(mult, 1.0)
        dec = _decimals(raw)
        tol = max(abs(v * scale) * 0.0005, 0.5 * 10 ** (-dec) * scale if scale > 1 else 0.005)
        out.append(Quantity("amount", v * scale, m.group(0).strip(), tol))
    for m in _PERCENT.finditer(text or ""):
        raw = m.group("n")
        v = parse_number(raw, language)
        if v is not None:
            out.append(Quantity("percent", v, m.group(0).strip(), 0.5 * 10 ** (-_decimals(raw))))
    return out


_DAYS = {"day": 1, "week": 7, "month": 30.44, "year": 365.25}


def _unit(u: str) -> str:
    u = u.lower()
    for k, names in (("day", ("day", "día", "dia")), ("week", ("week", "semana")),
                     ("month", ("month", "mes")), ("year", ("year", "año")) ):  # fmt: skip
        if any(n in u for n in names):
            return k
    return "day"


def durations(text: str) -> list[Quantity]:
    out = []
    for m in _DURATION.finditer(text or ""):
        n = int(m.group("n")) if m.group("n") else _WORDS.get((m.group("w") or "").lower())
        if not n:
            continue
        u = _unit(m.group("u"))
        out.append(Quantity("duration", float(n), m.group(0).strip(), 0.0, u))
    return out


# ---- dates ---------------------------------------------------------------------------------
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12, "jan": 1,
    "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10,
    "nov": 11, "dec": 12, "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5,
    "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}  # fmt: skip
ES_MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
             "septiembre", "octubre", "noviembre", "diciembre"]  # fmt: skip
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATES = [
    (re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th|º)?\s+(?:of\s+|de\s+)?(?P<m>{_MON})\.?,?\s+"
                rf"(?:de(?:l)?\s+)?(?P<y>\d{{4}})\b", re.I), "dmy"),
    (re.compile(rf"\b(?P<m>{_MON})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}})\b",
                re.I), "mdy"),
    (re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b"), "iso"),
    (re.compile(r"\b(?P<a>\d{1,2})[/.](?P<b>\d{1,2})[/.](?P<y>\d{4})\b"), "num"),
]  # fmt: skip
_MONTH_YEAR = re.compile(rf"\b(?P<m>{_MON})\.?\s+(?:de(?:l)?\s+)?(?P<y>\d{{4}})\b", re.I)


@dataclass
class Found:
    dates: list[date]  # the possible readings (a numeric date may be day- or month-first)
    text: str
    start: int


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def dates(text: str) -> list[Found]:
    out: list[Found] = []
    taken: list[tuple[int, int]] = []
    for rx, kind in _DATES:
        for m in rx.finditer(text or ""):
            if any(a <= m.start() < b for a, b in taken):
                continue
            y = int(m.group("y"))
            if kind == "num":
                a, b = int(m.group("a")), int(m.group("b"))
                cands = [x for x in (_mk(y, b, a), _mk(y, a, b)) if x]
            else:
                mon = m.group("m")
                mo = int(mon) if mon.isdigit() else _MONTHS.get(mon.lower().rstrip("."), 0)
                cands = [x for x in [_mk(y, mo, int(m.group("d")))] if x]
            if cands:
                out.append(Found(list(dict.fromkeys(cands)), m.group(0), m.start()))
                taken.append((m.start(), m.end()))
    return sorted(out, key=lambda f: f.start)


def month_years(text: str) -> set[tuple[int, int]]:
    return {(int(m.group("y")), _MONTHS[m.group("m").lower().rstrip(".")])
            for m in _MONTH_YEAR.finditer(text or "")}  # fmt: skip


def add(d: date, q: Quantity, sign: int = 1) -> date:
    n = int(q.value) * sign
    if q.unit in ("month", "year"):
        months = n * (12 if q.unit == "year" else 1)
        y, mo = divmod(d.month - 1 + months, 12)
        y += d.year
        return date(y, mo + 1, min(d.day, calendar.monthrange(y, mo + 1)[1]))
    return d + timedelta(days=n * (7 if q.unit == "week" else 1))


def _near(a: date, b: date) -> bool:
    return abs((a - b).days) <= 1


# ---- messages ------------------------------------------------------------------------------
MSG = {
    "en": {
        "CLAUSE_NOT_FOUND": "“{ref}”: {where} has no {what} {num}",
        "UNDEFINED_TERM": "“{term}” reads as a defined term, but {where} neither defines nor "
                          "mentions it",
        "AMOUNT_NOT_IN_SOURCE": "{q} appears nowhere in {where} (and is not a simple product or "
                                "sum of its amounts)",
        "DATE_NOT_IN_SOURCE": "{q} appears nowhere in {where} and does not follow from its dates "
                              "and periods",
        "ARITHMETIC_MISMATCH": "{what}: from {a} to {b} is {calc}, not {x}",
        "DATE_ARITHMETIC": "{d1} plus {dur} is {calc}, not {d2}",
        "BROKEN_LINK": "the link to {target} points to a file that does not exist",
        "BROKEN_ANCHOR": "the link to #{target} points to a heading that does not exist",
        "ref_doc": "the reference document ({name})", "src": "the cited source ({name})",
        "clause": "clause, article or section", "annex": "schedule or annex", "table": "table",
        "points": "{v} points", "pct": "a change of {v}%", "rise": "a rise", "fall": "a fall",
        "direction": "{what}: from {a} to {b} is a {dir}, not a {said}",
    },
    "es": {
        "CLAUSE_NOT_FOUND": "«{ref}»: {where} no tiene {what} {num}",
        "UNDEFINED_TERM": "«{term}» parece un término definido, pero {where} no lo define ni lo "
                          "menciona",
        "AMOUNT_NOT_IN_SOURCE": "{q} no aparece en {where} (ni es un producto o una suma simple "
                                "de sus importes)",
        "DATE_NOT_IN_SOURCE": "{q} no aparece en {where} ni se deduce de sus fechas y plazos",
        "ARITHMETIC_MISMATCH": "{what}: de {a} a {b} hay {calc}, no {x}",
        "DATE_ARITHMETIC": "{d1} más {dur} es {calc}, no {d2}",
        "BROKEN_LINK": "el enlace a {target} apunta a un archivo que no existe",
        "BROKEN_ANCHOR": "el enlace a #{target} apunta a un encabezado que no existe",
        "ref_doc": "el documento de referencia ({name})", "src": "la fuente citada ({name})",
        "clause": "cláusula, artículo ni sección", "annex": "anexo", "table": "tabla",
        "points": "{v} puntos", "pct": "una variación del {v} %", "rise": "una subida",
        "fall": "una bajada",
        "direction": "{what}: de {a} a {b} hay {dir}, no {said}",
    },
}  # fmt: skip


def _fmt_num(v: float, language: str = "en") -> str:
    s = f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v - round(v)) > 1e-9 else f"{v:,.0f}"
    if language == "es":  # 1.234,5
        s = s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return s


# ---- the checks ----------------------------------------------------------------------------
_CHANGE_WORD = (r"(?P<verb>rose|risen|increased|grew|went up|climbed|jumped|gained|fell|fallen|"
                r"decreased|declined|dropped|went down|lost|aument[oó]|creci[oó]|subi[oó]|"
                r"cay[oó]|baj[oó]|disminuy[oó]|se redujo|descendi[oó]|retrocedi[oó])")  # fmt: skip
_UP = re.compile(r"rose|risen|increased|grew|went up|climbed|jumped|gained|aument|creci|subi", re.I)
_PNUM = r"\d+(?:[.,]\d+)?"
_CHANGE = [
    re.compile(_CHANGE_WORD + rf"\s+(?:by\s+|en\s+|un\s+|una\s+)?(?P<x>{_PNUM})\s*"
               r"(?P<xu>percentage points?|points?|pp\b|p\.p\.|puntos(?: porcentuales)?|%|"
               r"per ?cent|por ciento)?\s*,?\s+(?:from|de|desde)\s+(?:un\s+|el\s+)?"
               rf"(?P<a>{_PNUM})\s*(?P<au>%)?\s+(?:to|a|hasta|al)\s+(?:un\s+|el\s+)?"
               rf"(?P<b>{_PNUM})\s*(?P<bu>%)?", re.I),
    re.compile(_CHANGE_WORD + rf"\s+(?:from|de|desde)\s+(?:un\s+|el\s+)?(?P<a>{_PNUM})\s*"
               rf"(?P<au>%)?\s+(?:to|a|hasta|al)\s+(?:un\s+|el\s+)?(?P<b>{_PNUM})\s*(?P<bu>%)?"
               rf"\s*,?\s*(?:\(|,|;)?\s*(?:a |an |un |una |or |o )?(?:\w+\s+)?(?:of\s+|de\s+)?"
               rf"(?P<x>{_PNUM})\s*(?P<xu>percentage points?|points?|pp\b|puntos(?: porcentuales)?"
               r"|%|per ?cent|por ciento)", re.I),
]  # fmt: skip


def arithmetic(text: str, language: str, msg: dict) -> list[str]:
    """Stated changes that do not match their two stated values."""
    out = []
    for rx in _CHANGE:
        for m in rx.finditer(text or ""):
            a, b, x = (parse_number(m.group(k), language) for k in ("a", "b", "x"))
            if a is None or b is None or x is None:
                continue
            xu = (m.group("xu") or "").lower()
            up = bool(_UP.search(m.group("verb")))
            what = m.group(0)[:60].strip()
            if (b > a) != up and a != b:
                said = msg["rise"] if up else msg["fall"]
                real = msg["fall"] if up else msg["rise"]
                out.append(msg["direction"].format(what=what, a=_fmt_num(a, language),
                                                   b=_fmt_num(b, language),
                                                   dir=real, said=said))  # fmt: skip
                continue
            tol = 0.5 * 10 ** (-_decimals(m.group("x"))) + 1e-9
            diff = abs(b - a)
            pct = abs(b - a) / abs(a) * 100 if a else None
            percent_word = xu.startswith(("%", "per", "por"))
            ok = abs(diff - x) <= tol or (percent_word and pct is not None
                                           and abs(pct - x) <= max(tol, 0.5))  # fmt: skip
            if not ok:
                as_pct = percent_word and pct and not (m.group("au") or m.group("bu"))
                if as_pct:
                    calc = msg["pct"].format(v=_fmt_num(round(pct, 1), language))
                else:
                    calc = msg["points"].format(v=_fmt_num(round(diff, 2), language))
                out.append(msg_text(msg, "ARITHMETIC_MISMATCH", what=what, a=m.group("a"),
                                    b=m.group("b"), calc=calc, x=m.group("x") + (
                                        f" {xu}" if xu else "")))  # fmt: skip
    return out


def msg_text(msg: dict, code: str, **kw) -> str:
    return msg[code].format(**kw)


_TERM_LINK = re.compile(
    r"(?:\b(?:the|a|an|any|each|el|la|los|las|del|al|un|una)\s+|[\"“«])"
    r"(?P<t>[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:[ -][A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){0,3})\b[\"”»]?"
)
_NOT_TERMS = {m.capitalize() for m in _MONTHS} | {
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "Company",
    "Board", "Government", "Ministry", "European Union", "United States", "United Kingdom",
}  # fmt: skip


def undefined_terms(statement: str, st, source_text: str) -> list[str]:
    if len(st.definitions) < 2:
        return []
    out = []
    for m in _TERM_LINK.finditer(statement):
        t = m.group("t").strip()
        if t in _NOT_TERMS or t in st.definitions or t in out:
            continue
        if re.search(rf"\b{re.escape(t)}\b", source_text):
            continue
        if any(re.search(rf"\b{re.escape(w)}\b", source_text) for w in t.split()) and " " not in t:
            continue
        out.append(t)
    return out


def _source_quantities(text: str, language: str):
    am = amounts(text, language)
    du = durations(text)
    ds = dates(text)
    return am, du, ds


def _amount_found(q: Quantity, src: list[Quantity], durs: list[Quantity]) -> bool:
    same = [s for s in src if s.kind == q.kind]
    if any(abs(s.value - q.value) <= max(q.tol, s.tol) for s in same):
        return True
    if q.kind != "amount":
        return False
    mults = {2, 3, 4, 6, 12, 24, 36, 48, 52, 60} | {int(d.value) for d in durs if d.value <= 120}
    vals = [s.value for s in same][:80]
    for v in vals:
        if any(abs(v * k - q.value) <= q.tol for k in mults):
            return True
        if v and any(abs(q.value * k - v) <= q.tol * k for k in mults):
            return True
    for i, v in enumerate(vals):
        for w in vals[i + 1 :]:
            if abs(v + w - q.value) <= q.tol or abs(abs(v - w) - q.value) <= q.tol:
                return True
    return False


def _duration_found(q: Quantity, src: list[Quantity]) -> bool:
    days = q.value * _DAYS[q.unit]
    return any(abs(s.value * _DAYS[s.unit] - days) <= 1.0 for s in src)


def _date_found(f: Found, src: list[Found], durs: list[Quantity]) -> bool:
    for d in f.dates:
        if any(d in x.dates for x in src):
            return True
        for x in src:
            for s in x.dates:
                for q in durs:
                    for sign in (1, -1):
                        try:
                            if _near(add(s, q, sign), d):
                                return True
                        except (ValueError, OverflowError):
                            continue
    return False


_SPAN_WORDS = re.compile(r"\b(for|term of|period of|plazo de|durante|por|after|después|tras|"
                         r"until|ending|expiring|expires|ends|to|hasta|through)\b")  # fmt: skip


def date_arithmetic(text: str, msg: dict, language: str) -> list[str]:
    """`from DATE for N months, until DATE2` inside one sentence."""
    ds = dates(text)
    if len(ds) != 2:
        return []
    du = [q for q in durations(text[ds[0].start : ds[1].start]) if q.value]
    if len(du) != 1:
        return []
    between = text[ds[0].start : ds[1].start].lower()
    if not _SPAN_WORDS.search(between):
        return []
    q = du[0]
    for d1 in ds[0].dates:
        for d2 in ds[1].dates:
            calc = add(d1, q)
            if _near(calc, d2) or _near(calc - timedelta(days=1), d2):
                return []
    d1, d2 = ds[0].dates[0], ds[1].dates[0]
    calc = add(d1, q)
    shown = (f"{calc.day} de {ES_MONTHS[calc.month - 1]} de {calc.year}" if language == "es"
             else f"{calc.day} {calendar.month_name[calc.month]} {calc.year}")  # fmt: skip
    return [msg_text(msg, "DATE_ARITHMETIC", d1=ds[0].text, dur=q.text, calc=shown, d2=ds[1].text)]


def compute_doc_checks(prep, conn: sqlite3.Connection, language: str = "en") -> list[Issue]:
    """Every deterministic document check of a prepared check (non-academic profiles, or any
    profile checked against a reference document)."""
    from texclaim import profiles
    from texclaim.formats.citations import is_generated
    from texclaim.sources.structure import infer, pinpoints

    reference = getattr(prep, "reference", None)
    if profiles.is_academic(prep.profile) and not reference:
        return []
    msg = MSG.get(language, MSG["en"])
    issues: list[Issue] = []
    texts: dict[str, str] = {}

    def text_of(sha: str | None) -> str:
        if not sha:
            return ""
        if sha not in texts:
            rows = conn.execute("SELECT text FROM source_pages WHERE text_sha256=?"
                                " ORDER BY page_index", (sha,)).fetchall()  # fmt: skip
            texts[sha] = "\n\n".join(r["text"] for r in rows)
        return texts[sha]

    structures: dict[str, object] = {}
    tabled: dict[str, bool] = {}

    def is_table(sha: str) -> bool:
        if sha not in tabled:
            from texclaim.tables.service import has_tables

            tabled[sha] = has_tables(conn, sha)
        return tabled[sha]

    def structure(sha: str):
        if sha not in structures:
            structures[sha] = infer(text_of(sha))
        return structures[sha]

    def add_issue(code: str, detail: str, key: str | None, file: str, line: int | None) -> None:
        issues.append(Issue(code, DOC_CODES[code], detail, key, file, line))

    seen_checks: set[tuple] = set()
    for c in prep.parsed.claims:
        stmt = re.sub(r"\s*\[@[^\]]*\]", "", c.text_norm or "")
        where_line = (c.file_path, c.line_start)
        # inside the document: arithmetic and date arithmetic
        for d in arithmetic(stmt, language, msg):
            if ("A", d) not in seen_checks:
                seen_checks.add(("A", d))
                add_issue("ARITHMETIC_MISMATCH", d, None, *where_line)
        for d in date_arithmetic(stmt, msg, language):
            add_issue("DATE_ARITHMETIC", d, None, *where_line)
        # against its sources: the reference document, cited links and footnotes
        targets: list[tuple[str, str, str, str]] = []  # (key, sha, where, notes)
        for cit in c.citations:
            if cit.bib_key == "@doc" and reference:
                where = msg["ref_doc"].format(name=reference["name"])
                targets.append(("@doc", reference["text_sha256"], where, ""))
            elif is_generated(cit.bib_key):
                r = prep.results.get(cit.bib_key)
                if r is not None and r.text_sha256 and r.status == "FULL_TEXT":
                    where = msg["src"].format(name=r.version or cit.bib_key)
                    notes = " ".join(filter(None, [cit.prenote, cit.postnote]))
                    targets.append((cit.bib_key, r.text_sha256, where, notes))
        for key, sha, where, notes in dict.fromkeys(targets):
            src = text_of(sha)
            if not src.strip():
                continue
            st = structure(sha)
            refs = pinpoints(stmt) if key == "@doc" else pinpoints(notes)
            for p in refs:
                if p.kind not in ("clause", "annex", "table"):
                    continue
                have = st.find(p.kind, p.number)
                enough = st.has_clauses() if p.kind == "clause" else any(
                    s.kind == p.kind for s in st.sections)  # fmt: skip
                if have is None and enough:
                    add_issue("CLAUSE_NOT_FOUND", msg_text(
                        msg, "CLAUSE_NOT_FOUND", ref=p.text, where=where, what=msg[p.kind],
                        num=p.number), key, *where_line)  # fmt: skip
            for t in undefined_terms(stmt, st, src):
                add_issue("UNDEFINED_TERM", msg_text(msg, "UNDEFINED_TERM", term=t, where=where),
                          key, *where_line)  # fmt: skip
            if is_table(sha):  # the table lookup checks its figures cell by cell (phase 27b)
                continue
            s_am, s_du, s_ds = _source_quantities(src, language)
            for q in amounts(stmt, language):
                if not _amount_found(q, s_am, s_du):
                    add_issue(
                        "AMOUNT_NOT_IN_SOURCE",
                        msg_text(msg, "AMOUNT_NOT_IN_SOURCE", q=q.text, where=where),
                        key,
                        *where_line,
                    )
            for q in durations(stmt):
                if not _duration_found(q, s_du):
                    add_issue(
                        "AMOUNT_NOT_IN_SOURCE",
                        msg_text(msg, "AMOUNT_NOT_IN_SOURCE", q=q.text, where=where),
                        key,
                        *where_line,
                    )
            for f in dates(stmt):
                if not _date_found(f, s_ds, s_du):
                    add_issue(
                        "DATE_NOT_IN_SOURCE",
                        msg_text(msg, "DATE_NOT_IN_SOURCE", q=f.text, where=where),
                        key,
                        *where_line,
                    )
    original = getattr(getattr(prep, "fmt", None), "original", None)
    for link in getattr(prep, "links", []) or []:
        if link.kind in ("file", "intranet") and link.exists is False:
            add_issue("BROKEN_LINK", msg_text(msg, "BROKEN_LINK", target=link.url or link.path),
                      link.key or None, original or "", link.line or None)  # fmt: skip
        elif link.kind == "xref" and link.exists is False and link.anchor:
            add_issue("BROKEN_ANCHOR", msg_text(msg, "BROKEN_ANCHOR", target=link.anchor),
                      None, original or "", link.line or None)  # fmt: skip
    uniq: dict[str, Issue] = {}
    for i in issues:
        uniq.setdefault(i.issue_id, i)
    return list(uniq.values())
