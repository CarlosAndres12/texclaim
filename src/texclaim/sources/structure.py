"""Clause, article and section structure of a source, and pinpoint references into it
(PLAN_V4 §6.4).

The structure is inferred from the stored text (numbered headings and paragraphs: "7.2 Payment",
"Clause 7.2", "Article 23", "Schedule B", "Table 3"), cached per text fingerprint. A statement's
pinpoints ("clause 7.2", "art. 23.2", "Section 4 of the audit", "Table 3", `Sheet!B12`,
"00:14:32") resolve to character ranges of the source; the evidence of a check holds those ranges
plus the definitions of the capitalised terms they use and the clauses they cross-refer to.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from functools import lru_cache

# a numbered line: "7.", "7.2", "7.2.1", "Clause 7.2", "Article 23", "Section 4", "§ 4", "12.3(b)"
_NUMBERED = re.compile(  # at a line start, or after a sentence (PDF text joins lines)
    r"(?:^|(?<=[.;:] )|(?<=[.;:]\n))[ \t]*(?:(?P<word>clause|cl[aá]usula|article|art[ií]culo|"
    r"art\.|section|secci[oó]n|paragraph|apartado|§)\s*)?(?P<num>\d{1,3}(?:\.\d{1,3}){0,3})(?:\.(?!\d))?"
    r"(?:\s*\((?P<sub>[a-z]{1,3}|[ivx]{1,4})\))?[ \t]+(?=(?P<rest>\S[^\n]{0,200}))",
    re.I | re.M,
)
_LETTERED = re.compile(
    r"(?:^|(?<=[.;:] ))[ \t]*(?P<word>schedule|annex|appendix|exhibit|anexo|ap[eé]ndice)\s+"
    r"(?P<num>[A-Z0-9]{1,3})\b(?![.,;])[^\n]{0,80}",
    re.I | re.M,
)
_TABLE = re.compile(r"^[ \t]*(?P<word>table|tabla|cuadro)\s+(?P<num>\d{1,3})\b[^\n]{0,160}$",
                    re.I | re.M)  # fmt: skip
_SUBITEM = re.compile(r"^[ \t]*\((?P<sub>[a-z]{1,2}|[ivx]{1,4})\)\s+\S", re.M)
_TIMESTAMP = re.compile(r"\b(\d{1,2}:\d{2}:\d{2})(?:[.,]\d+)?\b")
_CELL = re.compile(r"(?P<sheet>[A-Za-z][\w .-]{0,30})!\$?(?P<col>[A-Z]{1,3})\$?(?P<row>\d{1,6})\b")

# definitions: "Term" means …, (the "Term"), "Term": …, se entenderá por "Term" …
_Q = r"[\"“”«»']"
_DEFS = [
    re.compile(_Q + r"(?P<t>[A-ZÁÉÍÓÚÑ][^\"“”«»'\n]{1,60})" + _Q + r"\s*(?:shall\s+)?(?:means?|"
               r"refers? to|shall have the meaning|has the meaning|significa|se refiere a|"
               r"tendr[aá] el significado|designa)\b", re.M),
    re.compile(r"\((?:the|hereinafter(?: the)?|hereinafter referred to as(?: the)?|en adelante,?"
               r"(?: el| la| los| las)?|el|la)\s*" + _Q + r"(?P<t>[A-ZÁÉÍÓÚÑ][^\"“”«»'\n]{1,60})"
               + _Q + r"\)"),
    re.compile(r"^[ \t]*(?:\d+(?:\.\d+)*\.?\s+)?" + _Q + r"?(?P<t>[A-ZÁÉÍÓÚÑ][\w ]{1,40}?)" + _Q
               + r"?\s*:\s+(?:means|is|significa|es)\b", re.M),
    re.compile(r"(?:se entender[aá] por|se entiende por|se define como)\s+" + _Q
               + r"(?P<t>[A-ZÁÉÍÓÚÑ][^\"“”«»'\n]{1,60})" + _Q, re.I),
]  # fmt: skip

# pinpoints in a statement
_REF_WORDS = (r"clauses?|cl\.|cl[aá]usulas?|sections?|secs?\.|secci[oó]n|secciones|"
              r"articles?|arts?\.|art[ií]culos?|paragraphs?|paras?\.|apartados?|§§?")  # fmt: skip
_REF_WORD = rf"(?P<word>{_REF_WORDS})"
_REF_NUM = r"\d{1,3}(?:\.\d{1,3}){0,3}(?:\s*\([a-z]{1,3}\))?"
_REFS = re.compile(
    rf"\b{_REF_WORD}\s*(?P<nums>{_REF_NUM}(?:\s*(?:,|and|y|or|o|&|to|a|–|-)\s*{_REF_NUM})*)",
    re.I,
)
_LETTER_REF = re.compile(
    r"\b(?P<word>schedule|annex|appendix|exhibit|anexo|ap[eé]ndice)\s+(?P<num>[A-Z0-9]{1,3})\b",
    re.I,
)
_TABLE_REF = re.compile(r"\b(?P<word>table|tabla|cuadro)\s+(?P<num>\d{1,3})\b", re.I)
_XREF = re.compile(rf"\b(?:{_REF_WORDS})\s*(?P<num>\d{{1,3}}(?:\.\d{{1,3}}){{0,3}})", re.I)


@dataclass
class Section:
    kind: str  # clause | annex | table
    number: str  # "7.2", "B", "3"
    title: str
    start: int  # offsets into the source's full text
    end: int
    depth: int = 1

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.number.lower()}"


@dataclass
class Structure:
    sections: list[Section] = field(default_factory=list)
    definitions: dict[str, tuple[int, int]] = field(default_factory=dict)  # term → range
    text: str = ""

    def find(self, kind: str, number: str) -> Section | None:
        key = f"{kind}:{number.lower()}"
        for s in self.sections:
            if s.key == key:
                return s
        return None

    @property
    def clause_numbers(self) -> set[str]:
        return {s.number for s in self.sections if s.kind == "clause"}

    def has_clauses(self) -> bool:
        return sum(1 for s in self.sections if s.kind == "clause") >= 3


@dataclass
class Pinpoint:
    kind: str  # clause | annex | table | cell | time
    number: str  # "7.2" / "B" / "3" / "Sheet1!B12" / "00:14:32"
    text: str  # as written in the statement
    sub: str | None = None  # "(b)" of "clause 7.2(b)"


def _sentence_end(text: str, start: int) -> int:
    m = re.search(r"(?<=[.;])\s|\n\s*\n|\n(?=\s*(?:\d+(?:\.\d+)*\.?\s|\(\w{1,4}\)\s))",
                  text[start : start + 1500])  # fmt: skip
    return start + (m.end() if m else min(len(text) - start, 600))


def infer(text: str) -> Structure:
    """Sections and definitions of a source text."""
    st = Structure(text=text)
    found: list[Section] = []
    last_top = 0
    for m in _NUMBERED.finditer(text):
        num = m.group("num")
        rest = m.group("rest")
        top = int(num.split(".")[0])
        # a numbered line, not a number starting a sentence ("30 days after …", "2 of the …")
        word = m.group("word")
        if not word and "." not in num:
            if not (rest[:1].isupper() or rest[:1] == "(") or top > 60:
                continue
            heading = len(rest) <= 60 and not rest.rstrip().endswith((".", ",", ";"))
            if top > last_top + 3 and last_top and not heading:  # "45 Employees …"
                continue
        if re.match(r"^(?:%|per cent|percent|days?|months?|years?|€|\$|EUR|USD)\b", rest, re.I):
            continue
        last_top = max(last_top, top) if "." not in num else last_top
        title = re.split(r"(?<=[.:;])\s", rest, maxsplit=1)[0][:80]
        found.append(
            Section("clause", num, title.strip(), m.start(), m.start(), num.count(".") + 1)
        )
    for rx, kind in ((_LETTERED, "annex"), (_TABLE, "table")):
        for m in rx.finditer(text):
            num = m.group("num").upper() if kind == "annex" else m.group("num")
            found.append(Section(kind, num, m.group(0).strip()[:80], m.start(), m.start(), 0))
    found.sort(key=lambda s: s.start)
    for i, s in enumerate(found):
        end = len(text)
        for t in found[i + 1 :]:
            if s.kind == "clause" and t.kind == "clause" and t.depth <= s.depth:
                end = t.start
                break
            if s.kind != "clause" and t.kind == s.kind:
                end = t.start
                break
            if t.kind == "annex" and s.kind == "clause":
                end = t.start
                break
        if s.kind == "table":
            end = min(end, s.start + 3000)
        s.end = end
    seen: set[str] = set()
    for s in found:  # the first occurrence of a number wins (a table of contents comes first)
        if s.key in seen:
            prev = next(p for p in st.sections if p.key == s.key)
            if prev.end - prev.start < 120 <= s.end - s.start:  # the earlier one was a TOC line
                st.sections.remove(prev)
                st.sections.append(s)
            continue
        seen.add(s.key)
        st.sections.append(s)
    st.sections.sort(key=lambda s: s.start)
    for rx in _DEFS:
        for m in rx.finditer(text):
            term = " ".join(m.group("t").split()).strip(" ,.")
            if 1 < len(term) <= 60 and term not in st.definitions:
                a = text.rfind("\n", 0, m.start()) + 1
                st.definitions[term] = (a, _sentence_end(text, m.end()))
    return st


@lru_cache(maxsize=32)
def _infer_cached(text: str) -> Structure:
    return infer(text)


def of_source(conn: sqlite3.Connection, text_sha256: str) -> Structure:
    """The structure of a stored source text (cached in memory by its text)."""
    rows = conn.execute(
        "SELECT text FROM source_pages WHERE text_sha256=? ORDER BY page_index", (text_sha256,)
    ).fetchall()
    return _infer_cached("\n\n".join(r["text"] for r in rows))


def _expand(nums: str) -> list[str]:
    out: list[str] = []
    parts = re.split(r"\s*(?:,|and|y|or|o|&)\s*", nums)
    for part in parts:
        m = re.match(
            r"^(\d{1,3}(?:\.\d{1,3}){0,3})(?:\s*\(([a-z]{1,3})\))?"
            r"(?:\s*(?:to|a|–|-)\s*(\d{1,3}(?:\.\d{1,3}){0,3}))?$",
            part.strip(),
        )
        if not m:
            continue
        a, b = m.group(1), m.group(3)
        out.append(a + (f"({m.group(2)})" if m.group(2) else ""))
        if b and a.rsplit(".", 1)[0] == b.rsplit(".", 1)[0] and a.count(".") == b.count("."):
            lo, hi = int(a.rsplit(".", 1)[-1]), int(b.rsplit(".", 1)[-1])
            head = a.rsplit(".", 1)[0] + "." if "." in a else ""
            out += [f"{head}{k}" for k in range(lo + 1, min(hi, lo + 20) + 1)]
    return out


def pinpoints(text: str) -> list[Pinpoint]:
    """Pinpoint references written in a statement (or a citation's locator)."""
    out: list[Pinpoint] = []
    for m in _REFS.finditer(text or ""):
        for n in _expand(m.group("nums")):
            sub = None
            if mm := re.match(r"^(.*?)\(([a-z]{1,3})\)$", n):
                n, sub = mm.group(1).strip(), mm.group(2)
            out.append(Pinpoint("clause", n, m.group(0).strip(), sub))
    for m in _LETTER_REF.finditer(text or ""):
        out.append(Pinpoint("annex", m.group("num").upper(), m.group(0)))
    for m in _TABLE_REF.finditer(text or ""):
        out.append(Pinpoint("table", m.group("num"), m.group(0)))
    for m in _CELL.finditer(text or ""):
        out.append(Pinpoint("cell", f"{m.group('sheet').strip()}!{m.group('col')}{m.group('row')}",
                            m.group(0)))  # fmt: skip
    for m in _TIMESTAMP.finditer(text or ""):
        out.append(Pinpoint("time", m.group(1), m.group(0)))
    seen, uniq = set(), []
    for p in out:
        if (p.kind, p.number, p.sub) not in seen:
            seen.add((p.kind, p.number, p.sub))
            uniq.append(p)
    return uniq


def _ts_seconds(ts: str) -> int:
    h, m, s = (int(x) for x in ts.split(":"))
    return h * 3600 + m * 60 + s


def locate(st: Structure, p: Pinpoint) -> tuple[int, int] | None:
    """The character range of the source a pinpoint refers to, or None."""
    text = st.text
    if p.kind in ("clause", "annex", "table"):
        s = st.find(p.kind, p.number)
        if s is None and p.kind == "clause" and "." in p.number:
            return None
        if s is None:
            return None
        if p.sub:  # "(b)" inside the clause
            sub = re.search(rf"^[ \t]*\({re.escape(p.sub)}\)\s", text[s.start : s.end], re.M)
            if sub:
                a = s.start + sub.start()
                nxt = _SUBITEM.search(text, a + 4, s.end)
                return (s.start, min(s.end, s.start + 300)) if a - s.start > 300 else (
                    s.start, nxt.start() if nxt else s.end)  # fmt: skip
        return s.start, s.end
    if p.kind == "cell":
        sheet, cell = p.number.split("!", 1)
        m = re.search(rf"{re.escape(sheet)}!{re.escape(cell)}:", text, re.I)
        if not m:
            return None
        a = text.rfind("\n", 0, m.start()) + 1
        b = text.find("\n", m.end())
        return a, b if b >= 0 else len(text)
    if p.kind == "time":
        want = _ts_seconds(p.number)
        best = None
        for m in _TIMESTAMP.finditer(text):
            sec = _ts_seconds(m.group(1))
            if sec <= want and (best is None or sec >= best[0]):
                best = (sec, m.start())
        if best is None:
            return None
        a = text.rfind("\n", 0, best[1]) + 1
        return a, min(len(text), a + 1500)
    return None


def cross_refs(st: Structure, a: int, b: int) -> list[Section]:
    """Clauses the text st.text[a:b] refers to ("subject to clause 9.1")."""
    out = []
    for m in _XREF.finditer(st.text, a, b):
        s = st.find("clause", m.group("num"))
        if s is not None and not (s.start <= m.start() < s.end) and s not in out:
            out.append(s)
    return out


_CAP_TERM = re.compile(r"\b[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){0,3}\b")


def terms_used(st: Structure, text: str) -> list[str]:
    """Defined terms of the source that `text` uses (capitalised as defined)."""
    return [t for t in st.definitions if re.search(rf"\b{re.escape(t)}\b", text)]


def evidence_ranges(st: Structure, statement: str, notes: str = "",
                    limit_chars: int = 12000) -> list[tuple[int, int, str]]:  # fmt: skip
    """(start, end, why) ranges of the source for a statement: its pinpoints, the definitions
    the statement and those ranges use, and the clauses the ranges cross-refer to."""
    out: list[tuple[int, int, str]] = []
    used = 0
    for p in pinpoints(f"{statement} {notes}"):
        r = locate(st, p)
        if r is None:
            continue
        a, b = r
        b = min(b, a + 6000)
        out.append((a, b, f"{p.kind} {p.number}"))
        used += b - a
    for a, b, _why in list(out):
        for s in cross_refs(st, a, b)[:4]:
            if used > limit_chars:
                break
            e = min(s.end, s.start + 2500)
            out.append((s.start, e, f"cross-reference {s.number}"))
            used += e - s.start
    scope = statement + " " + " ".join(st.text[a:b] for a, b, _ in out)
    for t in terms_used(st, scope)[:8]:
        a, b = st.definitions[t]
        out.append((a, b, f"definition of {t}"))
    return out
