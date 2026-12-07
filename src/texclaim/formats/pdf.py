"""A PDF with a text layer as the manuscript (PLAN_V4 §6.3; `--main report.pdf`).

pypdf gives one line per printed line. Paragraphs, headings and numbered clauses are inferred
from line lengths and punctuation; running headers, footers and page numbers are dropped with
the same rules as for cited PDFs. Locations are pages. Pages laid out in two columns are
flagged: their reading order is best effort.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.config import ConfigError
from texclaim.formats.text import md_escape, md_lead

# fewer characters than this per page on average: no text layer (a scan). Lower than the cited
# works' threshold: a short memo page is still a manuscript.
MIN_CHARS_PER_PAGE = 20
_CLAUSE = re.compile(r"^\s*(?:(?:\d+\.)+\d*|\d+[.)]|\([a-z0-9]+\)|[a-z][.)]|[IVX]+\.)\s+\S")
_NUMBERED_HEADING = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?|[IVX]+\.|[A-Z]\.)\s+[A-ZÁÉÍÓÚÑ]")
_BULLET = re.compile(r"^\s*[•▪●–—*-]\s+")
_END = re.compile(r"[.:;!?\"”)\]]\s*$")
_SMALL = {"of", "and", "the", "for", "to", "in", "on", "a", "an", "de", "del", "la", "y",
          "el", "los", "las", "en", "por", "para", "con", "or", "o"}  # fmt: skip


@dataclass
class PdfMarkdown:
    markdown: str
    pages: list[str]  # the text of each page (locations are page numbers)
    two_column: list[int] = field(default_factory=list)  # 1-based pages flagged
    n_pages: int = 0


def _is_heading(line: str, width: float) -> int:
    s = line.strip()
    if not s or len(s) > max(20.0, 0.75 * width) or len(s) > 90 or _END.search(s):
        return 0
    words = s.split()
    if len(words) > 12 or s.endswith(","):
        return 0
    if _NUMBERED_HEADING.match(s):
        num = s.split()[0].rstrip(".")
        return min(3, num.count(".") + 1)
    letters = [c for c in s if c.isalpha()]
    if len(letters) >= 3 and all(c.isupper() for c in letters):
        return 1
    if len(words) <= 8 and all(
        w[0].isupper() or w.lower() in _SMALL for w in words if w[0].isalpha()
    ):
        return 1 if words[0][0].isupper() else 0
    return 0


def _two_column(layout: str) -> bool:
    """Most text lines have a wide gap of spaces in the middle third."""
    lines = [ln.rstrip() for ln in layout.splitlines() if ln.strip()]
    if len(lines) < 10:
        return False
    width = max(len(ln) for ln in lines)
    lo, hi = int(width * 0.3), int(width * 0.7)
    split = 0
    for ln in lines:
        for m in re.finditer(r"\S( {4,})\S", ln):
            if lo <= m.start(1) <= hi:
                split += 1
                break
    return split >= 0.4 * len(lines)


def pdf_to_markdown(path: Path) -> PdfMarkdown:
    from pypdf import PdfReader

    from texclaim.sources.extractor import (
        _clean_chars,
        _infer_labels,
        _join_line_end_hyphen,
        hyphen_vocabulary,
        strip_page_furniture,
    )

    try:
        reader = PdfReader(io.BytesIO(path.read_bytes()))
        raw: list[str] = []
        two: list[int] = []
        for i, page in enumerate(reader.pages, start=1):
            try:
                raw.append(page.extract_text() or "")
            except Exception:  # noqa: BLE001 - one bad page must not lose the document
                raw.append("")
            try:
                if _two_column(page.extract_text(extraction_mode="layout") or ""):
                    two.append(i)
            except Exception:  # noqa: BLE001 - the flag is best effort
                pass
        try:
            labels = _infer_labels(raw, list(reader.page_labels))
        except Exception:  # noqa: BLE001
            labels = [str(i + 1) for i in range(len(raw))]
    except Exception as e:  # noqa: BLE001 - damaged or encrypted
        raise ConfigError(f"the PDF could not be read: {type(e).__name__}") from e
    if not raw or sum(len(r.strip()) for r in raw) / max(1, len(raw)) < MIN_CHARS_PER_PAGE:
        raise ConfigError(
            "the PDF has no text layer (a scan); texclaim does not read scanned manuscripts yet"
        )
    texts = strip_page_furniture(raw, labels)
    vocab = hyphen_vocabulary(texts)
    page_lines = [
        [ln.rstrip() for ln in _join_line_end_hyphen(_clean_chars(t), vocab).split("\n")]
        for t in texts
    ]
    lengths = sorted(len(ln.strip()) for lines in page_lines for ln in lines if ln.strip())
    width = float(lengths[int(len(lengths) * 0.9)]) if lengths else 80.0

    blocks: list[tuple[str, str]] = []  # (kind, text) kind: h1-h3 | p | li
    para: list[str] = []
    kind = "p"

    def flush() -> None:
        nonlocal para, kind
        if para:
            blocks.append((kind, " ".join(" ".join(para).split())))
        para, kind = [], "p"

    pages: list[str] = []
    for lines in page_lines:
        pages.append(" ".join(" ".join(lines).split()))
        for j, line in enumerate(lines):
            s = line.strip()
            if not s:
                flush()
                continue
            level = _is_heading(s, width) if not para or _END.search(para[-1]) else 0
            nxt = next((x.strip() for x in lines[j + 1 :] if x.strip()), "")
            if level and not (nxt and nxt[0].islower()):
                flush()
                blocks.append((f"h{level}", s))
                continue
            if _BULLET.match(s) or (_CLAUSE.match(s) and (not para or _END.search(para[-1]))):
                flush()
                kind = "li" if _BULLET.match(s) else "p"
                para.append(_BULLET.sub("", s))
                continue
            para.append(s)
            if _END.search(s) and len(s) < 0.8 * width:
                flush()  # a short line that ends a sentence ends its paragraph
        # a paragraph that does not end with punctuation continues on the next page
        if para and _END.search(para[-1]):
            flush()
    flush()
    md: list[str] = []
    for k, text in blocks:
        if k.startswith("h"):
            md.append("#" * int(k[1]) + " " + md_escape(text))
        elif k == "li":
            md.append("- " + md_escape(text))
        else:
            md.append(md_lead(md_escape(text)))
        md.append("")
    return PdfMarkdown("\n".join(md).strip() + "\n", pages, two, len(raw))
