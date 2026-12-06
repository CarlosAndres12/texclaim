"""PDF text extraction and normalisation (PLAN §8)."""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

SCANNED_MIN_CHARS = 200  # average characters per page below this means no text layer

_HEADING_LINE = re.compile(
    r"^\s*(?:(?:\d+(?:\.\d+)*\.?|[A-Z]\.)\s+[A-Z][^\n]{1,70}"
    r"|(?:\d+\.?\s+)?(?:references|bibliography|referencias|bibliograf[ií]a|abstract))\s*$",
    re.I,
)
_PAGE_NUMBER = re.compile(r"^\s*(\d{1,5})\s*$")


@dataclass
class Page:
    index: int  # 1-based PDF page
    label: str | None
    text: str


@dataclass
class ExtractedDoc:
    pages: list[Page]
    meta: dict = field(default_factory=dict)

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)

    @property
    def text_sha256(self) -> str:
        return hashlib.sha256(self.full_text.encode("utf-8")).hexdigest()

    @property
    def page_spans(self) -> list[tuple[int, int]]:
        spans, pos = [], 0
        for p in self.pages:
            spans.append((pos, pos + len(p.text)))
            pos += len(p.text) + 2
        return spans

    @property
    def scanned(self) -> bool:
        return bool(self.meta.get("scanned"))

    def to_json(self) -> dict:
        return {
            "pages": [[p.index, p.label, p.text] for p in self.pages],
            "meta": self.meta,
            "text_sha256": self.text_sha256,
        }

    @classmethod
    def from_json(cls, d: dict) -> ExtractedDoc:
        return cls([Page(i, label, t) for i, label, t in d["pages"]], d.get("meta", {}))


class Extractor(Protocol):
    def extract(self, source: Path | bytes) -> ExtractedDoc: ...


# C0/C1 control characters (pypdf emits e.g. \x01 for unmapped glyphs) and private-use code
# points (font-specific glyphs such as big-bracket pieces) carry no text: they become spaces.
_JUNK_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ue000-\uf8ff]")
# TeX accents typeset as separate glyphs: pypdf emits a spacing accent *before* its base letter
# ("Doll´ar", "Luˇci´c", "R´ıo") and a cedilla *after* it ("Gulc¸ehre"); NFKC would turn them into
# " " + combining mark. Macron is left alone: in papers it is mostly a math bar.
_SPACING_ACCENTS = {
    "\u00b4": "\u0301",  # acute
    "\u00a8": "\u0308",  # diaeresis
    "\u02c6": "\u0302",  # circumflex
    "\u02dc": "\u0303",  # tilde
    "\u02c7": "\u030c",  # caron
    "\u02da": "\u030a",  # ring
    "\u02dd": "\u030b",  # double acute
}
_ACCENT_BEFORE = re.compile(f"([{''.join(_SPACING_ACCENTS)}])([A-Za-z\u0131])")
_CEDILLA_AFTER = re.compile("([CcSsTt])\u00b8")
_ARXIV_STAMP = re.compile(
    r"^\s*arXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?\s*\[[\w.\-]+\]\s*\d{1,2}\s+[A-Z][a-z]{2,8}\s+\d{4}\s*$"
)
_LINE_END_HYPHEN = re.compile(r"([^\W_]+)-[ \t]*\n[ \t]*(?=\S)")
_WORD_AT = re.compile(r"[^\W_]+(-)?")
_TOKEN = re.compile(r"[^\W_]+(?:-[^\W_]+)*")
# Prefixes that TeX does not break inside common words but authors hyphenate ("self-attention").
_COMPOUND_PREFIXES = {"self", "semi", "zero", "few", "well", "fine"}


def _fix_accents(t: str) -> str:
    t = _CEDILLA_AFTER.sub("\\1\u0327", t)
    return _ACCENT_BEFORE.sub(
        lambda m: ("i" if m.group(2) == "\u0131" else m.group(2)) + _SPACING_ACCENTS[m.group(1)], t
    )


def _clean_chars(raw: str) -> str:
    t = unicodedata.normalize("NFKC", _fix_accents(raw)).replace("\u00ad", "")
    t = t.replace("\r\n", "\n").replace("\r", "\n").replace("\u2010", "-")
    return _JUNK_CHARS.sub(" ", t)


def hyphen_vocabulary(raw_pages: list[str]) -> Counter[str]:
    """Counts of words and of hyphenated word pairs ("left-to-right" counts "left-to" and
    "to-right") in the document, line-end breaks left out, to resolve line-end hyphens."""
    vocab: Counter[str] = Counter()
    for raw in raw_pages:
        t = _LINE_END_HYPHEN.sub(" ", _clean_chars(raw)).lower()
        for tok in _TOKEN.findall(t):
            parts = tok.split("-")
            vocab.update(parts if len(parts) > 1 else [tok])
            vocab.update(f"{a}-{b}" for a, b in zip(parts, parts[1:], strict=False))
    return vocab


def _join_line_end_hyphen(t: str, vocab: Counter[str] | None) -> str:
    """'exam-\\nple' -> 'example', but 'pre-\\ntraining' -> 'pre-training' when the document
    writes it so, and 'English-\\nto-German' / 'ImageNet-\\n22K' keep their hyphen."""

    def repl(m: re.Match) -> str:
        left = m.group(1)
        nxt = _WORD_AT.match(t, m.end())
        if nxt is None:  # punctuation or symbol follows: leave the line break alone
            return m.group(0)
        right = nxt.group(0).rstrip("-")
        # part of a hyphenated chain: "English-\\nto-German", "left-to-\\nright"
        if nxt.group(1) or t[m.start(1) - 1 : m.start(1)] == "-":
            return left + "-"
        lo, ro = left.lower(), right.lower()
        joined, hyphened = (vocab or {}).get(lo + ro, 0), (vocab or {}).get(f"{lo}-{ro}", 0)
        if hyphened != joined:  # the document itself says which ("Con-\\nVIRT", "pre-\\ntraining")
            return left + ("-" if hyphened > joined else "")
        if not right[0].islower() or left.isdigit() or len(left) == 1:
            return left + "-"  # "ImageNet-22K", "R-CNN", "34-layer", "n-grams"
        return left + ("-" if lo in _COMPOUND_PREFIXES else "")

    return _LINE_END_HYPHEN.sub(repl, t)


def normalize_page(raw: str, vocab: Counter[str] | None = None) -> str:
    """NFKC (expands ligatures), junk glyphs out, TeX accents recombined, soft hyphens out,
    line-end hyphens resolved (`vocab` from `hyphen_vocabulary`), paragraphs kept."""
    t = _join_line_end_hyphen(_clean_chars(raw), vocab)
    lines: list[str] = []
    for line in t.split("\n"):
        if _HEADING_LINE.match(line):
            lines += ["", line.strip(), ""]
        else:
            lines.append(line)
    paras = re.split(r"\n\s*\n", "\n".join(lines))
    cleaned = (re.sub(r"\s+", " ", p).strip() for p in paras)
    return "\n\n".join(p for p in cleaned if p)


def _furniture_key(line: str, page_numbers: set[str]) -> str:
    words = ("#" if w in page_numbers else w for w in line.split())
    return " ".join(words)


def strip_page_furniture(raw_pages: list[str], labels: list[str | None]) -> list[str]:
    """Drop printed page numbers, arXiv side stamps and running headers/footers.

    A page number is a lone number on the first or last line that equals the page's label or
    index. A running header/footer is a first or last line repeated (page number aside) on at
    least three pages and 40% of the document."""
    n = len(raw_pages)
    numbers = [{labels[i] or "", str(i + 1)} - {""} for i in range(n)]

    def trim(lines: list[str], i: int, running: set[str]) -> list[str]:
        for edge in (0, -1):
            while lines and (
                not lines[edge].strip()
                or ((m := _PAGE_NUMBER.match(lines[edge])) and m.group(1) in numbers[i])
                or _furniture_key(lines[edge], numbers[i]) in running
            ):
                lines.pop(edge)
        return lines

    pages = [
        trim([ln for ln in raw.splitlines() if not _ARXIV_STAMP.match(ln)], i, set())
        for i, raw in enumerate(raw_pages)
    ]
    edges: Counter[str] = Counter()
    for i, lines in enumerate(pages):
        edges.update({_furniture_key(ln, numbers[i]) for ln in lines[:1] + lines[-1:]})
    running = {k for k, c in edges.items() if c >= max(3, 0.4 * n) and 3 < len(k) <= 150}
    return ["\n".join(trim(lines, i, running)) for i, lines in enumerate(pages)]


def abstract_doc(text: str) -> ExtractedDoc:
    return ExtractedDoc([Page(1, None, normalize_page(text))], {"abstract": True})


def _infer_labels(raw_pages: list[str], pypdf_labels: list[str]) -> list[str | None]:
    """Prefer real PageLabels; otherwise infer a constant offset from printed page numbers."""
    n = len(raw_pages)
    default = [str(i + 1) for i in range(n)]
    if pypdf_labels and list(pypdf_labels) != default:
        return list(pypdf_labels)
    offsets: Counter[int] = Counter()
    for i, raw in enumerate(raw_pages):
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        for ln in (lines[:1] + lines[-1:]) if lines else []:
            m = _PAGE_NUMBER.match(ln)
            if m:
                offsets[int(m.group(1)) - (i + 1)] += 1
                break
    if offsets:
        off, count = offsets.most_common(1)[0]
        if count >= max(2, n // 2):
            return [str(i + 1 + off) for i in range(n)]
    return default


class PypdfExtractor:
    def extract(self, source: Path | bytes) -> ExtractedDoc:
        from pypdf import PdfReader

        data = source if isinstance(source, bytes) else Path(source).read_bytes()
        reader = PdfReader(io.BytesIO(data))
        raw_pages = []
        for page in reader.pages:
            try:
                raw_pages.append(page.extract_text() or "")
            except Exception:  # noqa: BLE001 - one bad page must not lose the document
                raw_pages.append("")
        try:
            labels = _infer_labels(raw_pages, list(reader.page_labels))
        except Exception:  # noqa: BLE001
            labels = [str(i + 1) for i in range(len(raw_pages))]
        texts = strip_page_furniture(raw_pages, labels)
        vocab = hyphen_vocabulary(texts)
        pages = [Page(i + 1, labels[i], normalize_page(t, vocab)) for i, t in enumerate(texts)]
        total = sum(len(p.text) for p in pages)
        scanned = not pages or total / len(pages) < SCANNED_MIN_CHARS
        return ExtractedDoc(pages, {"n_pages": len(pages), "scanned": scanned})


class FakeExtractor:
    """Returns canned documents keyed by source bytes; counts calls."""

    def __init__(self, docs: dict[bytes, ExtractedDoc] | None = None) -> None:
        self.docs = docs or {}
        self.calls = 0

    def extract(self, source: Path | bytes) -> ExtractedDoc:
        self.calls += 1
        data = source if isinstance(source, bytes) else Path(source).read_bytes()
        return self.docs[data]


def extract_cached(
    data: bytes, cache, extractor: Extractor | None = None
) -> tuple[str, ExtractedDoc]:
    """Extract `data`, reusing the global text cache keyed by (blob sha, EXTRACTOR_VERSION)."""
    from texclaim.versions import EXTRACTOR_VERSION

    blob_sha = hashlib.sha256(data).hexdigest()
    cached = cache.get_text(blob_sha, EXTRACTOR_VERSION)
    if cached:
        return blob_sha, ExtractedDoc.from_json(cached)
    doc = (extractor or PypdfExtractor()).extract(data)
    cache.put_text(blob_sha, EXTRACTOR_VERSION, doc.to_json())
    return blob_sha, doc
