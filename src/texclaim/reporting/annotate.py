"""A copy of the compiled manuscript PDF with a margin note at each finding.

The claim is found on the page by its text (letters and digits only, so ligatures, line-break
hyphens and spacing do not matter), and a sticky note in the verdict's colour is placed in the
right margin at that height. Findings that cannot be placed are listed in one note on page 1.
The source PDF is only read; the result is a new file.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Text
from pypdf.generic import ArrayObject, FloatObject, NameObject, TextStringObject

from texclaim.reporting.markdown import LABELS

ANNOTATED_PDF = "texclaim_annotated.pdf"
ANCHOR = 32  # characters of normalised text that identify a claim on a page

COLOURS = {  # the verdict palette of the web app, as RGB fractions
    "CONTRADICTED": (0.70, 0.15, 0.12),
    "PARTIALLY_SUPPORTED": (0.64, 0.40, 0.06),
    "NOT_FOUND": (0.36, 0.31, 0.57),
    "UNCHECKABLE": (0.54, 0.51, 0.44),
    "SUPPORTED": (0.18, 0.42, 0.27),
}
TEXT = {
    "en": {"wrong": "What is wrong", "fix": "Suggested fix", "note": "Your note",
           "unplaced": "texclaim: findings not located in this PDF", "source": "Source",
           "figure": "Figure"},
    "es": {"wrong": "Qué está mal", "fix": "Corrección sugerida", "note": "Su nota",
           "unplaced": "texclaim: hallazgos no ubicados en este PDF", "source": "Fuente",
           "figure": "Figura"},
}  # fmt: skip


def _norm_char(c: str) -> str:
    return "".join(
        ch.lower() for ch in unicodedata.normalize("NFKD", c) if ch.isalnum() and ch.isascii()
    )


@dataclass
class _Page:
    text: str  # normalised text of the page
    ys: list[float]  # baseline height of each normalised character
    width: float
    height: float


def _read_page(page) -> _Page:
    chars: list[str] = []
    ys: list[float] = []

    def visit(text, cm, tm, _font, _size):
        if not text:
            return
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        for c in text:
            n = _norm_char(c)
            chars.append(n)
            ys.extend([y] * len(n))

    try:
        page.extract_text(visitor_text=visit)
    except Exception:  # a page pypdf cannot read gets no notes  # noqa: BLE001
        pass
    box = page.mediabox
    return _Page("".join(chars), ys, float(box.width), float(box.height))


def _anchors(claim: str) -> list[str]:
    """Windows of the claim's normalised text, starting at successive words: the first ones
    that survive the PDF (citation markers and maths may break others)."""
    words = [w for w in (_norm_char(x) for x in re.split(r"\s+", claim)) if w]
    out = []
    for i in range(0, max(1, len(words) - 3), 3):
        a = "".join(words[i:])[:ANCHOR]
        if len(a) >= 16 and a not in out:
            out.append(a)
    return out[:6]


def _locate(pages: list[_Page], claim: str, hint: int) -> tuple[int, float] | None:
    order = sorted(range(len(pages)), key=lambda i: abs(i - hint))
    for a in _anchors(claim):
        for i in order:
            k = pages[i].text.find(a)
            if k >= 0:
                return i, pages[i].ys[k]
    return None


def _body(u: dict, lang: str) -> str:
    T = TEXT[lang]
    shown = u.get("effective_verdict") or u["verdict"]
    verdict = LABELS[lang]["verdicts"].get(shown, shown)
    head = f"texclaim {u['id']} · {verdict}"
    if u.get("figure"):
        head += f" · {T['figure']} {u['figure'].get('number') or ''}".rstrip()
    elif u.get("bib_key") and u["bib_key"] != "@self":
        head += f" · {T['source']}: {u['bib_key']}"
    parts = [head]
    if u.get("what_is_wrong"):
        parts.append(f"{T['wrong']}: {u['what_is_wrong']}")
    elif u.get("analysis"):
        parts.append(u["analysis"])
    if u.get("suggested_fix"):
        parts.append(f"{T['fix']}: {u['suggested_fix']}")
    rv = u.get("review")
    if rv and rv.get("note"):
        parts.append(f"{T['note']} ({rv['status']}): {rv['note']}")
    return "\n\n".join(parts)


def _note(writer: PdfWriter, page_no: int, x: float, y: float, text: str, rgb, title: str):
    a = Text(rect=(x, y - 10, x + 18, y + 8), text=text, open=False)
    a[NameObject("/C")] = ArrayObject([FloatObject(c) for c in rgb])
    a[NameObject("/T")] = TextStringObject(title)
    a[NameObject("/Name")] = NameObject("/Comment")
    writer.add_annotation(page_number=page_no, annotation=a)


def annotate_pdf(pdf: Path, report: dict, out: Path, lang: str = "en") -> dict:
    """Write `out`: a copy of `pdf` with a note per flagged, not dismissed finding.
    Returns {"placed": n, "unplaced": [ids]}."""
    lang = lang if lang in TEXT else "en"
    reader = PdfReader(str(pdf))
    pages = [_read_page(p) for p in reader.pages]
    writer = PdfWriter(clone_from=reader)
    findings = [
        f for f in report.get("findings", [])
        if f.get("kind") == "unit" and not f.get("suppressed") and f.get("claim_text")
    ]  # fmt: skip
    placed, unplaced = 0, []
    hint = 0
    taken: dict[int, list[float]] = {}
    for f in sorted(findings, key=lambda f: (f.get("file", ""), f.get("line", 0))):
        hit = _locate(pages, f["claim_text"], hint)
        if hit is None:
            unplaced.append(f)
            continue
        i, y = hit
        hint = i
        # notes on the same line fan out downwards instead of covering each other
        while any(abs(y - t) < 16 for t in taken.get(i, [])):
            y -= 18
        taken.setdefault(i, []).append(y)
        x = pages[i].width - 28
        colour = COLOURS.get(f.get("effective_verdict") or f["verdict"], (0.5, 0.5, 0.5))
        _note(writer, i, x, y, _body(f, lang), colour, f"texclaim {f['id']}")
        placed += 1
    if unplaced and pages:
        text = (
            TEXT[lang]["unplaced"]
            + "\n\n"
            + "\n\n---\n\n".join(
                f"{f['file']}:{f['line']} · {f['claim_text'][:200]}\n{_body(f, lang)}"
                for f in unplaced
            )
        )
        _note(writer, 0, 10, pages[0].height - 20, text, COLOURS["UNCHECKABLE"], "texclaim")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        writer.write(fh)
    return {"placed": placed, "unplaced": [f["id"] for f in unplaced]}


def compiled_pdf(folder: Path, report: dict) -> Path | None:
    """The manuscript's compiled PDF: `<file>.pdf` next to a manuscript file of the report
    (the main file is usually the one with the most checks), else the only PDF in the folder."""
    counts: dict[str, int] = {}
    for u in report.get("units", []):
        counts[u["file"]] = counts.get(u["file"], 0) + 1
    for f in sorted(counts, key=lambda f: -counts[f]):
        p = (folder / f).with_suffix(".pdf")
        if p.is_file():
            return p
    ref = (report.get("reference_document") or {}).get("file")  # the document checked against
    cands = [p for p in folder.glob("*.pdf") if p.name not in (ANNOTATED_PDF, ref)]
    return cands[0] if len(cands) == 1 else None
