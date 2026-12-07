"""Citations without a .bib (PLAN_V4 §6.4): links, source footnotes and attributions.

Only for non-academic profiles. Before pandoc, the Markdown of the manuscript is rewritten so that
hyperlinks and source footnotes become pandoc citations `[@key]` with generated BibTeX entries.
Line counts are preserved (a footnote definition becomes empty lines) and keys are derived from
the content, so they do not shift when the document changes elsewhere:

- a hyperlink becomes `[@lnk-<sha6(url without #anchor)>]`; links to doi.org and arXiv carry a
  `doi`/`eprint` field and are looked up like any academic citation; relative links to local files
  resolve to that file (the anchor becomes the citation's locator); intranet addresses resolve
  through a URL-prefix → folder map; anchors and links to the same document are cross-references
  (the text stays, the link is checked for being broken);
- a footnote that names a source (a URL, a DOI, "Source:", "Fuente:", or a short note with a year
  or a file name) becomes `[@fn-<sha6(note)>]`; other footnotes stay statements;
- bare and angle-bracket URLs become citations too.

The link inventory (`Link`) travels with the converted manuscript: the source resolver
(texclaim.sources.links) reads the address, file and anchor from it rather than from BibTeX.
Attributions ("according to X", "según X", "X reported that") are found in the claim text by
`attribution()` and recorded on the claim; texclaim.quotes.resolve finds the source they name.
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

LINK_PREFIX = "lnk-"
NOTE_PREFIX = "fn-"
GENERATED = re.compile(r"^(?:lnk|fn)-[0-9a-f]{6,10}$")

_INLINE = re.compile(
    r"(?<![!\\])\[(?P<text>(?:[^\[\]\\]|\\.)*)\]\(\s*<?(?P<url>[^)\s>]+)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)"
)
_AUTOLINK = re.compile(r"\\?<(?P<url>(?:https?|ftp)://[^>\s\\]+(?:\\[^>\s][^>\s\\]*)*)\\?>")
_BARE = re.compile(r"(?<![(<\[\w/=\"'])(?P<url>https?://[^\s<>()\[\]\"']+[^\s<>()\[\]\"'.,;:!?])")
_NOTE_REF = re.compile(r"\[\^(?P<id>[^\]\s]+)\](?!:)")
_NOTE_DEF = re.compile(r"^\[\^(?P<id>[^\]\s]+)\]:\s?(?P<text>.*)$")
_INLINE_NOTE = re.compile(r"\^\[(?P<text>[^\[\]]*(?:\[[^\[\]]*\][^\[\]]*)*)\]")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+[^\s\"<>.,;)\]])", re.I)
_URL_IN = re.compile(r"(?:https?|ftp)://[^\s<>()\"']+[^\s<>()\"'.,;:!?]")
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_FILE_NAME = re.compile(
    r"\b[\w\-. ]{1,80}\.(?:pdf|docx?|xlsx?|csv|tsv|odt|ods|rtf|txt|md|html?|pptx?|json|ya?ml|"
    r"vtt|srt|eml)\b",
    re.I,
)
_SOURCE_WORD = re.compile(
    r"^\s*(?:\*\*|_)?(?:sources?|fuentes?|data|datos|based on|elaboraci[oó]n propia a partir de|"
    r"from|de|seg[uú]n|retrieved from|available at|disponible en|see|v[eé]ase|cf\.)\b",
    re.I,
)
_DOC_EXT = {".pdf", ".docx", ".doc", ".odt", ".rtf", ".epub", ".html", ".htm", ".xhtml", ".md",
            ".markdown", ".txt", ".csv", ".tsv", ".xlsx", ".json", ".yaml", ".yml", ".toml",
            ".vtt", ".srt"}  # fmt: skip
_TRAILING_PUNCT = re.compile(r"^[.,;:!?]$")


@dataclass
class Link:
    """One citation made from a link or a footnote (or a cross-reference that is not one)."""

    key: str  # lnk-… / fn-…; "" for cross-references
    kind: str  # web | doi | arxiv | file | intranet | footnote | xref
    line: int  # 1-based line of the converted Markdown where it was found
    text: str = ""  # link text or footnote text
    url: str | None = None
    path: str | None = None  # local file, relative to the paper folder (or absolute)
    anchor: str | None = None
    exists: bool | None = None  # local files and anchors: whether the target exists
    doi: str | None = None
    arxiv: str | None = None

    def to_json(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "")}


@dataclass
class Rewritten:
    markdown: str
    bibtex: str
    links: list[Link] = field(default_factory=list)


def sha6(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:6]


def _bib(s: str) -> str:
    s = s.replace("\\", " ").replace("{", "(").replace("}", ")")
    return " ".join(re.sub(r"([%&#_$])", r"\\\1", s).split())[:300]


def heading_ids(md: str) -> set[str]:
    """Identifiers pandoc gives the headings (explicit `{#id}` or automatic)."""
    ids: set[str] = set()
    for m in re.finditer(r"^#{1,6}\s+(.*?)\s*(?:\{#([^}\s]+)[^}]*\})?\s*$", md, re.M):
        if m.group(2):
            ids.add(m.group(2))
        ids.add(auto_id(m.group(1)))
    for m in re.finditer(r"\{#([\w:.-]+)", md):
        ids.add(m.group(1))
    return ids


def auto_id(title: str) -> str:
    t = re.sub(r"[*_`\[\]()]", "", title).strip().lower()
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if c.isalnum() or c in " -_.")
    t = re.sub(r"\s+", "-", t)
    return re.sub(r"^[^a-z]+", "", t) or "section"


def is_source_note(text: str) -> bool:
    """A footnote that names a source rather than making a statement."""
    t = " ".join(text.split())
    if not t:
        return False
    if _URL_IN.search(t) or _DOI.search(t) or _SOURCE_WORD.match(t):
        return True
    words = len(re.findall(r"\w+", t))
    return words <= 25 and bool(_YEAR.search(t) or _FILE_NAME.search(t))


def anchor_note(anchor: str | None) -> str | None:
    """A link's #anchor as a citation locator: `page=4` → `p. 4`, `clause-7.2` → `clause 7.2`."""
    if not anchor:
        return None
    a = unquote(anchor)
    if m := re.match(r"^page=(\d+)", a, re.I):
        return f"p. {m.group(1)}"
    a = re.sub(r"[-_]+", " ", a).strip()
    a = re.sub(r"(?<=\d) (?=\d)", ".", a)  # clause-7-2 → clause 7.2
    return a or None


class _Keys:
    """Content keys; a collision of the short hash with a different value gets a longer one."""

    def __init__(self) -> None:
        self.by_value: dict[str, str] = {}
        self.taken: dict[str, str] = {}

    def get(self, prefix: str, value: str) -> str:
        if value in self.by_value:
            return self.by_value[value]
        full = hashlib.sha256(value.encode("utf-8")).hexdigest()
        for n in (6, 8, 10):
            key = prefix + full[:n]
            if key not in self.taken:
                self.taken[key] = value
                self.by_value[value] = key
                return key
        raise ValueError("hash collision")  # pragma: no cover


def _line_of(md: str, offset: int) -> int:
    return md.count("\n", 0, offset) + 1


def _marker(key: str, note: str | None) -> str:
    if note:
        note = note.replace("]", ")").replace("[", "(").replace(";", ",")
        return f"[@{key}, {note}]"
    return f"[@{key}]"


def classify_url(
    url: str, doc_dir: Path, paper: Path, manuscript: str | None, folders: dict[str, str]
) -> Link:
    """What a link target is (the key is filled in by the caller)."""
    if url.startswith("#"):
        return Link("", "xref", 0, anchor=url[1:])
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    anchor = parts.fragment or None
    bare = url.split("#", 1)[0]
    if scheme in ("http", "https", "ftp"):
        low = bare.lower()
        if m := re.search(r"(?:dx\.)?doi\.org/(10\.\d{4,9}/\S+)", low):
            return Link("", "doi", 0, url=bare, doi=unquote(m.group(1)).rstrip("/."))
        if m := re.search(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", low):
            return Link("", "arxiv", 0, url=bare, arxiv=m.group(1))
        for prefix, folder in sorted(folders.items(), key=lambda kv: -len(kv[0])):
            if bare.startswith(prefix):
                rest = unquote(bare[len(prefix) :]).lstrip("/")
                base = Path(folder).expanduser()
                target = (base / rest).resolve()
                ok = target.is_file() and target.is_relative_to(base.resolve())
                return Link("", "intranet", 0, url=bare, path=str(target), anchor=anchor,
                            exists=ok)  # fmt: skip
        return Link("", "web", 0, url=bare, anchor=anchor)
    if scheme in ("mailto", "tel", "javascript", "data") or (scheme and len(scheme) > 1):
        return Link("", "other", 0, url=url)
    # a relative (or file:) path
    rel = unquote(parts.path if scheme == "file" else bare)
    if not rel:
        return Link("", "xref", 0, anchor=anchor)
    target = (doc_dir / rel).resolve() if not Path(rel).is_absolute() else Path(rel)
    if manuscript and target == (paper / manuscript).resolve():
        return Link("", "xref", 0, anchor=anchor, path=manuscript)
    try:
        shown = os.path.relpath(target, paper)
    except ValueError:
        shown = str(target)
    return Link("", "file", 0, path=shown, anchor=anchor, exists=target.is_file())


def rewrite(
    md: str,
    *,
    doc_dir: Path,
    paper: Path,
    manuscript: str | None = None,
    folders: dict[str, str] | None = None,
) -> Rewritten | None:
    """Links and source footnotes of a Markdown text turned into citations (None when there are
    none). The line count is preserved."""
    folders = folders or {}
    keys = _Keys()
    links: list[Link] = []
    entries: dict[str, str] = {}
    paper = paper.resolve()
    ids = heading_ids(md)
    lines = md.split("\n")

    # 1. footnote definitions (with indented continuation lines)
    notes: dict[str, tuple[str, list[int]]] = {}
    i = 0
    while i < len(lines):
        m = _NOTE_DEF.match(lines[i])
        if not m:
            i += 1
            continue
        text, idx = [m.group("text")], [i]
        j = i + 1
        while j < len(lines):
            if lines[j].startswith(("    ", "\t")) and lines[j].strip():
                text.append(lines[j].strip())
                idx.append(j)
                j += 1
            elif not lines[j].strip() and j + 1 < len(lines) and lines[j + 1].startswith("    "):
                idx.append(j)
                j += 1
            else:
                break
        notes[m.group("id")] = (" ".join(t.strip() for t in text), idx)
        i = j
    note_keys: dict[str, str] = {}
    for nid, (text, idx) in notes.items():
        if not is_source_note(text):
            continue
        key = keys.get(NOTE_PREFIX, " ".join(text.split()))
        note_keys[nid] = key
        for k in idx:
            lines[k] = ""
        if key not in entries:
            entries[key] = _note_entry(key, text, idx[0] + 1, doc_dir, paper, links)
    md = "\n".join(lines)

    def note_ref(m: re.Match) -> str:
        key = note_keys.get(m.group("id"))
        return f" [@{key}]" if key else m.group(0)

    md = _move_before_punct(_NOTE_REF.sub(note_ref, md))

    def inline_note(m: re.Match) -> str:
        text = m.group("text")
        if not is_source_note(text):
            return m.group(0)
        key = keys.get(NOTE_PREFIX, " ".join(text.split()))
        if key not in entries:
            entries[key] = _note_entry(key, text, _line_of(md, m.start()), doc_dir, paper, links)
        return f" [@{key}]" + "\n" * text.count("\n")

    md = _move_before_punct(_INLINE_NOTE.sub(inline_note, md))

    # 2. inline links [text](url)
    def inline(m: re.Match) -> str:
        text, url = m.group("text"), m.group("url")
        if text.startswith("@") or text.startswith("^"):
            return m.group(0)  # a citation or note reference, not a link
        link = classify_url(url, doc_dir, paper, manuscript, folders)
        link.line, link.text = _line_of(md, m.start()), " ".join(text.split())
        if link.kind == "xref":
            link.exists = not link.anchor or link.anchor in ids
            links.append(link)
            return text
        if link.kind == "other":
            return text
        target = link.url or link.path or url
        link.key = keys.get(LINK_PREFIX, target)
        links.append(link)
        entries.setdefault(link.key, _link_entry(link))
        marker = _marker(link.key, anchor_note(link.anchor) if link.kind != "web" else None)
        return f"{text} {marker}" if text.strip() else marker

    md = _INLINE.sub(inline, md)

    # 3. autolinks and bare addresses
    def plain(m: re.Match) -> str:
        url = re.sub(r"\\(.)", r"\1", m.group("url")).rstrip("\\")  # escaped plain text
        link = classify_url(url, doc_dir, paper, manuscript, folders)
        if link.kind in ("xref", "other"):
            return m.group(0)
        link.line, link.text = _line_of(md, m.start()), url
        link.key = keys.get(LINK_PREFIX, link.url or url)
        links.append(link)
        entries.setdefault(link.key, _link_entry(link))
        return _marker(link.key, None)

    md = _AUTOLINK.sub(plain, md)
    md = _BARE.sub(plain, md)
    if not entries and not links:
        return None
    return Rewritten(md, "\n".join(entries.values()), links)


def _move_before_punct(md: str) -> str:
    """`sentence.[@fn-x] Next` → `sentence [@fn-x]. Next`: the marker belongs to its sentence."""
    return re.sub(r"([.,;:!?])\s?( \[@(?:fn|lnk)-[0-9a-f]+\])", r"\2\1", md)


def _link_entry(link: Link) -> str:
    fields = {"title": link.text or link.url or link.path or link.key,
              "howpublished": link.kind}  # fmt: skip
    if link.doi:
        fields["doi"] = link.doi
    if link.arxiv:
        fields["eprint"] = link.arxiv
        fields["archiveprefix"] = "arXiv"
    body = ",\n".join(f"  {k} = {{{_bib(v)}}}" for k, v in fields.items())
    return f"@misc{{{link.key},\n{body}\n}}\n"


def _note_entry(
    key: str, text: str, line: int, doc_dir: Path, paper: Path, links: list[Link]
) -> str:
    """BibTeX for a source footnote; its URL, DOI or file name goes into the link inventory."""
    link = Link(key, "footnote", line, text=" ".join(text.split()))
    if m := _DOI.search(text):
        link.doi = m.group(1).rstrip(".")
    if m := _URL_IN.search(text):
        u = classify_url(m.group(0), doc_dir, paper, None, {})
        link.url = u.url
        link.doi = link.doi or u.doi
        link.arxiv = u.arxiv
    if not link.url and (m := _FILE_NAME.search(text)):
        name = m.group(0).strip()
        found = _find_file(paper, doc_dir, name)
        if found is not None:
            link.path, link.exists = os.path.relpath(found, paper), True
    links.append(link)
    fields = {"title": link.text[:200], "note": link.text, "howpublished": "footnote"}
    if link.doi:
        fields["doi"] = link.doi
    if link.arxiv:
        fields["eprint"] = link.arxiv
        fields["archiveprefix"] = "arXiv"
    if y := _YEAR.search(text):
        fields["year"] = y.group(0)
    body = ",\n".join(f"  {k} = {{{_bib(v)}}}" for k, v in fields.items())
    return f"@misc{{{key},\n{body}\n}}\n"


def _find_file(paper: Path, doc_dir: Path, name: str) -> Path | None:
    for base in (doc_dir, paper):
        p = (base / name).resolve()
        if p.is_file() and p.is_relative_to(paper):
            return p
    low = name.lower()
    for dirpath, dirnames, filenames in os.walk(paper):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for f in filenames:
            if f.lower() == low:
                return Path(dirpath) / f
    return None


def is_generated(key: str | None) -> bool:
    return bool(key) and bool(GENERATED.match(key))


# ---- attributions -------------------------------------------------------------------------
_WHO = (
    r"(?P<who>(?:the |el |la |los |las )?[A-ZÁÉÍÓÚÑ][\w'’.&-]*"
    r"(?:\s+(?:[A-ZÁÉÍÓÚÑ][\w'’.&-]*|of|de|del|la|and|y|for|para|the)){0,6})"
)
_ATTRIB = [
    re.compile(r"\b(?i:according to|as reported by|as stated by|citing)\s+" + _WHO),
    re.compile(r"\b(?i:seg[uú]n|de acuerdo con|conforme a)\s+"
               r"(?i:datos de(?:l)?\s+|el informe de(?:l)?\s+)?" + _WHO),
    # "Lucía Ferrer, the mayor of Valencia, said": the name, not the end of the appositive
    re.compile(r"^\W*" + _WHO + r",\s+[^,;:]{3,100},\s+(?:said|says|told|stated|states|"
               r"announced|warned|confirmed|added|dijo|afirm[oó]|declar[oó]|señal[oó])\b"),
    re.compile(_WHO + r",?\s+(?:said|says|reported|reports|stated|states|found|announced|estimated|"
               r"estimates|told|wrote|concluded|warned|confirmed)\b(?:\s+that)?"),
    re.compile(_WHO + r",?\s+(?:inform[oó]|señal[oó]|afirm[oó]|declar[oó]|indic[oó]|estim[oó]|"
               r"report[oó]|asegur[oó]|explic[oó]|advirti[oó])\s+que\b"),
]  # fmt: skip
# a source written in lower case ("according to the ministry's March report", "según el informe
# anual", "the council says"): tried after the capitalised forms above
_LOOSE_STOP = r"(?=\s*(?:[,;:()\[]|\.(?:\s|$)|$|\s(?:that|which|who|shows?|showed|que)\b))"
_ATTRIB_LOOSE = [
    re.compile(r"\b(?i:according to|as reported by|as stated by|citing)\s+"
               r"(?P<who>[\w'’][^,;:()\[\]]{1,80}?)" + _LOOSE_STOP),
    re.compile(r"\b(?i:seg[uú]n|de acuerdo con|conforme a)\s+"
               r"(?P<who>[\w'’][^,;:()\[\]]{1,80}?)" + _LOOSE_STOP),
    re.compile(r"(?P<who>\b(?i:the|el|la)\s+(?:[a-záéíóúñ'’]+\s+){0,3}[a-záéíóúñ'’]+),?\s+"
               r"(?:says|said|reported|reports|found|finds|shows|showed|estimated|estimates|"
               r"stated|states|concluded|concludes|warned|warns)\b"),
]  # fmt: skip
_NOT_WHO = re.compile(r"^(?:the|el|la|los|las|this|it|we|they|he|she|i|our|esta|este|it)$", re.I)


def attribution(text: str) -> str:
    """Who a statement is attributed to ("according to the INE" → "the INE"), or ""."""
    t = re.sub(r"\s*\[@[^\]]*\]", "", text or "")
    for rx in _ATTRIB:
        m = rx.search(t)
        if not m:
            continue
        who = m.group("who").strip(" ,.;:")
        who = re.sub(r"\s+(?:of|de|del|and|y|for|para|the)$", "", who)
        if who and not _NOT_WHO.match(who) and len(who) > 1:
            return who
    for rx in _ATTRIB_LOOSE:
        m = rx.search(t)
        if not m:
            continue
        who = " ".join(m.group("who").split()).strip(" ,.;:")
        if who and not _NOT_WHO.match(who) and len(who) > 2:
            return who
    return ""
