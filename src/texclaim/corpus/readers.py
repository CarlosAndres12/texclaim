"""Readers for the documents of a folder (PLAN_V4 §6.5).

`read_file` turns one file into one or more documents (`Read`): containers give one document per
member (`archive.zip!dir/report.pdf`, `box.mbox!3`, `mail.eml!budget.xlsx`). Each document is
an `ExtractedDoc` (pages of text with labels: PDF pages, sections, slides, sheets or
timestamps) or a status saying why it cannot be read: `scanned` (a PDF without a text layer;
OCR is not supported), `error`, `empty`, `unsupported` or `too_large`.

Formats: PDF; Word, OpenDocument, RTF, EPUB, HTML, Markdown, text, and tables (CSV/TSV, XLSX, ODS,
PC-Axis: rows as text plus the tables themselves for lookups) through texclaim.sources.docs;
email (`.eml`, `.mbox`; `.msg` with the optional `extract-msg` package) with quoted replies set
apart and attachments read as documents of their own; zip
archives; PowerPoint (`.pptx`); transcripts (`.vtt`, `.srt`, speaker-labelled text) with
timestamps as page labels; YAML/JSON/TOML and source files as plain text.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from texclaim.sources import docs
from texclaim.sources.extractor import ExtractedDoc, Page

READER_VERSION = 2  # bump when a reader changes what it extracts (re-reads every file); 2: tables
MAX_BYTES = docs.MAX_BYTES
MAX_DEPTH = 2  # attachments of attachments, members of archives inside archives
MAX_MEMBERS = 1000
MAX_ARCHIVE_BYTES = 500 * 1024 * 1024
PAGE_CHARS = 6000
TRANSCRIPT_PAGE_CHARS = 1500
SCANNED_CHARS_PER_PAGE = 25  # below this a PDF page has no usable text layer

PLAIN_TEXT = {
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml", ".log", ".rst", ".adoc",
    ".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".java", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".cs", ".go", ".rs", ".rb", ".php", ".sh", ".bash", ".zsh", ".ps1", ".sql", ".r", ".m",
    ".swift", ".kt", ".scala", ".pl", ".lua", ".tex", ".bib", ".css", ".scss", ".proto",
    ".tf", ".dockerfile", ".gradle", ".properties", ".env.example",
}  # fmt: skip
EMAIL = {".eml", ".mbox", ".msg"}
TRANSCRIPT = {".vtt", ".srt"}
VIA_DOCS = docs.READABLE - PLAIN_TEXT - TRANSCRIPT
READABLE = VIA_DOCS | PLAIN_TEXT | EMAIL | TRANSCRIPT | {".zip", ".pptx"}
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp", ".webp", ".heic"}
# never recorded: editor and system files
IGNORED_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}


@dataclass
class Read:
    path: str  # relative to the folder; members after "!"
    status: str  # ok | scanned | error | empty | unsupported | too_large
    doc: ExtractedDoc | None = None
    error: str = ""
    fmt: str = ""
    meta: dict = field(default_factory=dict)  # title, date, from, to, subject, url
    # email: fingerprints of this message's own text and of the messages it quotes (the indexer
    # keeps a quoted message only when the folder does not hold it already)
    fingerprint: str = ""
    quoted: list[tuple[str, str]] = field(default_factory=list)  # (fingerprint, text)


def ignored(name: str) -> bool:
    n = name.lower()
    return n.startswith((".", "~$")) or n in IGNORED_NAMES


def read_file(path: Path, rel: str, data: bytes | None = None, depth: int = 0) -> list[Read]:
    """Every document of one file (or of `data`, a member of a container named `path`)."""
    ext = _ext(path)
    fmt = ext.lstrip(".") or "none"
    if ext not in READABLE:
        why = "an image (OCR is not supported)" if ext in IMAGES else (
            f"this kind of file cannot be read ({ext or 'no extension'})")  # fmt: skip
        return [Read(rel, "unsupported", error=why, fmt=fmt)]
    if data is None:
        try:
            if path.stat().st_size > MAX_BYTES:
                return [Read(rel, "too_large", error="larger than 50 MB", fmt=fmt)]
            data = path.read_bytes()
        except OSError as e:
            return [Read(rel, "error", error=e.strerror or str(e), fmt=fmt)]
    elif len(data) > MAX_BYTES:
        return [Read(rel, "too_large", error="larger than 50 MB", fmt=fmt)]
    try:
        if ext == ".zip":
            return _zip(data, rel, depth)
        if ext == ".eml":
            return _email(email.message_from_bytes(data, policy=email.policy.default), rel, depth)
        if ext == ".mbox":
            return _mbox(data, rel, depth)
        if ext == ".msg":
            return _msg(data, rel, depth)
        if ext == ".pdf":
            return [_pdf(data, rel)]
        if ext == ".pptx":
            return [_ok(rel, _pptx(data, path.name), "pptx")]
        if ext in TRANSCRIPT:
            return [_ok(rel, _cues(docs._decode(data), path.name, ext), fmt)]
        if ext in PLAIN_TEXT:
            return [_ok(rel, plain_pages(docs._decode(data), {"file": path.name, "format": fmt}),
                        fmt)]  # fmt: skip
        if ext == ".txt":
            text = docs._decode(data)
            if is_transcript(text):
                return [_ok(rel, _speaker_pages(text, path.name), "transcript")]
        doc = docs.read_document(path, data=data, kind=ext)
        return [_ok(rel, doc, fmt)]
    except docs.DocumentError as e:
        msg = str(e)
        status = "empty" if ("has no text" in msg or "has no rows" in msg) else "error"
        return [Read(rel, status, error=msg, fmt=fmt)]
    except Exception as e:  # noqa: BLE001 - a damaged file never stops the index
        return [Read(rel, "error", error=f"could not be read ({type(e).__name__})", fmt=fmt)]


def _ext(path: Path) -> str:
    name = path.name.lower()
    return ".env.example" if name.endswith(".env.example") else path.suffix.lower()


def _ok(rel: str, doc: ExtractedDoc, fmt: str, meta: dict | None = None) -> Read:
    if not doc.pages or not any(p.text.strip() for p in doc.pages):
        return Read(rel, "empty", error="no text", fmt=fmt)
    m = {k: v for k, v in (meta or {}).items() if v}
    if doc.meta.get("title") and "title" not in m:
        m["title"] = str(doc.meta["title"])[:300]
    return Read(rel, "ok", doc, fmt=fmt, meta=m)


def plain_pages(text: str, meta: dict, size: int = PAGE_CHARS) -> ExtractedDoc:
    """Text cut into pages of about `size` characters at blank lines (no heading inference:
    `#` starts a comment in YAML, TOML and source files)."""
    text = text.replace("\r\n", "\n").strip("\n")
    if not text.strip():
        raise docs.DocumentError(f"{meta.get('file', 'the file')} has no text")
    pages: list[Page] = []
    cur: list[str] = []
    n = 0
    for para in re.split(r"\n\s*\n", text):
        if n + len(para) > size and cur:
            pages.append(Page(len(pages) + 1, None, "\n\n".join(cur)))
            cur, n = [], 0
        while len(para) > size * 2:  # one huge block (minified JSON): cut it
            pages.append(Page(len(pages) + 1, None, para[:size]))
            para = para[size:]
        cur.append(para)
        n += len(para) + 2
    if cur:
        pages.append(Page(len(pages) + 1, None, "\n\n".join(cur)))
    return ExtractedDoc(pages, {**meta, "n_pages": len(pages)})


# ---- PDF ------------------------------------------------------------------------------------
def _pdf(data: bytes, rel: str) -> Read:
    from texclaim.sources.extractor import PypdfExtractor

    if data[:5] != b"%PDF-":
        return Read(rel, "error", error="not a PDF", fmt="pdf")
    try:
        doc = PypdfExtractor().extract(data)
    except Exception as e:  # noqa: BLE001 - damaged or encrypted
        return Read(rel, "error", error=f"could not be read ({type(e).__name__})", fmt="pdf")
    # A short letter or receipt is not a scan: only pages with (almost) no text layer are.
    chars = sum(len(p.text.strip()) for p in doc.pages)
    if doc.scanned and chars < SCANNED_CHARS_PER_PAGE * max(1, len(doc.pages)):
        return Read(rel, "scanned", error="no text layer (a scan); OCR is not supported",
                    fmt="pdf")  # fmt: skip
    title = (doc.meta.get("title") or "").strip()
    return _ok(rel, doc, "pdf", {"title": title})


# ---- archives -------------------------------------------------------------------------------
def _zip(data: bytes, rel: str, depth: int) -> list[Read]:
    if depth >= MAX_DEPTH:
        return [Read(rel, "unsupported", error="an archive nested too deep", fmt="zip")]
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return [Read(rel, "error", error="not a valid zip archive", fmt="zip")]
    out: list[Read] = []
    total = 0
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        for i in sorted(infos, key=lambda i: i.filename)[:MAX_MEMBERS]:
            name = i.filename
            parts = [p for p in name.split("/") if p]
            if not parts or any(ignored(p) for p in parts) or parts[0] == "__MACOSX":
                continue
            member = f"{rel}!{'/'.join(parts)}"
            total += i.file_size
            if i.file_size > MAX_BYTES or total > MAX_ARCHIVE_BYTES:
                out.append(Read(member, "too_large", error="larger than 50 MB",
                                fmt=_ext(Path(parts[-1])).lstrip(".")))  # fmt: skip
                continue
            if i.flag_bits & 0x1:
                out.append(Read(member, "error", error="encrypted in the archive",
                                fmt=_ext(Path(parts[-1])).lstrip(".")))  # fmt: skip
                continue
            out += read_file(Path(parts[-1]), member, z.read(i), depth + 1)
    if not out:
        return [Read(rel, "empty", error="an empty archive", fmt="zip")]
    return out


# ---- email ----------------------------------------------------------------------------------
_REPLY_HEADER = re.compile(
    r"^(?:On .{0,300}wrote:|El .{0,300}escribi[oó]:|-{2,}\s*(?:Original Message|Mensaje original|"
    r"Forwarded message|Mensaje reenviado)\s*-{2,}.*|_{5,})\s*$",
    re.I,
)
_OUTLOOK = re.compile(r"^(?:From|De):\s+\S.*$", re.I)
_OUTLOOK_NEXT = re.compile(r"^(?:Sent|Date|Enviado|Fecha|To|Para):\s", re.I)
_HEADER_LINE = re.compile(r"^(?:From|De|Sent|Date|Enviado|Fecha|To|Para|Cc|Subject|Asunto):\s",
                          re.I)  # fmt: skip


def fingerprint(text: str) -> str:
    """The first 30 words of a message body, normalised: the same message quoted elsewhere (with
    other line breaks or `>` marks) gets the same fingerprint."""
    words = re.findall(r"\w+", text.lower())[:30]
    if len(words) < 5:
        return ""
    return hashlib.sha256(" ".join(words).encode()).hexdigest()[:16]


def split_reply(body: str) -> tuple[str, list[str]]:
    """(the message's own text, the earlier messages it quotes)."""
    lines = body.replace("\r\n", "\n").split("\n")
    own: list[str] = []
    quoted: list[str] = []
    cut = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if _REPLY_HEADER.match(s) or (
            _OUTLOOK.match(s) and any(_OUTLOOK_NEXT.match(x.strip()) for x in lines[i + 1 : i + 5])
        ):
            cut = i
            break
    head = lines if cut is None else lines[:cut]
    block: list[str] = []
    for ln in head:
        if ln.lstrip().startswith(">"):
            block.append(re.sub(r"^\s*(?:>\s?)+", "", ln))
            continue
        if block:
            quoted.append("\n".join(block))
            block = []
        own.append(ln)
    if block:
        quoted.append("\n".join(block))
    if cut is not None:
        tail = [re.sub(r"^\s*(?:>\s?)+", "", x) for x in lines[cut + 1 :]]
        tail = [x for x in tail if not _HEADER_LINE.match(x.strip())]
        if "\n".join(tail).strip():
            quoted.append("\n".join(tail))
    return "\n".join(own).strip(), [q.strip() for q in quoted if q.strip()]


def _body_text(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        payload = part.get_payload(decode=True) or b""
        content = docs._decode(payload)
    if part.get_content_subtype() == "html":
        from texclaim.formats.html import html_to_markdown

        conv = html_to_markdown(content)
        content = docs._unmark(re.sub(r"\A---\n.*?\n---\n", "", conv.markdown, flags=re.S))
    return content


def _email(msg, rel: str, depth: int) -> list[Read]:
    subject = str(msg.get("subject", "") or "").strip()
    sender = str(msg.get("from", "") or "").strip()
    to = str(msg.get("to", "") or "").strip()
    cc = str(msg.get("cc", "") or "").strip()
    date = ""
    try:
        if msg.get("date"):
            date = parsedate_to_datetime(str(msg["date"])).date().isoformat()
    except (TypeError, ValueError, IndexError):
        date = ""
    own, quoted = split_reply(_body_text(msg))
    head = [f"From: {sender}", f"To: {to}"] + ([f"Cc: {cc}"] if cc else []) + (
        [f"Date: {date}"] if date else []) + [f"Subject: {subject}"]  # fmt: skip
    text = "\n".join(head) + "\n\n" + (own or "(no text of its own)")
    meta = {"title": subject[:300], "date": date, "from": sender[:300], "to": to[:300],
            "subject": subject[:300]}  # fmt: skip
    doc = ExtractedDoc([Page(1, None, text)], {"file": rel.rsplit("/", 1)[-1], "format": "eml"})
    r = _ok(rel, doc, "eml", meta)
    r.fingerprint = fingerprint(own)
    r.quoted = [(fingerprint(q), q) for q in quoted if fingerprint(q)]
    out = [r]
    if depth < MAX_DEPTH:
        for part in msg.iter_attachments():
            name = part.get_filename()
            if not name or ignored(name):
                continue
            name = name.replace("/", "_").replace("\\", "_")
            try:
                payload = part.get_payload(decode=True)
            except Exception:  # noqa: BLE001
                payload = None
            if payload is None:
                payload = str(part.get_payload()).encode()
            out += read_file(Path(name), f"{rel}!{name}", payload, depth + 1)
    return out


def _mbox(data: bytes, rel: str, depth: int) -> list[Read]:
    """Messages of an mbox file (`box.mbox!1`, `box.mbox!2`, … in file order)."""
    chunks: list[list[bytes]] = []
    for line in data.split(b"\n"):
        if line.startswith(b"From "):  # a body line "From …" is stored as ">From …"
            chunks.append([])
            continue
        if not chunks:
            chunks.append([])
        chunks[-1].append(re.sub(rb"^>(>*From )", rb"\1", line))
    out: list[Read] = []
    n = 0
    for c in chunks:
        raw = b"\n".join(c).strip()
        if not raw:
            continue
        n += 1
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        out += _email(msg, f"{rel}!{n}", depth)
    return out or [Read(rel, "empty", error="no messages", fmt="mbox")]


def _msg(data: bytes, rel: str, depth: int) -> list[Read]:
    """Outlook `.msg` through the optional `extract-msg` package (`pip install texclaim[msg]`)."""
    try:
        import extract_msg  # type: ignore[import-not-found]
    except ImportError:
        return [
            Read(
                rel,
                "unsupported",
                fmt="msg",
                error="Outlook .msg needs the optional extra: pip install 'texclaim[msg]'",
            )
        ]
    m = extract_msg.openMsg(data)  # fmt: skip
    try:
        body = m.body or ""
        own, quoted = split_reply(body)
        date = ""
        try:
            date = m.date.date().isoformat() if m.date else ""
        except AttributeError:
            date = ""
        subject = (m.subject or "").strip()
        head = [f"From: {m.sender or ''}", f"To: {m.to or ''}"] + (
            [f"Date: {date}"] if date else []) + [f"Subject: {subject}"]  # fmt: skip
        text = "\n".join(head) + "\n\n" + (own or "(no text of its own)")
        doc = ExtractedDoc([Page(1, None, text)], {"file": rel, "format": "msg"})
        r = _ok(rel, doc, "msg", {"title": subject, "date": date, "subject": subject,
                                  "from": str(m.sender or "")})  # fmt: skip
        r.fingerprint = fingerprint(own)
        r.quoted = [(fingerprint(q), q) for q in quoted if fingerprint(q)]
        out = [r]
        if depth < MAX_DEPTH:
            for a in m.attachments:
                name = (getattr(a, "longFilename", None) or getattr(a, "shortFilename", None)
                        or "")  # fmt: skip
                payload = getattr(a, "data", None)
                if name and isinstance(payload, bytes) and not ignored(name):
                    out += read_file(Path(name), f"{rel}!{name}", payload, depth + 1)
        return out
    finally:
        m.close()


# ---- PowerPoint -----------------------------------------------------------------------------
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _slide_text(xml: bytes) -> str:
    root = ET.fromstring(xml)
    paras = []
    for p in root.iter(f"{_A}p"):
        t = "".join(x.text or "" for x in p.iter(f"{_A}t")).strip()
        if t:
            paras.append(t)
    return "\n".join(paras)


def _pptx(data: bytes, name: str) -> ExtractedDoc:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise docs.DocumentError(f"{name} is not a valid .pptx file") from e
    pages = []
    with z:
        names = z.namelist()
        slides = sorted(
            (int(m.group(1)), n) for n in names
            if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n))
        )  # fmt: skip
        for num, n in slides:
            text = _slide_text(z.read(n))
            note = f"ppt/notesSlides/notesSlide{num}.xml"
            if note in names:
                nt = _slide_text(z.read(note))
                nt = "\n".join(x for x in nt.split("\n") if not x.strip().isdigit())
                if nt.strip():
                    text += ("\n\n" if text else "") + "Notes: " + nt
            if text.strip():
                pages.append(Page(num, f"slide {num}", text))
    if not pages:
        raise docs.DocumentError(f"{name} has no text")
    return ExtractedDoc(pages, {"file": name, "format": "pptx", "n_pages": len(pages)})


# ---- transcripts ----------------------------------------------------------------------------
_CUE_TIME = re.compile(
    r"^\s*((?:\d{1,2}:)?\d{1,2}:\d{2})[.,]\d{1,3}\s*-->\s*((?:\d{1,2}:)?\d{1,2}:\d{2})[.,]\d{1,3}"
)
_VOICE = re.compile(r"<v(?:\.[\w.]+)?\s+([^>]+)>")
_TAGS = re.compile(r"</?[^>]+>")


def hms(stamp: str) -> str:
    """'1:02:03' / '02:03' / '2:03' -> '01:02:03' / '00:02:03'."""
    parts = [int(x) for x in stamp.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3:]
    return f"{h:02d}:{m:02d}:{s:02d}"


def _group(lines: list[tuple[str | None, str]], name: str, fmt: str) -> ExtractedDoc:
    """Transcript lines `(timestamp, text)` in pages of about 1,500 characters; a page's label is
    its first timestamp."""
    pages: list[Page] = []
    cur: list[str] = []
    label: str | None = None
    n = 0
    for stamp, text in lines:
        if n + len(text) > TRANSCRIPT_PAGE_CHARS and cur:
            pages.append(Page(len(pages) + 1, label, "\n".join(cur)))
            cur, n, label = [], 0, None
        if label is None and stamp:
            label = stamp
        cur.append(text)
        n += len(text) + 1
    if cur:
        pages.append(Page(len(pages) + 1, label, "\n".join(cur)))
    if not pages:
        raise docs.DocumentError(f"{name} has no text")
    return ExtractedDoc(pages, {"file": name, "format": fmt, "n_pages": len(pages),
                                "transcript": True})  # fmt: skip


def _cues(text: str, name: str, ext: str) -> ExtractedDoc:
    """WebVTT / SRT cues as `[hh:mm:ss] Speaker: words` lines."""
    out: list[tuple[str | None, str]] = []
    stamp: str | None = None
    buf: list[str] = []

    def flush() -> None:
        if stamp and buf:
            words = " ".join(buf)
            m = _VOICE.search(words)
            speaker = m.group(1).strip() if m else ""
            words = " ".join(_TAGS.sub("", words).split())
            if words:
                out.append((stamp, f"[{stamp}] " + (f"{speaker}: " if speaker else "") + words))

    for ln in text.split("\n"):
        m = _CUE_TIME.match(ln)
        if m:
            flush()
            stamp, buf = hms(m.group(1)), []
            continue
        s = ln.strip()
        if not s:
            flush()
            stamp, buf = None, []
            continue
        if stamp is None:
            continue  # WEBVTT header, cue numbers and identifiers, NOTE blocks
        buf.append(s)
    flush()
    return _group(out, name, ext.lstrip("."))


_STAMPED = re.compile(r"^\s*\[?((?:\d{1,2}:)?\d{1,2}:\d{2})(?:[.,]\d+)?\]?\s+")
_SPEAKER = re.compile(r"^\s*(?:\[?(?:\d{1,2}:)?\d{1,2}:\d{2}\]?\s+)?([A-ZÁÉÍÓÚÑ][\w.'-]*"
                      r"(?: [A-ZÁÉÍÓÚÑ][\w.'-]*){0,3}|[A-ZÁÉÍÓÚÑ ]{2,30}):\s+\S")  # fmt: skip


def is_transcript(text: str) -> bool:
    """Speaker-labelled text ("JANE DOE: …", "[00:01:02] Moderator: …"): at least five turns
    and at least 40% of the non-empty lines."""
    lines = [x for x in text.split("\n") if x.strip()]
    if len(lines) < 5:
        return False
    turns = sum(1 for x in lines if _SPEAKER.match(x) or _STAMPED.match(x))
    return turns >= 5 and turns >= 0.4 * len(lines)


def _speaker_pages(text: str, name: str) -> ExtractedDoc:
    out: list[tuple[str | None, str]] = []
    for ln in text.replace("\r\n", "\n").split("\n"):
        if not ln.strip():
            continue
        m = _STAMPED.match(ln)
        out.append((hms(m.group(1)) if m else None, ln.rstrip()))
    return _group(out, name, "transcript")
