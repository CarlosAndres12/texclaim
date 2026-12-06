"""Find the manuscript's figures: LaTeX floats, Markdown images and diagram blocks, Word images.

Each figure keeps its label, number, caption, manuscript file and line, and its pictures (files or
inline code). Files are only read from inside the paper folder.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from texclaim.figures import Figure, FigureSource
from texclaim.parser.latex_graph import _INCLUDE, _candidates, _groups, section_path
from texclaim.parser.masking import mask_comments
from texclaim.parser.tex import LineIndex, match_group, skip_space
from texclaim.parser.text import collapse, latex_to_text

RASTER = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
KIND_BY_EXT = {**{e: "raster" for e in RASTER}, ".pdf": "pdf", ".eps": "eps", ".ps": "eps",
               ".svg": "svg", ".mmd": "mermaid", ".mermaid": "mermaid", ".dot": "dot",
               ".gv": "dot", ".tikz": "tikz", ".pgf": "tikz", ".tex": "tikz"}  # fmt: skip
GRAPHICS_EXTS = [".pdf", ".png", ".jpg", ".jpeg", ".eps", ".ps", ".svg", ".PDF", ".PNG", ".JPG"]

_FIG_ENV = re.compile(r"\\begin\{(figure\*?|wrapfigure|SCfigure)\}")
_SUB_ENV = re.compile(r"\\begin\{(subfigure|subfloat)\}")
_GRAPHICS = re.compile(r"\\(includegraphics|includesvg|includestandalone)\*?(?![A-Za-z])")
_TIKZ = re.compile(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", re.S)
_CAPTION = re.compile(r"\\(caption|subcaption|captionof|subcaptionbox)\*?(?![A-Za-z])")
_SUBFLOAT = re.compile(r"\\subfloat(?![A-Za-z])")
_LABEL = re.compile(r"\\label\s*\{([^}]*)\}")
_GPATH = re.compile(r"\\graphicspath\s*\{")
_DOCUMENT = re.compile(r"\\begin\{document\}")


def fid_for(label: str | None, seed: str) -> str:
    """`fig:acc` -> `acc`; no label -> a stable id from the figure's pictures."""
    if label:
        return re.sub(r"^fig(?:ure)?[:_-]", "", label.strip()) or label.strip()
    return "auto-" + hashlib.sha256(seed.encode()).hexdigest()[:10]


def inside(paper: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(paper.resolve())
        return True
    except ValueError:
        return False


def _arg(mask: str, i: int, open_ch: str = "{") -> tuple[str, int] | None:
    j = skip_space(mask, i)
    if j < len(mask) and mask[j] == open_ch:
        e = match_group(mask, j, open_ch)
        if e is not None:
            return mask[j + 1 : e - 1], e
    return None


def _cmd_args(mask: str, i: int) -> tuple[str | None, str | None, int]:
    """Optional [..] then {..} after a command ending at i: (optional, mandatory, end)."""
    opt = None
    got = _arg(mask, i, "[")
    if got:
        opt, i = got
    got = _arg(mask, i, "{")
    if got:
        return opt, got[0], got[1]
    return opt, None, i


def caption_text(raw: str) -> str:
    raw = _LABEL.sub("", raw)
    raw = re.sub(r"\\(?:[cC]ref|autoref|ref|eqref)\*?\{([^}]*)\}", r"\1", raw)
    return collapse(latex_to_text(raw))


def graphics_paths(texts: list[str]) -> list[str]:
    out: list[str] = []
    for t in texts:
        mask = mask_comments(t)
        for m in _GPATH.finditer(mask):
            e = match_group(mask, m.end() - 1, "{")
            if e is None:
                continue
            out += re.findall(r"\{([^{}]*)\}", mask[m.end() : e - 1])
    return out


def resolve_graphic(name: str, root_dir: Path, gpaths: list[str], paper: Path, svg: bool = False,
                    ) -> Path | None:  # fmt: skip
    name = name.strip().strip('"')
    exts = [".svg"] if svg else GRAPHICS_EXTS
    for base in ["", *gpaths]:
        p = root_dir / base / name
        cands = [p] if p.suffix and p.suffix.lower() in KIND_BY_EXT else []
        cands += [p.with_name(p.name + e) for e in exts]
        for c in cands:
            if c.is_file() and inside(paper, c):
                return c.resolve()
    return None


def preamble(paper: Path, root_rel: str, text: str | None = None) -> str:
    """The root file's preamble (between \\documentclass and \\begin{document})."""
    if text is None:
        try:
            text = (paper / root_rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    mask = mask_comments(text)
    m = _DOCUMENT.search(mask)
    return mask[: m.start()] if m else ""


# ---- LaTeX ------------------------------------------------------------------------------------
def latex_figures(paper: Path, parsed) -> list[Figure]:
    """Figures of a LaTeX manuscript in document order (numbered as LaTeX would)."""
    paper = paper.resolve()
    files = {f.path: f for f in parsed.files if f.kind == "tex" and f.text}
    root_dir = (paper / parsed.root).parent
    gpaths = graphics_paths([f.text for f in files.values()])
    figures: list[Figure] = []
    seen: set[str] = set()

    def rel(p: Path) -> str:
        return os.path.relpath(p, paper)

    def walk(path_rel: str) -> None:
        if path_rel in seen or path_rel not in files:
            return
        seen.add(path_rel)
        sf = files[path_rel]
        mask = mask_comments(sf.text)
        start = 0
        if path_rel == parsed.root and (d := _DOCUMENT.search(mask)):
            start = d.end()
        envs = []
        for m in _FIG_ENV.finditer(mask, start):
            env = m.group(1)
            end = mask.find(f"\\end{{{env}}}", m.end())
            if end < 0:
                continue
            envs.append((m.start(), end + len(env) + 6, m.end(), end))
        events: list[tuple[int, str, object]] = [
            (a, "fig", (a, b, ca, cb)) for a, b, ca, cb in envs
        ]
        for m in _INCLUDE.finditer(mask, start):
            if any(a <= m.start() < b for a, b, _, _ in envs):
                continue  # an \input inside a figure is the figure's code
            kind = m.group(1)
            if kind == "includeonly":
                continue
            got = _groups(mask, m.end(), 2 if kind in ("import", "subimport") else 1)
            if got is None:
                continue
            for c in _candidates(kind, got[0], root_dir, (paper / path_rel).parent):
                if c.is_file():
                    events.append((m.start(), "inc", rel(c.resolve())))
                    break
        lines = LineIndex(sf.text)
        for _off, ev, payload in sorted(events, key=lambda e: e[0]):
            if ev == "inc":
                walk(payload)  # type: ignore[arg-type]
                continue
            a, _b, ca, cb = payload  # type: ignore[misc]
            fig = _latex_figure(paper, sf, mask, ca, cb, root_dir, gpaths, lines.line(a))
            if fig.cap_span:
                fig.cap_line = lines.line(fig.cap_span[0])
            fig.section = section_path(sf, a)
            fig.number = str(len(figures) + 1)
            figures.append(fig)

    walk(parsed.root)
    _dedupe(figures)
    return figures


def _spans(mask: str, rx: re.Pattern, a: int, b: int) -> list[tuple[int, int]]:
    out = []
    for m in rx.finditer(mask, a, b):
        env = m.group(1)
        end = mask.find(f"\\end{{{env}}}", m.end(), b)
        if end >= 0:
            out.append((m.start(), end))
    return out


def _latex_figure(paper: Path, sf, mask: str, a: int, b: int, root_dir: Path,
                  gpaths: list[str], line: int) -> Figure:  # fmt: skip
    subs = _spans(mask, _SUB_ENV, a, b)

    def in_sub(i: int) -> bool:
        return any(s <= i < e for s, e in subs)

    main_cap, main_at, sub_caps, cap_span = "", -1, [], None
    for m in _CAPTION.finditer(mask, a, b):
        _opt, arg, _end = _cmd_args(mask, m.end())
        if arg is None:
            continue
        text = caption_text(arg)
        if m.group(1) in ("subcaption", "subcaptionbox") or in_sub(m.start()):
            sub_caps.append(text)
        else:
            main_cap, main_at = text, m.start()
            cap_span = (_end - len(arg) - 1, _end - 1)
    for m in _SUBFLOAT.finditer(mask, a, b):
        opt, _arg_, _e = _cmd_args(mask, m.end())
        if opt:
            sub_caps.append(caption_text(opt))
    labels = [(m.start(), m.group(1).strip()) for m in _LABEL.finditer(mask, a, b)]
    main_label = next((lab for at, lab in labels if at > main_at >= 0 and not in_sub(at)), None)
    if main_label is None:
        main_label = next((lab for at, lab in labels if not in_sub(at)), None)
    aliases = [lab for _at, lab in labels if lab != main_label]

    sources: list[FigureSource] = []
    covered: list[tuple[int, int]] = []
    for m in _TIKZ.finditer(mask, a, b):
        sources.append(FigureSource("tikz", code=sf.text[m.start() : m.end()], name="tikzpicture",
                                    base_dir=str(root_dir)))  # fmt: skip
        covered.append((m.start(), m.end()))
    for m in _GRAPHICS.finditer(mask, a, b):
        if any(s <= m.start() < e for s, e in covered):
            continue
        _opt, arg, _e = _cmd_args(mask, m.end())
        if not arg:
            continue
        cmd = m.group(1)
        if cmd == "includestandalone":
            p = _find_tex(paper, root_dir, arg)
            sources.append(_code_source(p, arg, root_dir))
            continue
        p = resolve_graphic(arg, root_dir, gpaths, paper, svg=cmd == "includesvg")
        if p is None:
            sources.append(FigureSource("missing", name=arg.strip()))
        else:
            sources.append(FigureSource(KIND_BY_EXT.get(p.suffix.lower(), "raster"), str(p),
                                        name=arg.strip()))  # fmt: skip
    for m in _INCLUDE.finditer(mask, a, b):
        if m.group(1) not in ("input", "include", "subimport", "import"):
            continue
        got = _groups(mask, m.end(), 2 if m.group(1) in ("import", "subimport") else 1)
        if got is None:
            continue
        name = "/".join(got[0])
        p = _find_tex(paper, root_dir, name, cur=(paper / sf.path).parent)
        src = _code_source(p, name, root_dir)
        if src.kind != "missing" and not re.search(
            r"\\begin\{(tikzpicture|axis)\}", src.code or ""
        ):
            continue  # an \input that is not a picture
        sources.append(src)
    seed = sf.path + "\0" + "\0".join(s.name + (s.code or "") for s in sources)
    return Figure(
        fid=fid_for(main_label, seed), label=main_label, number="", caption=main_cap,
        file_path=sf.path, line=line, sources=sources, aliases=aliases, sub_captions=sub_caps,
        cap_span=cap_span,
    )  # fmt: skip


def _find_tex(paper: Path, root_dir: Path, name: str, cur: Path | None = None) -> Path | None:
    name = name.strip()
    for base in [root_dir, *([cur] if cur else [])]:
        p = base / name
        for c in [p, p.with_name(p.name + ".tex"), p.with_name(p.name + ".tikz")]:
            if c.is_file() and inside(paper, c):
                return c.resolve()
    return None


def _code_source(p: Path | None, name: str, root_dir: Path) -> FigureSource:
    if p is None:
        return FigureSource("missing", name=name)
    try:
        code = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return FigureSource("missing", name=name)
    return FigureSource("tikz", str(p), code=code, name=name, base_dir=str(root_dir))


def _dedupe(figures: list[Figure]) -> None:
    seen: dict[str, int] = {}
    for f in figures:
        n = seen.get(f.fid, 0)
        seen[f.fid] = n + 1
        if n:
            f.fid = f"{f.fid}-{n + 1}"


# ---- Markdown (and Word, converted to Markdown) -------------------------------------------------
_MD_IMG = re.compile(
    r"!\[(?P<cap>(?:[^\[\]]|\[[^\]]*\])*)\]\((?P<path><[^>]+>|[^)\s]+)(?:\s+\"[^\"]*\")?\)"
    r"(?:\{(?P<attrs>[^}]*)\})?"
)
_FENCE = re.compile(r"^\s{0,3}(?P<fence>`{3,}|~{3,})\s*(?P<info>.*?)\s*$")
_CAPTION_LINE = re.compile(
    r"^\s*(?:\*\*|\*|_)?(?:Figure|Figura|Fig\.)\s*(\d+)\s*[:.]\s*(.+)$", re.I
)
DIAGRAMS = {"mermaid": "mermaid", "dot": "dot", "graphviz": "dot"}


def parse_attrs(s: str) -> tuple[str | None, list[str], dict[str, str]]:
    ident, classes, kv = None, [], {}
    for m in re.finditer(r'([\w-]+)="([^"]*)"|([\w-]+)=(\S+)|#([\w:.\-]+)|\.([\w-]+)', s or ""):
        if m.group(1):
            kv[m.group(1)] = m.group(2)
        elif m.group(3):
            kv[m.group(3)] = m.group(4)
        elif m.group(5):
            ident = m.group(5)
        else:
            classes.append(m.group(6))
    return ident, classes, kv


def _md_caption(text: str) -> str:
    text = re.sub(r"\[@[^\]]*\]", "", text)
    text = re.sub(r"[*_`]+", "", text)
    return collapse(text)


def markdown_figures(md: str, rel: str, base_dir: Path, paper: Path,
                     paragraphs: bool = False) -> list[Figure]:  # fmt: skip
    """Images alone in their paragraph (pandoc figures) and ```mermaid / ```dot blocks."""
    lines = md.split("\n")
    figures: list[Figure] = []
    para_of = _paragraph_numbers(lines) if paragraphs else None
    i = 0
    while i < len(lines):
        line = lines[i]
        fm = _FENCE.match(line)
        if fm:
            fence, info = fm.group("fence"), fm.group("info")
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith(fence):
                j += 1
            ident, classes, kv = parse_attrs(info[1:-1] if info.startswith("{") else "")
            lang = (classes[0] if classes else info.split()[0] if info else "").lower()
            if lang in DIAGRAMS:
                code = "\n".join(lines[i + 1 : j])
                cap = kv.get("caption", "")
                number = ""
                k = j + 1
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if not cap and k < len(lines) and (cm := _CAPTION_LINE.match(lines[k])):
                    number, cap = cm.group(1), cm.group(2)
                where = para_of[i] if para_of else i + 1
                src = FigureSource(DIAGRAMS[lang], code=code, name=f"```{lang}",
                                   base_dir=str(base_dir))  # fmt: skip
                figures.append(Figure(fid_for(ident, rel + "\0" + code), ident, number,
                                      _md_caption(cap), rel, where, [src]))  # fmt: skip
            i = j + 1
            continue
        stripped = line.strip()
        m = _MD_IMG.fullmatch(stripped) if stripped.startswith("![") else None
        alone = (
            m is not None
            and (i == 0 or not lines[i - 1].strip())
            and (i + 1 >= len(lines) or not lines[i + 1].strip())
        )
        if m and alone:
            ident, _classes, _kv = parse_attrs(m.group("attrs") or "")
            name = m.group("path").strip("<>")
            p = (base_dir / name) if not re.match(r"^[a-z]+://", name) else None
            if p is not None and p.is_file() and inside(paper, p):
                src = FigureSource(KIND_BY_EXT.get(p.suffix.lower(), "raster"), str(p.resolve()),
                                   name=name)  # fmt: skip
            else:
                src = FigureSource("missing", name=name)
            where = para_of[i] if para_of else i + 1
            figures.append(Figure(fid_for(ident, rel + "\0" + name), ident, "",
                                  _md_caption(m.group("cap")), rel, where, [src]))  # fmt: skip
        i += 1
    for n, f in enumerate(figures, start=1):
        f.number = f.number or str(n)
    _dedupe(figures)
    return figures


def _paragraph_numbers(lines: list[str]) -> list[int]:
    """1-based paragraph number of each line (front matter excluded), as for Word documents."""
    out, n, blank = [], 0, True
    front = 0
    if lines and lines[0].strip() == "---":
        end = next((k for k in range(1, len(lines)) if lines[k].strip() in ("---", "...")), 0)
        front = end + 1 if end else 0
    for k, line in enumerate(lines):
        if k < front:
            out.append(1)
            continue
        if line.strip():
            if blank:
                n += 1
            blank = False
        else:
            blank = True
        out.append(max(n, 1))
    return out
