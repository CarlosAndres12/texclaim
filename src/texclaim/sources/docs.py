"""The non-PDF source route (PLAN_V4 §6.5): any readable document as an `ExtractedDoc`.

Linked files, intranet documents, fetched web pages and the reference document of
`check --against` are read here into pages of text. The text is stored by its `text_sha256` like
a cited PDF's, but without the PDF blob, the PDF identity check (title and first author on the
first pages) or the 10 KB minimum: such a source is identified by its path, its address or the
page title. PDFs still go through the PDF extractor (and its global text cache).

Readers: PDF; Word, OpenDocument, RTF, EPUB (pandoc); HTML (the article cleaner); Markdown and
plain text; CSV/TSV and XLSX (rows as text, one page per sheet, each cell named `Sheet!B12`);
WebVTT/SRT transcripts (timestamps kept). Pages are the PDF's pages or the document's top-level
sections, so evidence and quotes keep a location.
"""

from __future__ import annotations

import csv
import io
import re
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from texclaim.sources.extractor import ExtractedDoc, Page

READABLE = {".pdf", ".docx", ".odt", ".rtf", ".epub", ".html", ".htm", ".xhtml", ".md",
            ".markdown", ".txt", ".csv", ".tsv", ".xlsx", ".json", ".yaml", ".yml", ".toml",
            ".vtt", ".srt"}  # fmt: skip
PANDOC = {".docx": "docx", ".odt": "odt", ".rtf": "rtf", ".epub": "epub"}
MAX_BYTES = 50 * 1024 * 1024


class DocumentError(Exception):
    """The document cannot be read; the message says why."""


def read_document(
    path: Path, cache=None, extractor=None, *, data: bytes | None = None, kind: str | None = None
) -> ExtractedDoc:
    """Pages of text of a local file (or of `data` with the extension `kind`)."""
    ext = (kind or path.suffix).lower()
    if not ext.startswith("."):
        ext = "." + ext
    if ext not in READABLE:
        raise DocumentError(f"{path.name}: this kind of file cannot be read ({ext or 'none'})")
    if data is None:
        try:
            if path.stat().st_size > MAX_BYTES:
                raise DocumentError(f"{path.name} is larger than 50 MB")
            data = path.read_bytes()
        except OSError as e:
            raise DocumentError(f"{path.name}: {e.strerror or e}") from e
    meta = {"file": path.name, "format": ext.lstrip(".")}
    if ext == ".pdf":
        return _pdf(data, cache, extractor, meta)
    if ext in PANDOC:
        md = _pandoc(data, PANDOC[ext], ext)
        return _sections(md, meta)
    text = _decode(data)
    if ext in (".html", ".htm", ".xhtml"):
        from texclaim.formats.html import html_to_markdown

        conv = html_to_markdown(text)
        meta["title"] = conv.meta.get("title") or ""
        md = re.sub(r"\A---\n.*?\n---\n", "", conv.markdown, flags=re.S)
        lead = "\n\n".join(x for x in conv.units[:2] if x) if conv.meta.get("title") else ""
        return _sections((lead + "\n\n" + md) if lead else md, meta, plain=True)
    if ext in (".csv", ".tsv"):
        return _table_doc({path.stem: _csv_rows(text, "\t" if ext == ".tsv" else None)}, meta)
    if ext == ".xlsx":
        return _table_doc(_xlsx_rows(data), meta)
    if ext in (".md", ".markdown"):
        return _sections(text, meta)
    return _sections(text, meta, plain=True)


def _pdf(data: bytes, cache, extractor, meta: dict) -> ExtractedDoc:
    from texclaim.sources.extractor import PypdfExtractor, extract_cached

    if data[:5] != b"%PDF-":
        raise DocumentError(f"{meta['file']} is not a PDF")
    try:
        if cache is not None:
            _sha, doc = extract_cached(data, cache, extractor)
        else:
            doc = (extractor or PypdfExtractor()).extract(data)
    except Exception as e:  # noqa: BLE001 - damaged or encrypted
        raise DocumentError(f"{meta['file']} could not be read ({type(e).__name__})") from e
    if doc.scanned:
        raise DocumentError(f"{meta['file']} has no text layer (a scan); OCR is not supported")
    return ExtractedDoc(doc.pages, {**doc.meta, **meta})


def _pandoc(data: bytes, reader: str, ext: str) -> str:
    import tempfile

    from texclaim.formats import pandoc_bin

    try:
        exe = pandoc_bin()
    except Exception as e:  # noqa: BLE001
        raise DocumentError(str(e)) from e
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"doc{ext}"
        src.write_bytes(data)
        try:
            r = subprocess.run(
                [exe, str(src), "-f", reader, "-t", "markdown-raw_html-native_divs-native_spans"
                 "-bracketed_spans-fenced_divs-link_attributes-header_attributes",
                 "--wrap=none", "--track-changes=accept"],
                capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired as e:
            raise DocumentError("pandoc timed out") from e
    if r.returncode != 0:
        raise DocumentError(f"pandoc could not read the file: {r.stderr.strip()[:200]}")
    return _unmark(r.stdout)


def _unmark(md: str) -> str:
    """Markdown as plain reading text: emphasis, escapes and link targets dropped."""
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", md)
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    md = re.sub(r"(\*\*|__|\*|_)(?=\S)(.+?)(?<=\S)\1", r"\2", md)
    md = re.sub(r"\\([\\`*_{}\[\]()#+\-.!$@<>|\"'])", r"\1", md)
    return md


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


_MD_HEADING = re.compile(r"^(#{1,2})\s+(.+?)\s*#*\s*$")


def _sections(text: str, meta: dict, plain: bool = False) -> ExtractedDoc:
    """One page per top-level section (Markdown `#`/`##` headings); a document without headings
    is cut into pages of about 6,000 characters at paragraph boundaries."""
    text = text.strip("\n")
    if not text.strip():
        raise DocumentError(f"{meta['file']} has no text")
    lines = text.split("\n")
    cuts = [0]
    for i, ln in enumerate(lines):
        if i and _MD_HEADING.match(ln):
            cuts.append(i)
    pages: list[Page] = []
    if len(cuts) > 1:
        for a, b in zip(cuts, [*cuts[1:], len(lines)], strict=True):
            body = "\n".join(lines[a:b]).strip()
            if not body:
                continue
            m = _MD_HEADING.match(lines[a])
            label = re.sub(r"[*_`]", "", m.group(2))[:40] if m else None
            pages.append(Page(len(pages) + 1, label, _clean(body, plain)))
    else:
        cur: list[str] = []
        size = 0
        for para in re.split(r"\n\s*\n", text):
            if size + len(para) > 6000 and cur:
                pages.append(Page(len(pages) + 1, None, _clean("\n\n".join(cur), plain)))
                cur, size = [], 0
            cur.append(para)
            size += len(para) + 2
        if cur:
            pages.append(Page(len(pages) + 1, None, _clean("\n\n".join(cur), plain)))
    return ExtractedDoc(pages, {**meta, "n_pages": len(pages)})


def _clean(text: str, plain: bool) -> str:
    if not plain:
        text = _unmark(text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ---- tables (rows as text; structured lookups are phase 27b) ---------------------------------
def _col(n: int) -> str:
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _csv_rows(text: str, delimiter: str | None) -> list[list[str]]:
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _table_doc(sheets: dict[str, list[list[str]]], meta: dict) -> ExtractedDoc:
    pages = []
    for name, rows in sheets.items():
        out = [f"Sheet {name}"]
        for i, row in enumerate(rows, start=1):
            cells = [f"{name}!{_col(j)}{i}: {v.strip()}" for j, v in enumerate(row) if v.strip()]
            if cells:
                out.append(" | ".join(cells))
        pages.append(Page(len(pages) + 1, name[:40], "\n".join(out)))
    if not pages:
        raise DocumentError(f"{meta['file']} has no rows")
    return ExtractedDoc(pages, {**meta, "n_pages": len(pages), "table": True})


_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _xlsx_rows(data: bytes) -> dict[str, list[list[str]]]:
    """Cell values of every sheet (shared and inline strings, numbers as written)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise DocumentError("not a valid .xlsx file") from e
    with z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        targets = {r.attrib["Id"]: r.attrib["Target"] for r in rels}
        out: dict[str, list[list[str]]] = {}
        for sh in wb.findall("m:sheets/m:sheet", _NS):
            target = targets.get(sh.attrib.get(_REL, ""), "")
            target = target.lstrip("/")
            target = target if target.startswith("xl/") else f"xl/{target}"
            if target not in z.namelist():
                continue
            root = ET.fromstring(z.read(target))
            rows: dict[int, dict[int, str]] = {}
            for c in root.iter(f"{{{_NS['m']}}}c"):
                ref = c.attrib.get("r", "")
                m = re.match(r"([A-Z]+)(\d+)", ref)
                if not m:
                    continue
                col = 0
                for ch in m.group(1):
                    col = col * 26 + ord(ch) - 64
                v = c.find("m:v", _NS)
                t = c.attrib.get("t")
                if t == "s" and v is not None and v.text is not None:
                    val = shared[int(v.text)] if int(v.text) < len(shared) else ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{{{_NS['m']}}}t"))
                else:
                    val = v.text if v is not None and v.text is not None else ""
                rows.setdefault(int(m.group(2)), {})[col - 1] = val
            grid = []
            for r in range(1, max(rows, default=0) + 1):
                cells = rows.get(r, {})
                grid.append([cells.get(j, "") for j in range(max(cells, default=-1) + 1)])
            out[sh.attrib.get("name", f"Sheet{len(out) + 1}")] = grid
        return out
