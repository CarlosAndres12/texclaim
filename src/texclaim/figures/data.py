"""Text that comes with a figure: pgfplots data, TikZ node labels, SVG text, diagram code, PDF text.

Sent with the image so that values are read from the data where possible, not estimated from
pixels. Files are read only from inside the paper folder, and every piece is capped in length.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from texclaim.figures import Figure, FigureSource
from texclaim.figures.inventory import inside
from texclaim.parser.tex import match_group

MAX_PART = 4000
MAX_TOTAL = 8000

_ADDPLOT = re.compile(r"\\addplot3?\+?")
_LEGEND = re.compile(r"\\addlegendentry\s*\{([^}]*)\}")
_AXIS_OPT = re.compile(
    r"\b(xlabel|ylabel|zlabel|title|symbolic x coords|symbolic y coords|xticklabels|yticklabels"
    r"|legend entries|xmin|xmax|ymin|ymax)\s*=\s*(\{(?:[^{}]|\{[^{}]*\})*\}|[^,\]\n]+)"
)
_NODE = re.compile(r"\\node\b((?:[^;{}]|\{(?:[^{}]|\{[^{}]*\})*\})*);")
_DRAW = re.compile(r"\\(?:draw|path)\s*\[([^\]]*)\]([^;]*);")
_SVG_TEXT = re.compile(r"<(text|title)\b[^>]*>(.*?)</\1>", re.S | re.I)


def _clip(s: str, n: int = MAX_PART) -> str:
    s = s.strip()
    return s if len(s) <= n else s[:n] + " …"


def _strip_braces(s: str) -> str:
    s = s.strip()
    return s[1:-1].strip() if s.startswith("{") and s.endswith("}") else s


def _read_inside(base: Path, name: str, paper: Path) -> str | None:
    p = (base / name.strip()).resolve()
    if not p.is_file() or not inside(paper, p) or p.stat().st_size > 2_000_000:
        return None
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def pgfplots_data(code: str, base_dir: Path, paper: Path) -> str:
    """Axis labels, legends and each plot's coordinates or table (inline or from a file)."""
    out: list[str] = []
    for m in _AXIS_OPT.finditer(code):
        out.append(f"{m.group(1)}: {_strip_braces(m.group(2))}")
    series = 0
    for m in _ADDPLOT.finditer(code):
        i = m.end()
        opt = ""
        j = i
        while j < len(code) and code[j] in " \t\n":
            j += 1
        if j < len(code) and code[j] == "[":
            e = match_group(code, j, "[")
            if e:
                opt, j = code[j + 1 : e - 1], e
        rest = code[j : j + 200]
        series += 1
        head = f"series {series}" + (f" [{opt.strip()}]" if opt.strip() else "")
        cm = re.match(r"\s*coordinates\s*\{", rest)
        tm = re.match(r"\s*table\s*(\[[^\]]*\])?\s*\{", rest)
        if cm:
            k = j + cm.end() - 1
            e = match_group(code, k, "{")
            if e:
                pts = " ".join(code[k + 1 : e - 1].split())
                out.append(f"{head}: coordinates {pts}")
        elif tm:
            k = j + tm.end() - 1
            e = match_group(code, k, "{")
            if e:
                arg = code[k + 1 : e - 1]
                if "\n" in arg.strip() or "\\\\" in arg:
                    out.append(f"{head}: table {(tm.group(1) or '')}\n{arg.strip()}")
                else:
                    text = _read_inside(base_dir, arg, paper)
                    shown = _clip(text, 2000) if text else "(file not found)"
                    out.append(f"{head}: table {(tm.group(1) or '')} from {arg.strip()}\n{shown}")
        else:
            out.append(f"{head}: {' '.join(rest.split())[:120]}")
    out += [f"legend entry: {x.strip()}" for x in _LEGEND.findall(code)]
    return "\n".join(out)


def tikz_labels(code: str) -> str:
    """Node texts and arrows of a TikZ diagram ("Encoder -> Decoder")."""
    names: dict[str, str] = {}
    texts: list[str] = []
    for m in _NODE.finditer(code):
        body = m.group(1)
        brace = body.rfind("{")
        if brace < 0:
            continue
        t = " ".join(re.sub(r"\\[A-Za-z]+\*?|[{}$]", " ", body[brace:]).split())
        if not t:
            continue
        texts.append(t)
        head = re.sub(r"\[[^\]]*\]", "", body[:brace])
        if nm := re.search(r"\(([\w.\-]+)\)", head):
            names[nm.group(1)] = t
    arrows = []
    for m in _DRAW.finditer(code):
        if "->" not in m.group(1) and "<-" not in m.group(1):
            continue
        ends = [names.get(n.strip().split(".")[0], n.strip()) for n in
                re.findall(r"\(([\w.\- ]+)\)", m.group(2))]  # fmt: skip
        if len(ends) >= 2:
            sep = " <- " if "<-" in m.group(1) and "->" not in m.group(1) else " -> "
            arrows.append(sep.join(ends))
    out = []
    if texts:
        out.append("node labels: " + "; ".join(dict.fromkeys(texts)))
    if arrows:
        out.append("arrows: " + "; ".join(arrows))
    return "\n".join(out)


def svg_text(svg: str) -> str:
    parts = []
    for m in _SVG_TEXT.finditer(svg):
        t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", m.group(2))).split())
        if t:
            parts.append(t)
    return "text in the image: " + " | ".join(parts) if parts else ""


def pdf_text(path: str) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(path)
        t = reader.pages[0].extract_text() or ""
    except Exception:  # noqa: BLE001 - a figure PDF without text is common
        return ""
    t = " ".join(t.split())
    return f"text in the image: {_clip(t, 2000)}" if t else ""


def source_data(src: FigureSource, paper: Path) -> str:
    base = Path(src.base_dir) if src.base_dir else paper
    if src.kind == "tikz" and src.code:
        if re.search(r"\\addplot|\\begin\{axis\}", src.code):
            return "pgfplots data (from the figure's source):\n" + pgfplots_data(
                src.code, base, paper
            )
        lab = tikz_labels(src.code)
        return f"TikZ diagram (from its source):\n{lab}" if lab else ""
    if src.kind in ("mermaid", "dot") and src.code:
        return f"{src.kind} diagram source:\n{_clip(src.code)}"
    if src.kind == "svg" and src.path:
        try:
            return svg_text(Path(src.path).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return ""
    if src.kind == "pdf" and src.path:
        return pdf_text(src.path)
    return ""


def describe(fig: Figure, paper: Path) -> str:
    """The figure's text: the page the verifier reads next to the image."""
    parts = [x for x in (source_data(s, paper) for s in fig.sources) if x]
    fig.data = _clip("\n\n".join(parts), MAX_TOTAL)
    return fig.data


def doc_text(fig: Figure) -> str:
    """One page of text for the figure's pseudo-source. Its hash and the image fingerprint
    (`render_key`) make the unit key's source part."""
    head = f"Figure {fig.number}".strip() if fig.number else "Figure"
    if fig.label:
        head += f" (label {fig.label})"
    files = ", ".join(s.name for s in fig.sources if s.name)
    lines = [head + (f", from {files}" if files else ""), f"Caption: {fig.caption or '-'}"]
    if fig.sub_captions:
        lines.append("Subfigure captions: " + "; ".join(fig.sub_captions))
    if fig.data:
        lines += ["", fig.data]
    return "\n".join(lines)
