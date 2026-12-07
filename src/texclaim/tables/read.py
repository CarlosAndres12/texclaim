"""Readers: CSV/TSV, XLSX and ODS (standard library zip XML), PC-Axis `.px`, and LaTeX tabulars
(the manuscript's tables: Markdown and Word tables arrive as pandoc longtables)."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from xml.etree import ElementTree as ET

from texclaim.tables.table import Table

TABLE_EXT = {".csv", ".tsv", ".xlsx", ".ods", ".px"}
MAX_CELLS = 400_000  # larger sheets are kept as rows of text only
MAX_COLS = 400


class TableError(Exception):
    """The file cannot be read as a table; the message says why."""


def decode(data: bytes, codepage: str | None = None) -> str:
    for enc in ([codepage] if codepage else []) + ["utf-8-sig", "cp1252", "latin-1"]:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def read_tables(data: bytes, name: str, ext: str | None = None) -> list[Table]:
    """Every table of one file (one per sheet). Raises TableError."""
    ext = (ext or ("." + name.rsplit(".", 1)[-1] if "." in name else "")).lower()
    stem = name.rsplit("/", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    if ext in (".csv", ".tsv"):
        text = decode(data)
        delim = "\t" if ext == ".tsv" else None
        grid = csv_rows(text, delim)
        sep = delim or _sniff(text)
        t = Table(name, stem, grid, ext.lstrip("."))
        if sep == ";":  # INE and most Spanish exports: a decimal comma
            t.decimal = "," if t._dec() in (None, ",") else "."
        return [t] if grid else []
    if ext == ".xlsx":
        return xlsx_tables(data, name)
    if ext == ".ods":
        return ods_tables(data, name)
    if ext == ".px":
        return [px_table(data, name, stem)]
    raise TableError(f"{name}: not a table file")


# ---- CSV -------------------------------------------------------------------------------------
def _sniff(text: str) -> str:
    """The delimiter that splits the most lines into the same number of cells (title and note
    lines above and below the table, and decimal commas, do not fool it)."""
    from collections import Counter

    lines = [x for x in text[:20000].splitlines() if x.strip()][:200]
    best, best_score = ",", (0.0, 0)
    for d in (";", "\t", ",", "|"):
        counts = [len(next(csv.reader([x], delimiter=d))) - 1 for x in lines]
        common = Counter(c for c in counts if c > 0).most_common(1)
        if not common:
            continue
        n, k = common[0]
        score = (k / len(lines), n)
        if score > best_score:
            best, best_score = d, score
    return best


def csv_rows(text: str, delimiter: str | None = None) -> list[list[str]]:
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter or _sniff(text))]


# ---- XLSX ------------------------------------------------------------------------------------
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_M = "{" + _NS["m"] + "}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _num_text(v: float) -> str:
    s = f"{v:.10g}"
    return s if "e" not in s else f"{v:f}".rstrip("0").rstrip(".")


def xlsx_tables(data: bytes, name: str) -> list[Table]:
    """Cell values of every sheet: shared and inline strings, numbers as stored (a cell with a
    percent format shown as `11.2%`)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise TableError("not a valid .xlsx file") from e
    out: list[Table] = []
    with z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{_M}t")))
        percent_styles: set[int] = set()
        if "xl/styles.xml" in names:
            st = ET.fromstring(z.read("xl/styles.xml"))
            custom = {int(f.attrib.get("numFmtId", "0")): f.attrib.get("formatCode", "")
                      for f in st.iter(f"{_M}numFmt")}  # fmt: skip
            xfs = st.find("m:cellXfs", _NS)
            for i, xf in enumerate(xfs.findall("m:xf", _NS) if xfs is not None else []):
                fid = int(xf.attrib.get("numFmtId", "0"))
                if fid in (9, 10) or "%" in custom.get(fid, ""):
                    percent_styles.add(i)
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        targets = {r.attrib["Id"]: r.attrib["Target"] for r in rels}
        for sh in wb.findall("m:sheets/m:sheet", _NS):
            target = targets.get(sh.attrib.get(_REL, ""), "").lstrip("/")
            target = target if target.startswith("xl/") else f"xl/{target}"
            if target not in names:
                continue
            root = ET.fromstring(z.read(target))
            cells: dict[tuple[int, int], str] = {}
            machine: list[list[int]] = []
            for c in root.iter(f"{_M}c"):
                m = re.match(r"([A-Z]+)(\d+)", c.attrib.get("r", ""))
                if not m:
                    continue
                col = 0
                for ch in m.group(1):
                    col = col * 26 + ord(ch) - 64
                r, col = int(m.group(2)) - 1, col - 1
                if col >= MAX_COLS:
                    continue
                v = c.find("m:v", _NS)
                t = c.attrib.get("t")
                if t == "s" and v is not None and v.text is not None:
                    val = shared[int(v.text)] if int(v.text) < len(shared) else ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{_M}t"))
                elif t in ("str", "e", "b"):
                    val = v.text if v is not None and v.text is not None else ""
                else:
                    val = v.text if v is not None and v.text is not None else ""
                    if val:
                        try:
                            f = float(val)
                        except ValueError:
                            f = None
                        if f is not None:
                            if int(c.attrib.get("s", "-1")) in percent_styles:
                                val = _num_text(round(f * 100, 10)) + "%"
                            else:
                                val = _num_text(f)
                            machine.append([r, col])
                if val != "":
                    cells[(r, col)] = val
                if len(cells) > MAX_CELLS:
                    raise TableError(f"{name}: a sheet larger than {MAX_CELLS:,} cells")
            by_row: dict[int, dict[int, str]] = {}
            for (r, c), v in cells.items():
                by_row.setdefault(r, {})[c] = v
            grid = []
            for r in range(max(by_row, default=-1) + 1):
                row = by_row.get(r, {})
                grid.append([row.get(c, "") for c in range(max(row, default=-1) + 1)])
            sheet = sh.attrib.get("name", f"Sheet{len(out) + 1}")
            out.append(Table(name, sheet, grid, "xlsx", machine=machine))
    return out


# ---- ODS -------------------------------------------------------------------------------------
_O = {
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
}
_T = "{" + _O["table"] + "}"
_OF = "{" + _O["office"] + "}"
_TX = "{" + _O["text"] + "}"


def _ods_text(cell) -> str:
    paras = []
    for p in cell.iter(f"{_TX}p"):
        paras.append("".join(p.itertext()))
    return " ".join(x.strip() for x in paras if x.strip())


def ods_tables(data: bytes, name: str) -> list[Table]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        with z:
            root = ET.fromstring(z.read("content.xml"))
    except (zipfile.BadZipFile, KeyError) as e:
        raise TableError("not a valid .ods file") from e
    out: list[Table] = []
    for tab in root.iter(f"{_T}table"):
        grid: list[list[str]] = []
        machine: list[list[int]] = []
        for row in tab.iter(f"{_T}table-row"):
            rep = min(int(row.attrib.get(f"{_T}number-rows-repeated", "1")), 1000)
            cells: list[str] = []
            nums: list[int] = []
            for cell in row:
                if cell.tag not in (f"{_T}table-cell", f"{_T}covered-table-cell"):
                    continue
                n = int(cell.attrib.get(f"{_T}number-columns-repeated", "1"))
                vt = cell.attrib.get(f"{_OF}value-type", "")
                val = cell.attrib.get(f"{_OF}value")
                if vt in ("float", "currency") and val is not None:
                    text, num = _num_text(float(val)), True
                elif vt == "percentage" and val is not None:
                    text, num = _num_text(round(float(val) * 100, 10)) + "%", True
                else:
                    text, num = _ods_text(cell), False
                if not text:
                    n = min(n, MAX_COLS)
                for _ in range(min(n, MAX_COLS - len(cells))):
                    if num:
                        nums.append(len(cells))
                    cells.append(text)
            while cells and not cells[-1]:
                cells.pop()
            for _ in range(rep if cells else 1):
                r = len(grid)
                machine += [[r, c] for c in nums if c < len(cells)]
                grid.append(list(cells))
        while grid and not any(grid[-1]):
            grid.pop()
        if grid:
            sheet = tab.attrib.get(f"{_T}name", f"Sheet{len(out) + 1}")
            out.append(Table(name, sheet, grid, "ods", machine=machine))
    return out


# ---- PC-Axis ---------------------------------------------------------------------------------
_PX_KEY = re.compile(r'\s*([A-Z][A-Z0-9-]*)(\[[^\]]*\])?(?:\(("(?:[^"]*)")\))?\s*=', re.S)


def _px_entries(text: str) -> list[tuple[str, str | None, str | None, str]]:
    """(keyword, language, sub-key, raw value) in file order."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        m = _PX_KEY.match(text, i)
        if not m:
            j = text.find(";", i)
            if j < 0:
                break
            i = j + 1
            continue
        key, lang, sub = m.group(1), m.group(2), m.group(3)
        j = m.end()
        buf = []
        in_q = False
        while j < n:
            ch = text[j]
            if ch == '"':
                in_q = not in_q
            elif ch == ";" and not in_q:
                break
            buf.append(ch)
            j += 1
        out.append((key, lang, sub.strip('"') if sub else None, "".join(buf)))
        i = j + 1
    return out


def _px_list(raw: str) -> list[str]:
    return [x.replace('""', '"') for x in re.findall(r'"((?:[^"]|"")*)"', raw)]


def _px_str(raw: str) -> str:
    return " ".join(_px_list(raw)) if '"' in raw else raw.strip()


def px_table(data: bytes, name: str, stem: str) -> Table:
    """A PC-Axis file as the grid its viewers show: one header row per HEADING variable, then
    one row per combination of the STUB variables (the last one varying fastest), the DATA
    values in order. Cells are named as in that grid (`paro!C5`)."""
    head = data[:4000].decode("latin-1")
    m = re.search(r'CODEPAGE\s*=\s*"([^"]+)"', head)
    text = decode(data, m.group(1) if m else None)
    fields: dict[str, str] = {}
    values: dict[str, list[str]] = {}
    for key, lang, sub, raw in _px_entries(text):
        if lang:  # other languages of a multilingual file
            continue
        if key == "VALUES" and sub is not None:
            values[sub] = _px_list(raw)
        elif key not in fields:
            fields[key] = raw
    stub = _px_list(fields.get("STUB", ""))
    heading = _px_list(fields.get("HEADING", ""))
    if not (stub or heading) or "DATA" not in fields:
        raise TableError(f"{name}: not a PC-Axis table (no STUB/HEADING or DATA)")
    for v in stub + heading:
        if v not in values:
            raise TableError(f"{name}: no VALUES for {v}")
    raw_data = re.findall(r'"[^"]*"|[^\s,]+', fields["DATA"])
    cells = [x.strip('"') for x in raw_data]

    def combos(vars_: list[str]) -> list[list[str]]:
        out: list[list[str]] = [[]]
        for v in vars_:
            out = [c + [x] for c in out for x in values[v]]
        return out

    rows, cols = combos(stub), combos(heading)
    if len(cells) < len(rows) * len(cols):
        raise TableError(f"{name}: DATA has {len(cells)} values, {len(rows) * len(cols)} expected")
    if len(rows) * len(cols) > MAX_CELLS:
        raise TableError(f"{name}: larger than {MAX_CELLS:,} cells")
    k = len(stub)
    grid: list[list[str]] = []
    for h in range(len(heading)):
        lead = [""] * k if h < len(heading) - 1 else list(stub)
        grid.append(lead + [c[h] for c in cols])
    if not heading:
        grid.append(list(stub) + ["Valor"])
    machine: list[list[int]] = []
    for i, rc in enumerate(rows):
        r = len(grid)
        vals = cells[i * len(cols) : (i + 1) * len(cols)]
        grid.append(list(rc) + vals)
        machine += [[r, k + j] for j in range(len(vals))]
    notes = " · ".join(
        x for x in (_px_str(fields.get(f, "")) for f in ("CONTENTS", "UNITS", "SOURCE", "NOTE"))
        if x
    )  # fmt: skip
    units = _px_str(fields.get("UNITS", ""))
    if units:
        notes = f"Unidades: {units} · {notes}" if notes else f"Unidades: {units}"
    return Table(name, stem, grid, "px", _px_str(fields.get("TITLE", "")), notes, ".", machine)


# ---- LaTeX tabulars (the manuscript's tables) --------------------------------------------------
_RULES = re.compile(
    r"\\(?:hline|toprule|midrule|bottomrule|endhead|endfirsthead|endfoot|endlastfoot|"
    r"noalign\{[^}]*\}|cline\{[^}]*\}|cmidrule(?:\([^)]*\))?\{[^}]*\}|addlinespace(?:\[[^\]]*\])?)"
)
_MULTI = re.compile(r"\\multicolumn\{(\d+)\}\{[^}]*\}\{((?:[^{}]|\{[^{}]*\})*)\}")


def latex_grid(body: str) -> list[list[str]]:
    """The rows of a tabular/longtable body (between the column spec and \\end)."""
    from texclaim.parser.text import collapse, latex_to_text

    if "\\endfirsthead" in body:  # pandoc longtable: header, \endfirsthead, repeated header...
        head, _, rest = body.partition("\\endfirsthead")
        tail = rest.rsplit("\\endlastfoot", 1)[-1] if "\\endlastfoot" in rest else (
            rest.rsplit("\\endhead", 1)[-1])  # fmt: skip
        body = head + "\\\\" + tail
    body = re.sub(r"\\caption\*?\{(?:[^{}]|\{[^{}]*\})*\}\s*(\\tabularnewline|\\\\)?", "", body)
    body = re.sub(r"(?<!\\)%[^\n]*", "", body)
    body = _RULES.sub(" ", body)
    grid: list[list[str]] = []
    for raw in re.split(r"\\\\(?:\[[^\]]*\])?|\\tabularnewline", body):
        if not raw.strip():
            continue
        cells: list[str] = []
        for cell in re.split(r"(?<!\\)&", raw):
            span = 1
            mm = _MULTI.search(cell)
            if mm:
                span, cell = int(mm.group(1)), mm.group(2)
            t = collapse(latex_to_text(cell)).strip()
            cells += [t] + [""] * (span - 1)
        if any(cells):
            grid.append(cells)
    return grid
