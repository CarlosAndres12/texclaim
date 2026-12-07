"""A Word copy of the manuscript with a comment at each finding (PLAN_V4 §6.9).

The copy is a new file; the manuscript is never modified. A Word manuscript is copied as it is
and comments are added to its XML; any other manuscript (Markdown, text, HTML, ODT, RTF, EPUB, a
PDF's text, LaTeX) is first converted to Word with pandoc. Each open finding (a statement whose
check was flagged, a statement a person marked, a deterministic document check) becomes a Word
comment by "texclaim" anchored on the paragraph that holds the statement; findings whose text is
not found are listed in one comment on the first paragraph. Only the standard library is used
(zipfile and string edits of the WordprocessingML parts); comments already in the document are
kept.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from xml.sax.saxutils import escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
COMMENTS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
COMMENTS_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
AUTHOR = "texclaim"
SUFFIX = "_texclaim_comments.docx"

_P = re.compile(r"<w:p(?=[ >])[^>]*>.*?</w:p>", re.S)
_T = re.compile(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>|<w:(tab|br|cr)\b[^>]*/>")
_PPR_END = re.compile(r"</w:pPr>")

WORDS = {
    "en": {"SUPPORTED": "Supported", "PARTIALLY_SUPPORTED": "Partly supported",
           "CONTRADICTED": "Contradicted", "NOT_FOUND": "Not supported",
           "UNCHECKABLE": "Can't tell", "wrong": "What is wrong", "says": "What the source says",
           "fix": "Suggested fix", "source": "Source", "check": "Document check",
           "unplaced": "{n} finding(s) could not be placed in the text:", "you": "set by a person",
           "reference": "the reference document", "manuscript": "this document",
           "inherited": "because of a statement it rests on"},
    "es": {"SUPPORTED": "Respaldada", "PARTIALLY_SUPPORTED": "Parcialmente respaldada",
           "CONTRADICTED": "Contradicha", "NOT_FOUND": "Sin respaldo",
           "UNCHECKABLE": "No se puede saber", "wrong": "Qué está mal",
           "says": "Qué dice la fuente", "fix": "Corrección sugerida", "source": "Fuente",
           "check": "Comprobación del documento",
           "unplaced": "{n} hallazgo(s) no se pudieron ubicar en el texto:",
           "you": "puesto por una persona", "reference": "el documento de referencia",
           "manuscript": "este documento", "inherited": "por una afirmación en la que se apoya"},
}  # fmt: skip


def _norm(s: str) -> str:
    s = re.sub(r"\[@[^\]]*\]|\[\d+(?:[-–,\s]+\d+)*\]", " ", s or "")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]", "", s)


def _para_text(xml: str) -> str:
    out = []
    for m in _T.finditer(xml):
        out.append(m.group(1) if m.group(1) is not None else " ")
    import html

    return html.unescape("".join(out))


def _find(paras: list[str], text: str) -> int | None:
    n = _norm(text)
    if not n:
        return None
    for size in (80, 50, 30, 18):
        if len(n) < size and size != 18:
            continue
        probe = n[:size]
        for i, p in enumerate(paras):
            if probe in p:
                return i
    return None


def comment_items(rep: dict, language: str = "en") -> list[dict]:
    """(text to find, comment lines) for every open finding and document check."""
    from texclaim import profiles

    w = WORDS.get(language, WORDS["en"])
    labels = profiles.verdict_words(rep.get("profile"), language) or {}
    items: list[dict] = []
    for f in rep.get("findings", []):
        if f.get("suppressed") or (f.get("review") or {}).get("status") in ("dismissed", "fixed"):
            continue
        v = f.get("effective_verdict") or f.get("verdict")
        head = labels.get(v) or w.get(v, v or "")
        key = f.get("bib_key")
        src = (w["reference"] if key == "@doc" else w["manuscript"] if key == "@self"
               else key)  # fmt: skip
        lines = [f"texclaim: {head}" + (f" ({w['source']}: {src})" if src else "")]
        if f.get("kind") == "human":
            lines[0] += f" — {w['you']}"
        elif f.get("kind") == "cascade":
            lines[0] += f" — {w['inherited']}"
        for k, label in (("what_is_wrong", w["wrong"]), ("what_source_says", w["says"]),
                         ("suggested_fix", w["fix"])):  # fmt: skip
            if f.get(k):
                lines.append(f"{label}: {f[k]}")
        items.append({"text": f.get("claim_text") or f.get("text") or "", "lines": lines,
                      "line": f.get("line")})  # fmt: skip
    by_line: dict[tuple, str] = {}
    for c in rep.get("claims", []):
        by_line.setdefault((c.get("file"), c.get("line")), c.get("text") or "")
    for i in rep.get("integrity", []):
        if i.get("group") != "document" or i.get("suppressed"):
            continue
        text = by_line.get((i.get("file"), i.get("line")), "")
        items.append({"text": text, "lines": [f"texclaim: {w['check']} ({i['code']})",
                                              i["detail"]], "line": i.get("line")})  # fmt: skip
    return items


def _comment_xml(cid: int, lines: list[str], when: str) -> str:
    paras = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{escape(x)}</w:t></w:r></w:p>' for x in lines
    )
    return (f'<w:comment w:id="{cid}" w:author="{AUTHOR}" w:date="{when}" w:initials="tc">'
            f"{paras}</w:comment>")  # fmt: skip


def annotate_docx(src: Path, items: list[dict], out: Path) -> dict:
    """Copy `src` to `out` with one comment per item. Returns {"placed", "unplaced"}."""
    with zipfile.ZipFile(src) as z:
        parts = {n: z.read(n) for n in z.namelist()}
        infos = {i.filename: i for i in z.infolist()}
    doc = parts["word/document.xml"].decode("utf-8")
    paras = list(_P.finditer(doc))
    texts = [_norm(_para_text(m.group(0))) for m in paras]
    existing = parts.get("word/comments.xml", b"").decode("utf-8")
    ids = [int(x) for x in re.findall(r'<w:comment\b[^>]*\bw:id="(\d+)"', existing)]
    next_id = max(ids, default=-1) + 1
    when = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    at: dict[int, list[int]] = {}
    comments: list[str] = []
    unplaced: list[dict] = []
    for it in items:
        i = _find(texts, it["text"])
        if i is None:
            unplaced.append(it)
            continue
        comments.append(_comment_xml(next_id, it["lines"], when))
        at.setdefault(i, []).append(next_id)
        next_id += 1
    if unplaced and paras:
        lines = [WORDS["en"]["unplaced"].format(n=len(unplaced))]
        for it in unplaced:
            lines.append(" · ".join(it["lines"]) + (f" ({it['text'][:80]})" if it["text"] else ""))
        comments.append(_comment_xml(next_id, lines, when))
        at.setdefault(0, []).append(next_id)
    pieces, pos = [], 0
    for i, m in enumerate(paras):
        if i not in at:
            continue
        p = m.group(0)
        starts = "".join(f'<w:commentRangeStart w:id="{c}"/>' for c in at[i])
        ends = "".join(
            f'<w:commentRangeEnd w:id="{c}"/><w:r><w:commentReference w:id="{c}"/></w:r>'
            for c in at[i]
        )  # fmt: skip
        pp = _PPR_END.search(p)
        if pp:
            p = p[: pp.end()] + starts + p[pp.end() :]
        else:
            head = re.match(r"<w:p(?:\s[^>]*)?>", p)
            p = p[: head.end()] + starts + p[head.end() :]
        p = p[: -len("</w:p>")] + ends + "</w:p>"
        pieces.append(doc[pos : m.start()])
        pieces.append(p)
        pos = m.end()
    pieces.append(doc[pos:])
    parts["word/document.xml"] = "".join(pieces).encode("utf-8")
    if existing:
        # pandoc writes an empty `<w:comments ... />`
        existing = re.sub(r"<w:comments\b([^>]*?)\s*/>", r"<w:comments\1></w:comments>", existing)
        body = existing.replace("</w:comments>", "".join(comments) + "</w:comments>")
    else:
        body = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                f'<w:comments xmlns:w="{W_NS}">' + "".join(comments) + "</w:comments>")  # fmt: skip
    parts["word/comments.xml"] = body.encode("utf-8")
    rels = parts["word/_rels/document.xml.rels"].decode("utf-8")
    if COMMENTS_REL not in rels:
        used = set(re.findall(r'Id="([^"]+)"', rels))
        rid = next(f"rIdTc{n}" for n in range(1, 1000) if f"rIdTc{n}" not in used)
        rels = rels.replace(
            "</Relationships>",
            f'<Relationship Id="{rid}" Type="{COMMENTS_REL}" Target="comments.xml"/>'
            "</Relationships>",
        )
        parts["word/_rels/document.xml.rels"] = rels.encode("utf-8")
    ct = parts["[Content_Types].xml"].decode("utf-8")
    if "/word/comments.xml" not in ct:
        ct = ct.replace("</Types>", f'<Override PartName="/word/comments.xml" '
                                    f'ContentType="{COMMENTS_CT}"/></Types>')  # fmt: skip
        parts["[Content_Types].xml"] = ct.encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        order = ["[Content_Types].xml"] + [n for n in parts if n != "[Content_Types].xml"]
        for n in order:
            info = infos.get(n) or zipfile.ZipInfo(n, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, parts[n])
    tmp.replace(out)
    return {"placed": len(items) - len(unplaced), "unplaced": len(unplaced)}


def manuscript_file(folder: Path, rep: dict) -> Path | None:
    """The manuscript the report is about (the file with the most statements)."""
    counts: dict[str, int] = {}
    for c in rep.get("claims", []) or rep.get("units", []):
        f = c.get("file")
        if f:
            counts[f] = counts.get(f, 0) + 1
    for f in sorted(counts, key=lambda f: -counts[f]):
        p = folder / f
        if p.is_file():
            return p
    return None


def _to_docx(folder: Path, src: Path, tmp: Path) -> Path:
    """Any manuscript as a Word file (pandoc)."""
    from texclaim.formats import PANDOC_READERS, kind_of, pandoc_bin

    kind = kind_of(src)
    out = tmp / "manuscript.docx"
    args = [pandoc_bin()]
    if kind == "latex" or src.suffix.lower() == ".tex":
        args += [str(src), "-f", "latex"]
    elif kind in PANDOC_READERS:
        args += [str(src), "-f", PANDOC_READERS[kind]]
    elif kind == "html":
        args += [str(src), "-f", "html"]
    elif kind == "markdown":
        args += [str(src), "-f", "markdown"]
    else:  # text and PDF: their Markdown conversion, line for line
        if kind == "pdf":
            from texclaim.formats.pdf import pdf_to_markdown

            md = pdf_to_markdown(src).markdown
        else:
            from texclaim.formats import _decode
            from texclaim.formats.text import txt_to_markdown

            md = txt_to_markdown(_decode(src.read_bytes()).replace("\r\n", "\n"))
        (tmp / "manuscript.md").write_text(md, encoding="utf-8")
        args += [str(tmp / "manuscript.md"), "-f", "markdown"]
    r = subprocess.run([*args, "-o", str(out)], cwd=src.parent, capture_output=True, text=True,
                       timeout=120, check=False)  # fmt: skip
    if r.returncode != 0:
        raise RuntimeError(f"pandoc could not convert {src.name}: {r.stderr.strip()[:300]}")
    return out


def export_comments_docx(folder: Path, rep: dict, out: Path | None = None,
                         language: str | None = None) -> tuple[Path, dict]:  # fmt: skip
    """Write the Word copy with comments; returns (path, {"placed", "unplaced"})."""
    folder = folder.resolve()
    src = manuscript_file(folder, rep)
    if src is None:
        raise FileNotFoundError("the manuscript file of the report was not found")
    language = language or (rep.get("run") or {}).get("report_language") or "en"
    out = out or folder / f"{src.stem}{SUFFIX}"
    items = comment_items(rep, language)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        if src.suffix.lower() == ".docx":
            base = tmp / "manuscript.docx"
            shutil.copyfile(src, base)
        else:
            base = _to_docx(folder, src, tmp)
        res = annotate_docx(base, items, out)
    return out, res
