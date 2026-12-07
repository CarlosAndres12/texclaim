"""Input formats: LaTeX (native); Markdown, Word, ODT, RTF, EPUB, HTML, plain text and PDF
(converted to Markdown, then to a shadow LaTeX tree).

Every other format becomes Markdown first (pandoc for Word/ODT/RTF/EPUB, the standard library for
HTML and text, pypdf for PDF), then pandoc writes `.texclaim/shadow/main.tex` (plus a generated
.bib when needed), which the LaTeX parser reads unchanged. Claim locations are then mapped back to
the original file: a line number for Markdown and text, a paragraph number for Word, ODT, RTF,
EPUB and HTML, a page number for PDF.
"""

from __future__ import annotations

import bisect
import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from texclaim import paths
from texclaim.config import ConfigError
from texclaim.formats.refs import convert_reference_list, fold
from texclaim.models import SourceFile

MD_EXT = {".md", ".markdown", ".mdown", ".mkd"}
DOCX_EXT = {".docx"}
ODT_EXT = {".odt"}
RTF_EXT = {".rtf"}
EPUB_EXT = {".epub"}
HTML_EXT = {".html", ".htm", ".xhtml"}
TXT_EXT = {".txt"}
PDF_EXT = {".pdf"}
# kind by extension, in the order a folder is searched (PDF only with --main: a folder's PDFs
# are usually the cited works)
KINDS = {"markdown": MD_EXT, "docx": DOCX_EXT, "odt": ODT_EXT, "rtf": RTF_EXT,
         "epub": EPUB_EXT, "html": HTML_EXT, "txt": TXT_EXT, "pdf": PDF_EXT}  # fmt: skip
KIND_NAMES = {"markdown": "Markdown", "docx": "Word", "odt": "OpenDocument", "rtf": "RTF",
              "epub": "EPUB", "html": "HTML", "txt": "text", "pdf": "PDF"}  # fmt: skip
PANDOC_READERS = {"odt": "odt", "rtf": "rtf", "epub": "epub"}
MANUSCRIPT_EXT = set().union(*KINDS.values())
SKIP_NAMES = {"readme", "changelog", "license", "contributing", "notes", "todo", "requirements",
              "copying", "authors", "robots", "install", "history"}  # fmt: skip
PREFERRED = {"main", "paper", "manuscript", "article", "draft", "articulo", "artículo"}
SHADOW = "shadow"
LINKS_BIB = "links.bib"  # generated entries for links and source footnotes (PLAN_V4 §6.4)

TEMPLATE = r"""\documentclass{article}
\begin{document}
$if(abstract)$
\section*{Abstract}
$abstract$

$endif$
$body$
%%TEXCLAIM-BIB: $for(bibliography)$$bibliography$;$endfor$
\end{document}
"""


@dataclass
class Located:
    """Original-document positions: one entry per line (Markdown) or paragraph (Word)."""

    starts: list[int] = field(default_factory=list)  # offsets into `flat`
    flat: str = ""

    @classmethod
    def build(cls, units: list[str]) -> Located:
        loc = cls()
        parts = []
        pos = 0
        for u in units:
            n = norm(u)
            loc.starts.append(pos)
            parts.append(n)
            pos += len(n)
        loc.flat = "".join(parts)
        return loc

    def find(self, text: str, from_end: bool = False) -> int | None:
        """1-based unit number containing `text` (its start, or its end if from_end)."""
        n = norm(text)
        if not n:
            return None
        for size in (80, 50, 30, 18):
            if len(n) < size and size != 18:
                continue
            probe = n[-size:] if from_end else n[:size]
            i = self.flat.find(probe)
            if i >= 0:
                if from_end:
                    i += len(probe) - 1
                return bisect.bisect_right(self.starts, i)
        return None


_CITE_TOKENS = re.compile(r"\[[^\]]*@[^\]]*\]|@[\w:.\-]+|\[\d+(?:[-\u2013,\s]+\d+)*\]")


def norm(s: str) -> str:
    s = _CITE_TOKENS.sub(" ", s)
    return re.sub(r"[^a-z0-9]", "", fold(s))


@dataclass
class Prepared:
    kind: str  # latex | markdown | docx | odt | rtf | epub | html | txt | pdf
    original: str | None = None  # path of the original document, relative to the paper folder
    main: str | None = None  # LaTeX root to parse, relative to the paper folder
    located: Located | None = None
    shadow_lines: list[str] = field(default_factory=list)
    original_file: SourceFile | None = None
    unit_label: str = "line"  # line | paragraph
    numeric_refs: bool = False  # citations came from a numbered/author-year reference list
    md_text: str | None = None  # the Markdown read (Word: converted), for the figure inventory
    md_base: str | None = None  # folder its image paths are relative to
    has_bibliography: bool = False  # a .bib, a reference list or embedded references
    units: list[str] = field(default_factory=list)  # the document's lines/paragraphs/pages
    meta: dict = field(default_factory=dict)  # HTML: title, byline, date, article; PDF: pages
    notices: list[str] = field(default_factory=list)  # e.g. two-column PDF pages
    # links and source footnotes turned into citations (non-academic profiles, PLAN_V4 §6.4)
    links: list = field(default_factory=list)  # texclaim.formats.citations.Link
    cite_links: bool = False  # whether the conversion turned links into citations
    # multi-document projects (phase 30): kind "multi" holds one Prepared per document
    docs: list = field(default_factory=list)
    document: str = ""  # the document this Prepared converted, in a multi-document project


def _candidates(paper: Path, exts: set[str], exclude: tuple[Path, ...] = ()) -> list[Path]:
    from texclaim.parser.root_finder import SKIP_DIRS

    found = []
    for dirpath, dirnames, filenames in os.walk(paper):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS and not d.startswith(".") and d != "sources_export"
        )  # fmt: skip
        for f in sorted(filenames):
            p = Path(dirpath) / f
            if p.suffix.lower() in exts and not f.startswith(("~$", ".", "texclaim_report")):
                rp = p.resolve()
                if (
                    p.stem.lower() not in SKIP_NAMES
                    and rp not in exclude
                    and not any(rp.is_relative_to(d) for d in exclude if d.is_dir())
                ):  # an attached folder of documents is never the manuscript
                    found.append(p)
    return found


def _pick(paper: Path, files: list[Path], what: str) -> Path | None:
    if not files:
        return None
    if len(files) == 1:
        return files[0]
    top = [f for f in files if f.parent == paper] or files
    pref = [f for f in top if f.stem.lower() in PREFERRED]
    if len(pref) == 1:
        return pref[0]
    if len(top) == 1:
        return top[0]
    names = ", ".join(str(f.relative_to(paper)) for f in top)
    raise ConfigError(
        f"several candidate {what} files, pass --main (or --all to check them all): {names}"
    )


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    for kind, exts in KINDS.items():
        if ext in exts:
            return kind
    return "latex"


def detect(
    paper: Path, main: str | None, exclude: tuple[str, ...] | list[str] = ()
) -> tuple[str, Path | None]:
    """(kind, manuscript file). `exclude`: files that are not the manuscript (the reference
    document of `check --against`)."""
    paper = paper.resolve()
    skip = tuple((paper / e).resolve() for e in exclude if e)
    if main:
        from texclaim.formats.fetch import archived_main, is_url

        if is_url(main):  # a page fetched earlier (texclaim.formats.fetch.materialize)
            have = archived_main(paper, main)
            if have is None:
                raise ConfigError(f"the page {main} has not been fetched yet; run a check")
            main = have
        p = Path(main)
        p = p if p.is_absolute() else paper / p
        kind = kind_of(p)
        return (kind, p) if kind != "latex" else ("latex", None)
    from texclaim.parser.root_finder import tex_files

    if tex_files(paper):
        return "latex", None
    for kind, exts in KINDS.items():
        if kind == "pdf":
            continue
        if doc := _pick(paper, _candidates(paper, exts, skip), KIND_NAMES[kind]):
            return kind, doc
    return "latex", None  # find_root reports "no root .tex file"


def pandoc_bin() -> str:
    exe = shutil.which("pandoc")
    if not exe:
        raise ConfigError(
            "pandoc is required for Markdown, Word, ODT, RTF, EPUB, HTML, text and PDF "
            "manuscripts; install it from pandoc.org"
        )
    return exe


def _run(args: list[str], stdin: str | None = None, cwd: Path | None = None) -> str:
    try:
        r = subprocess.run(
            [pandoc_bin(), *args],
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=cwd,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise ConfigError("pandoc timed out") from e
    if r.returncode != 0:
        raise ConfigError(f"pandoc failed: {r.stderr.strip()[:500]}")
    return r.stdout


_FRONT = re.compile(r"\A---\s*\n.*?\n(?:---|\.\.\.)\s*\n", re.S)


def docx_to_markdown(path: Path, media: Path | None = None) -> str:
    """Word to Markdown; with `media`, its images are written there (figure checks)."""
    extra = [f"--extract-media={media}"] if media else []
    md = _run([str(path), "-f", "docx+citations", "-t", "markdown", "-s", "--wrap=none",
               "--track-changes=accept", *extra])  # fmt: skip
    # Literal citations typed in Word come back escaped: \[@key\], \@key
    return re.sub(r"\\([\[\]@])", r"\1", md)


def pandoc_to_markdown(path: Path, reader: str, media: Path | None = None) -> str:
    """ODT, RTF or EPUB to Markdown."""
    extra = [f"--extract-media={media}"] if media else []
    md = _run([str(path), "-f", reader, "-t", "markdown", "-s", "--wrap=none", *extra])
    return re.sub(r"\\([\[\]@])", r"\1", md)


def _paragraphs(md: str) -> list[str]:
    """Paragraph blocks of a Markdown text (front matter dropped), one entry per block."""
    md = _FRONT.sub("", md)
    return [b for b in re.split(r"\n[ \t]*\n", md) if b.strip()]


_H1 = re.compile(r"^#(?!#)\s+\S", re.M)
_H2 = re.compile(r"^##(?!#)\s+\S", re.M)


def _title_shift(md: str) -> list[str]:
    """One level-1 heading used as the title above level-2 sections (typical of Word files)."""
    body = _FRONT.sub("", md)
    body = re.sub(r"^```.*?^```", "", body, flags=re.S | re.M)
    if len(_H1.findall(body)) == 1 and _H2.search(body):
        return ["--shift-heading-level-by=-1"]
    return []


def prepare(
    paper: Path,
    main: str | None,
    *,
    cite_links: bool = False,
    exclude: tuple[str, ...] | list[str] = (),
    folders: dict[str, str] | None = None,
    shadow_name: str | None = None,
) -> Prepared:
    """The manuscript converted to a shadow LaTeX tree. `cite_links` (non-academic profiles
    only): links and source footnotes become citations (texclaim.formats.citations).
    `shadow_name`: a subfolder of the shadow tree (one per document of a multi-document
    project)."""
    paper = paper.resolve()
    kind, doc = detect(paper, main, exclude)
    if kind == "latex" or doc is None:
        return Prepared("latex", main=main)
    if not doc.is_file():
        raise ConfigError(f"main file not found: {doc}")
    shadow = paths.paper_state_dir(paper) / SHADOW
    if shadow_name:
        shadow = shadow / "docs" / shadow_name
    shadow.mkdir(parents=True, exist_ok=True)
    raw = doc.read_bytes()
    rel = os.path.relpath(doc, paper)
    meta: dict = {}
    notices: list[str] = []
    units: list[str] | None = None
    if kind == "docx":
        md = docx_to_markdown(doc, shadow)
        label = "paragraph"
    elif kind in PANDOC_READERS:
        md = pandoc_to_markdown(doc, PANDOC_READERS[kind], shadow)
        label = "paragraph"
    elif kind == "html":
        from texclaim.formats.fetch import fetched_file
        from texclaim.formats.html import html_to_markdown

        conv = html_to_markdown(_decode(raw), doc.parent, links=cite_links)
        md, units, meta = conv.markdown, conv.units, conv.meta
        if src := fetched_file(paper, rel):
            meta.update(url=src["url"], fetched_at=src.get("fetched_at"), article=True)
        label = "paragraph"
    elif kind == "txt":
        from texclaim.formats.text import txt_to_markdown

        text = _decode(raw).replace("\r\n", "\n").replace("\r", "\n")
        md = txt_to_markdown(text)
        units = text.split("\n")
        label = "line"
    elif kind == "pdf":
        from texclaim.formats.pdf import pdf_to_markdown

        pm = pdf_to_markdown(doc)
        md, units, label = pm.markdown, pm.pages, "page"
        meta = {"pages": pm.n_pages, "two_column": pm.two_column}
        if pm.two_column:
            shown = ", ".join(str(p) for p in pm.two_column[:10])
            notices.append(f"{len(pm.two_column)} page(s) of the PDF look like two columns "
                           f"(page {shown}); their reading order is best effort")  # fmt: skip
    else:
        md = raw.decode("utf-8-sig", errors="replace")
        label = "line"

    bib_paths: list[str] = []
    converted = convert_reference_list(md)
    if converted is not None:
        md, bibtex = converted  # line count is preserved
        (shadow / "references-list.bib").write_text(bibtex, encoding="utf-8")
        bib_paths.append("references-list.bib")
    links: list = []
    links_bib = shadow / LINKS_BIB
    links_bib.unlink(missing_ok=True)
    if cite_links:
        from texclaim.formats.citations import rewrite

        front = _FRONT.match(md)
        head = front.group(0) if front else ""
        rw = rewrite(md[len(head) :], doc_dir=doc.parent, paper=paper, manuscript=rel,
                     folders=folders)  # fmt: skip
        if rw is not None:
            n_head = head.count("\n")
            for link in rw.links:
                link.line += n_head
            md, links = head + rw.markdown, rw.links
            if rw.bibtex.strip():
                links_bib.write_text(rw.bibtex, encoding="utf-8")
    if units is None:
        units = md.splitlines() if label == "line" else _paragraphs(md)

    shift = _title_shift(md)
    template = shadow / "template.latex"
    from texclaim.text_utils import detect_language

    abstract_title = "Resumen" if detect_language(_FRONT.sub("", md)[:4000]) == "es" else "Abstract"
    template.write_text(TEMPLATE.replace("Abstract", abstract_title), encoding="utf-8")
    latex = _run(["-f", "markdown", "-t", "latex", "--biblatex", "--wrap=preserve",
                  "--template", str(template), *shift], stdin=md, cwd=doc.parent)  # fmt: skip
    embedded = _run(["-f", "markdown", "-s", "-t", "bibtex"], stdin=md, cwd=doc.parent)
    if embedded.strip():
        (shadow / "embedded.bib").write_text(embedded, encoding="utf-8")
        bib_paths.append("embedded.bib")

    m = re.search(r"%%TEXCLAIM-BIB: (.*)", latex)
    declared = [b for b in (m.group(1).split(";") if m else []) if b.strip()]
    for b in declared:
        p = (doc.parent / b.strip()).resolve()
        if p.is_file():
            bib_paths.append(os.path.relpath(p, shadow))
    if not declared and converted is None and not embedded.strip():
        for p in sorted(paper.glob("*.bib")) + sorted(doc.parent.glob("*.bib")):
            r = os.path.relpath(p.resolve(), shadow)
            if r not in bib_paths:
                bib_paths.append(r)
    has_bib = bool(bib_paths)  # generated link entries do not make the document academic
    if links_bib.exists():
        bib_paths.append(LINKS_BIB)
    bib_lines = "".join(f"\\addbibresource{{{b}}}\n" for b in bib_paths)
    latex = re.sub(r"%%TEXCLAIM-BIB: .*\n", lambda _m: bib_lines, latex)
    (shadow / "main.tex").write_text(latex, encoding="utf-8")

    located = Located.build(units)
    if links and label != "line":  # Markdown lines → the document's paragraphs or pages
        md_lines = md.split("\n")
        for link in links:
            text = md_lines[link.line - 1] if 0 < link.line <= len(md_lines) else ""
            link.line = located.find(text) or 0
    if links:
        import json

        (shadow / "links.json").write_text(
            json.dumps([x.to_json() for x in links], indent=1, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return Prepared(
        kind=kind,
        original=rel,
        main=os.path.relpath(shadow / "main.tex", paper),
        located=located,
        shadow_lines=latex.splitlines(),
        original_file=SourceFile(rel, kind, hashlib.sha256(raw).hexdigest(), len(raw)),
        unit_label=label,
        numeric_refs=converted is not None,
        md_text=md,
        md_base=str(doc.parent),
        has_bibliography=has_bib,
        units=_shown(units, label),
        meta=meta,
        notices=notices,
        links=links,
        cite_links=cite_links,
    )


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _shown(units: list[str], label: str) -> list[str]:
    """What the document view shows for each location unit (headings without their #)."""
    if label == "line":
        return units
    return [re.sub(r"^#{1,6}\s+", "", u) for u in units]


def parse(paper: Path, settings, *, write_profile: bool = True):
    """(Prepared, ParseResult, profile): the manuscript converted and parsed with the project's
    profile (decided once and stored, texclaim.profiles). Every reader of the manuscript (check,
    stale marker, outline) goes through here, so they all split sentences the same way. Outside
    the academic profile, links and source footnotes become citations (PLAN_V4 §6.4)."""
    from texclaim import documents, profiles
    from texclaim.parser import parse_manuscript

    against = getattr(settings, "against", None)
    exclude = [against] if against and not re.match(r"^https?://", against, re.I) else []
    corpus = getattr(settings, "corpus", None)
    for f in getattr(corpus, "folders", None) or []:  # folders of documents (phase 27)
        exclude.append(f.path)
    links_cfg = getattr(settings, "links", None)
    folders = dict(getattr(links_cfg, "folders", None) or {})
    docs = documents.resolve(paper, settings) if hasattr(settings, "documents") else None
    if docs:  # several manuscripts in one project (phase 30)
        return parse_multi(paper, settings, docs, exclude, folders, write_profile)
    main = settings.main or (
        documents.single_main(paper, settings) if hasattr(settings, "documents") else None
    )
    known = profiles.peek(paper, settings.profile)
    cite = known is not None and not profiles.is_academic(known)
    fmt = prepare(paper, main, cite_links=cite, exclude=exclude, folders=folders)
    profile = profiles.resolve(paper, settings.profile, fmt, write=write_profile,
                               against=against)  # fmt: skip
    if not profiles.is_academic(profile) and not cite and fmt.kind != "latex":
        fmt = prepare(paper, main, cite_links=True, exclude=exclude, folders=folders)
    parsed = parse_manuscript(
        paper, fmt.main, settings.extra_cite_commands, internal=True,
        profile=None if profiles.is_academic(profile) else profile,
    )  # fmt: skip
    if profile == "news":
        news_roles(parsed.claims)
    return fmt, parsed, profile


def parse_multi(paper: Path, settings, docs: list[str], exclude, folders, write_profile):
    """(Prepared of kind "multi", the merged ParseResult, profile) for a multi-document project:
    every document converted (its own shadow folder) and parsed as a manuscript, its claims
    pointed at the original document and tagged with it, then joined in document order. One
    profile for the project, decided from the first academic-looking document (LaTeX, a
    bibliography), else the first document."""
    from texclaim import documents, profiles
    from texclaim.parser import ParseResult, parse_manuscript

    against = getattr(settings, "against", None)
    known = profiles.peek(paper, settings.profile)
    cite = known is not None and not profiles.is_academic(known)

    def convert(d: str, links: bool) -> Prepared:
        f = prepare(paper, d, cite_links=links, exclude=exclude, folders=folders,
                    shadow_name=documents.slug(d))  # fmt: skip
        f.document = d
        if f.kind == "latex":
            f.original = d
        return f

    preps = [convert(d, cite) for d in docs]
    lead = next((f for f in preps if f.kind == "latex" or f.has_bibliography), preps[0])
    profile = profiles.resolve(paper, settings.profile, lead, write=write_profile,
                               against=against)  # fmt: skip
    academic = profiles.is_academic(profile)
    if not academic and not cite:
        preps = [convert(f.document, True) if f.kind != "latex" else f for f in preps]
    merged = ParseResult(root=preps[0].main or docs[0], files=[], claims=[], diagnostics=[],
                         bib_resources=[])  # fmt: skip
    seen_files: set[str] = set()
    for f in preps:
        pr = parse_manuscript(paper, f.main, settings.extra_cite_commands, internal=True,
                              profile=None if academic else profile)  # fmt: skip
        if profile == "news":
            news_roles(pr.claims)
        remap(f, pr)
        for c in pr.claims:
            c.document = f.document
        merged.claims.extend(pr.claims)
        merged.diagnostics.extend(pr.diagnostics)
        merged.bib_resources.extend(pr.bib_resources)
        merged.bib_sets.append((pr.root, list(pr.bib_resources)))
        merged.nocite_keys.extend(pr.nocite_keys)
        merged.includeonly = merged.includeonly or pr.includeonly
        for sf in pr.files:
            if sf.path not in seen_files:
                seen_files.add(sf.path)
                merged.files.append(sf)
    multi = Prepared(
        kind="multi",
        has_bibliography=any(f.has_bibliography for f in preps),
        notices=[f"{f.document}: {n}" for f in preps for n in f.notices],
        links=[x for f in preps for x in f.links],
        cite_links=any(f.cite_links for f in preps),
        docs=preps,
        unit_label="line",
    )
    return multi, merged, profile


def news_roles(claims) -> None:
    """News: the lede (first body paragraph) is part of the summary, with the headline and the
    standfirst; the closing paragraph is the conclusion."""
    body = [c for c in claims if not c.role and c.unit_kind in ("sentence", "item")]
    if not body:
        return
    body.sort(key=lambda c: (c.file_path, c.char_start))
    first, last = body[0].para_norm, body[-1].para_norm
    for c in body:
        if c.para_norm == first:
            c.role = "abstract"
        elif c.para_norm == last:
            c.role = "conclusion"


def remap(prep: Prepared, parsed) -> None:
    """Point claims and diagnostics of a converted manuscript at the original document (a
    multi-document project's documents were pointed when they were parsed)."""
    if prep.kind in ("latex", "multi") or prep.located is None:
        return
    loc = prep.located
    last = 1
    numeric = prep.numeric_refs
    for c in sorted(parsed.claims, key=lambda c: c.char_start):
        # Reports show the claim in the manuscript's own syntax, not the shadow LaTeX
        c.raw_latex = numeric_markers(c.text_norm) if numeric else c.text_norm
        start = loc.find(c.text_norm) or last
        end = loc.find(c.text_norm, from_end=True)
        c.file_path = prep.original
        c.line_start = start
        c.line_end = end if end and end >= start else start
        last = start
    for d in parsed.diagnostics:
        if d.file and d.file == prep.main:
            text = (
                prep.shadow_lines[d.line - 1] if d.line and d.line <= len(prep.shadow_lines) else ""
            )
            d.file = prep.original
            d.line = loc.find(_strip_latex(text)) if text else None
    if prep.original_file is not None:
        parsed.files.append(prep.original_file)


def numeric_markers(text: str) -> str:
    """[@ref3; @ref4] -> [3, 4] for manuscripts that cite a numbered reference list."""

    def repl(m: re.Match) -> str:
        keys = re.findall(r"@ref(\d+)", m.group(0))
        return "[" + ", ".join(keys) + "]" if keys else m.group(0)

    return re.sub(r"\[(?:@ref\d+(?:;\s*)?)+\]", repl, text)


def _strip_latex(s: str) -> str:
    return re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])*|[{}]", " ", s)
