"""The manuscript's own tables (non-academic profiles): a statement that refers to one ("como
muestra la Tabla 2", "Table 1", `\\ref{tab:paro}`) is also checked against that table, with its
figures looked up in code.

Tables come from the LaTeX the parser reads: `tabular`-like environments of LaTeX manuscripts,
and pandoc longtables for Markdown pipe tables and Word tables. A table's number is the one its
caption or the line just above it gives ("Tabla 2. Tasa de paro…"), else its position (counting
captioned tables in LaTeX, every table otherwise). Each referenced table becomes a pseudo-source
`@tab:<n>` whose text is the table's rows as text, so its unit key changes with any cell.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from texclaim.models import CitationRec, ClaimRec
from texclaim.tables import TAB_PREFIX
from texclaim.tables.read import latex_grid
from texclaim.tables.table import Table

_ENV = re.compile(r"\\begin\{(tabular\*?|tabularx|tabulary|longtable|supertabular)\}")
_FLOAT = re.compile(r"\\begin\{(table\*?)\}")
_CAPTION = re.compile(r"\\caption\*?(?:\[[^\]]*\])?\{((?:[^{}]|\{[^{}]*\})*)\}")
_LABEL = re.compile(r"\\label\{([^}]*)\}")
_NAMED = re.compile(r"^\s*(?:Tabla|Table|Tab\.|Cuadro)\s*(\d+)\b[.:]?\s*(.*)$", re.I | re.S)
_REF = re.compile(r"\\(?:[cC]ref|autoref|ref)\*?\s*\{([^}]*)\}")
_NUM = re.compile(r"\b(?:tablas?|tables?|tabs?\.|cuadros?)\s*~?\s*(\d+)"
                  r"((?:\s*(?:,|and|y|&|or|o)\s*\d+)*)", re.I)  # fmt: skip
_OF_CITED = re.compile(r"^\s*(?:of|in|from|de|en|del)\s+(?:\[@|\\\w*cite|[A-Z]\w+ et al)")


@dataclass
class ManuscriptTable:
    tid: str  # "1", "2", or "u3" for an unnumbered table
    number: str
    caption: str
    label: str | None
    file_path: str
    line: int
    grid: list[list[str]] = field(default_factory=list)
    word: str = "Table"  # how the caption names it (Tabla / Table / Cuadro)

    @property
    def key(self) -> str:
        return f"{TAB_PREFIX}{self.tid}"

    @property
    def name(self) -> str:
        return f"{self.word} {self.number}" if self.number else f"{self.word} ({self.tid})"

    def table(self) -> Table:
        sheet = self.name.replace(" ", "")
        return Table(self.name, sheet, self.grid, "latex", self.caption)


def _arg_end(text: str, i: int) -> int:
    """Skip `[..]` and `{..}` arguments right after position i (column specs)."""
    n = 0
    while i < len(text) and n < 3:
        j = i
        while j < len(text) and text[j] in " \t\n":
            j += 1
        if j < len(text) and text[j] in "[{":
            close = "]" if text[j] == "[" else "}"
            depth = 0
            k = j
            while k < len(text):
                if text[k] in "[{":
                    depth += 1 if text[k] == text[j] else 0
                elif text[k] == close:
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            i = k + 1
            n += 1
            if text[j] == "{":
                break  # the column spec ends the arguments (tabularx: width first, then spec)
        else:
            break
    return i


def inventory(parsed, latex: bool) -> list[ManuscriptTable]:
    """Every table of the manuscript's LaTeX (the shadow LaTeX for other formats), in order."""
    from texclaim.parser.text import collapse, latex_to_text

    out: list[ManuscriptTable] = []
    pos_count = 0
    for sf in parsed.files:
        if sf.kind != "tex" or not sf.text:
            continue
        text = sf.text
        for m in _ENV.finditer(text):
            env = m.group(1)
            end = text.find(f"\\end{{{env}}}", m.end())
            if end < 0:
                continue
            start = _arg_end(text, m.end())
            if env == "tabularx":
                start = _arg_end(text, start)
            body = text[start:end]
            grid = latex_grid(body)
            if len(grid) < 2:
                continue
            caption, label = "", None
            fl = None
            for f in _FLOAT.finditer(text, 0, m.start()):
                close = text.find(f"\\end{{{f.group(1)}}}", f.end())
                if close > m.start():
                    fl = (f.end(), close)
            region = text[fl[0] : fl[1]] if fl else body
            c = _CAPTION.search(region)
            if c:
                caption = collapse(latex_to_text(c.group(1)))
            lb = _LABEL.search(region)
            label = lb.group(1) if lb else None
            if not caption:  # "Tabla 1. Tasa de paro…" on the line just above (Markdown, Word)
                before = text[max(0, m.start() - 600) : m.start()]
                before = re.sub(r"\{\\def\\LTcaptype\{none\}[^\n]*$", "", before.rstrip())
                paras = [p.strip() for p in re.split(r"\n\s*\n", before) if p.strip()]
                if paras and _NAMED.match(collapse(latex_to_text(paras[-1]))):
                    caption = collapse(latex_to_text(paras[-1]))
            named = _NAMED.match(caption) if caption else None
            pos_count += 1 if (caption or not latex) else 0
            if named:
                number = named.group(1)
                word = caption.split()[0].rstrip(".").title() if caption else "Table"
            elif caption or not latex:
                number, word = str(pos_count), "Table"
            else:
                number, word = "", "Table"
            tid = number or f"u{len(out) + 1}"
            if any(t.tid == tid for t in out):
                tid = f"{tid}-{len(out) + 1}"
            line = text.count("\n", 0, m.start()) + 1
            low = word.lower()
            word = "Tabla" if low.startswith("tabla") else "Cuadro" if low == "cuadro" else "Table"
            out.append(ManuscriptTable(tid, number, caption, label, sf.path, line, grid, word))
    return out


def referenced(claim: ClaimRec, tables: list[ManuscriptTable]) -> list[ManuscriptTable]:
    by_label = {t.label: t for t in tables if t.label}
    by_number = {t.number: t for t in tables if t.number}
    found: list[ManuscriptTable] = []
    for m in _REF.finditer(claim.raw_latex or ""):
        for lab in m.group(1).split(","):
            t = by_label.get(lab.strip())
            if t and t not in found:
                found.append(t)
    for cit in claim.citations:  # pandoc-crossref: [@tbl:x]
        t = by_label.get(cit.bib_key)
        if t and t not in found:
            found.append(t)
    text = claim.text_norm or ""
    for m in _NUM.finditer(text):
        if _OF_CITED.match(text[m.end() :]):
            continue
        for n in [m.group(1), *re.findall(r"\d+", m.group(2) or "")]:
            t = by_number.get(n)
            if t and t not in found:
                found.append(t)
    return found


def attach(claims: list[ClaimRec], tables: list[ManuscriptTable]) -> int:
    """A `@tab:<n>` citation on every statement that refers to a manuscript table (not the
    table's own rows or caption). Returns the number of pairs."""
    if not tables:
        return 0
    labels = {t.label for t in tables if t.label}
    pairs = 0
    for c in claims:
        if c.unit_kind in ("table_row", "caption"):
            continue
        if not re.search(r"\d", c.text_norm or ""):
            continue  # nothing to look up
        found = referenced(c, tables)
        if any(k.bib_key in labels for k in c.citations):
            c.citations = [k for k in c.citations if k.bib_key not in labels]
        caption_line = any((c.text_norm or "").strip() == t.caption.strip() for t in tables)
        if caption_line:
            continue
        for t in found:
            if any(k.bib_key == t.key for k in c.citations):
                continue
            c.citations.append(
                CitationRec(t.key, "", None, None, [t.key], c.text_norm, c.char_start, c.char_start)
            )
            pairs += 1
    return pairs


def used_keys(parsed) -> set[str]:
    return {k.bib_key for c in parsed.claims for k in c.citations
            if k.bib_key.startswith(TAB_PREFIX)}  # fmt: skip


def results(conn, tables: list[ManuscriptTable], used: set[str]) -> dict:
    """One pseudo-source per referenced table: its rows as text (stored with the table)."""
    from texclaim.db.source_store import store_doc
    from texclaim.sources.extractor import ExtractedDoc, Page
    from texclaim.sources.locator import SourceResult
    from texclaim.tables.table import rows_text

    out = {}
    for t in tables:
        if t.key not in used:
            continue
        tab = t.table()
        doc = ExtractedDoc([Page(1, tab.sheet, rows_text([tab]))],
                           {"table": True, "tables": [tab.to_json()]})  # fmt: skip
        sha = store_doc(conn, doc)
        out[t.key] = SourceResult(t.key, "FULL_TEXT", provider="table", version=t.name,
                                  text_sha256=sha)  # fmt: skip
    return out
