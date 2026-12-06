"""Render figures to PNG, cached in the global cache by content hash and renderer version.

Raster images are resized with Pillow (long side at most 1568 px); PDF pages go through
`pdftoppm`, EPS through Ghostscript (`magick` as a fallback), SVG through `rsvg-convert`
(`magick`), Graphviz through `dot`, Mermaid through `mmdc`, and TikZ/pgfplots through a
`standalone` document with the manuscript's preamble compiled by `pdflatex` (`lualatex`) without
shell escape, in a temporary folder holding copies of the files it reads, with a 60 s limit.

Only the user's own manuscript is compiled. A figure that cannot be rendered keeps the reason
("pdflatex is not installed") and its checks become UNCHECKABLE with FIGURE_NOT_RENDERED.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from texclaim.figures import MAX_SIDE, RENDER_VERSION, STATUS_FAILED, STATUS_OK, Figure
from texclaim.figures.inventory import inside
from texclaim.parser.tex import match_group

TIMEOUT = 60
DPI = 200

# Preamble commands copied into the standalone document (with their arguments)
_KEEP = re.compile(
    r"\\(usepackage|RequirePackage|usetikzlibrary|usepgfplotslibrary|pgfplotsset|tikzset"
    r"|newcommand|renewcommand|providecommand|DeclareMathOperator|DeclareRobustCommand"
    r"|definecolor|colorlet|newlength|setlength|newcounter|pgfdeclarelayer|pgfsetlayers"
    r"|def|let|newif|tikzstyle|pgfplotscreateplotcyclelist|sisetup)\*?(?![A-Za-z])"
)
# Packages that break or make no sense in a standalone picture
_DROP_PACKAGES = {"geometry", "fullpage", "fancyhdr", "titlesec", "hyperref", "biblatex",
                  "natbib", "cleveref", "lineno", "showframe", "todonotes", "subfiles",
                  "standalone", "babel", "polyglossia", "fontspec", "unicode-math", "microtype",
                  "glossaries", "minted", "svg"}  # fmt: skip
_MINIMAL = "\\usepackage{tikz}\n\\usepackage{pgfplots}\n\\pgfplotsset{compat=newest}\n" \
           "\\usepackage{amsmath,amssymb}\n\\usepackage{xcolor}\n"  # fmt: skip


@dataclass
class Rendered:
    png: bytes | None
    reason: str
    key: str


def tool(name: str) -> str | None:
    return shutil.which(name)


# ---- helpers ------------------------------------------------------------------------------------
def fit_png(data: bytes) -> bytes:
    """Any image Pillow reads -> PNG on white, long side at most MAX_SIDE."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im.load()
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, "white")
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        im.save(out, "PNG", optimize=True)
        return out.getvalue()


def combine(pngs: list[bytes]) -> bytes:
    """Several pictures of one figure (subfigures) side by side, as one PNG."""
    if len(pngs) == 1:
        return pngs[0]
    from PIL import Image

    ims = [Image.open(io.BytesIO(p)).convert("RGB") for p in pngs]
    h = min(600, max(i.height for i in ims))
    ims = [i.resize((max(1, round(i.width * h / i.height)), h)) for i in ims]
    gap = 16
    sheet = Image.new("RGB", (sum(i.width for i in ims) + gap * (len(ims) - 1), h), "white")
    x = 0
    for i in ims:
        sheet.paste(i, (x, 0))
        x += i.width + gap
    out = io.BytesIO()
    sheet.save(out, "PNG")
    return fit_png(out.getvalue())


def _run(cmd: list[str], cwd: Path, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, openout_any="p", shell_escape="f")
    return subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, timeout=TIMEOUT,
                          env=env, check=False)  # fmt: skip


def _pdf_to_png(pdf: Path, workdir: Path) -> tuple[bytes | None, str]:
    exe = tool("pdftoppm")
    if exe:
        out = workdir / "page"
        r = _run([exe, "-png", "-r", str(DPI), "-f", "1", "-l", "1", "-singlefile", str(pdf),
                  str(out)], workdir)  # fmt: skip
        png = workdir / "page.png"
        if r.returncode == 0 and png.is_file():
            return fit_png(png.read_bytes()), ""
    magick = tool("magick")
    if magick:
        png = workdir / "page-m.png"
        r = _run([magick, "-density", str(DPI), f"{pdf}[0]", "-background", "white", "-flatten",
                  str(png)], workdir)  # fmt: skip
        if r.returncode == 0 and png.is_file():
            return fit_png(png.read_bytes()), ""
    if not exe and not magick:
        return None, "pdftoppm (poppler) is not installed"
    return None, "the PDF page could not be rendered"


# ---- one picture ------------------------------------------------------------------------------
def render_source(src, preamble: str, paper: Path) -> Rendered:
    """One FigureSource to PNG bytes (not cached)."""
    with tempfile.TemporaryDirectory(prefix="texclaim-fig-") as tmp:
        work = Path(tmp)
        try:
            return _render(src, preamble, paper, work)
        except subprocess.TimeoutExpired:
            return Rendered(None, f"rendering took longer than {TIMEOUT} s", "")
        except Exception as e:  # noqa: BLE001 - a broken image never stops a check
            return Rendered(None, f"{type(e).__name__}: {str(e)[:200]}", "")


def _render(src, preamble: str, paper: Path, work: Path) -> Rendered:
    k = src.kind
    if k == "missing":
        return Rendered(None, f"file not found: {src.name}", "")
    if k == "raster":
        return Rendered(fit_png(Path(src.path).read_bytes()), "", "")
    if k == "pdf":
        png, why = _pdf_to_png(Path(src.path), work)
        return Rendered(png, why, "")
    if k == "eps":
        gs, magick = tool("gs"), tool("magick")
        out = work / "eps.png"
        if gs:
            r = _run([gs, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dEPSCrop", "-sDEVICE=png16m",
                      f"-r{DPI}", "-dFirstPage=1", "-dLastPage=1", f"-sOutputFile={out}",
                      src.path], work)  # fmt: skip
            if r.returncode == 0 and out.is_file():
                return Rendered(fit_png(out.read_bytes()), "", "")
        if magick:
            r = _run([magick, "-density", str(DPI), src.path, "-background", "white", "-flatten",
                      str(out)], work)  # fmt: skip
            if r.returncode == 0 and out.is_file():
                return Rendered(fit_png(out.read_bytes()), "", "")
        if not gs and not magick:
            return Rendered(None, "Ghostscript (gs) or ImageMagick (magick) is not installed", "")
        return Rendered(None, "the EPS file could not be rendered", "")
    if k == "svg":
        rsvg, magick = tool("rsvg-convert"), tool("magick")
        out = work / "svg.png"
        if rsvg:
            r = _run([rsvg, "-f", "png", "-w", "1400", "--keep-aspect-ratio", "-b", "white",
                      "-o", str(out), src.path], work)  # fmt: skip
            if r.returncode == 0 and out.is_file():
                return Rendered(fit_png(out.read_bytes()), "", "")
        if magick:
            r = _run([magick, "-density", "150", src.path, str(out)], work)
            if r.returncode == 0 and out.is_file():
                return Rendered(fit_png(out.read_bytes()), "", "")
        if not rsvg and not magick:
            return Rendered(None, "rsvg-convert (librsvg) or ImageMagick is not installed", "")
        return Rendered(None, "the SVG file could not be rendered", "")
    if k == "dot":
        exe = tool("dot")
        if not exe:
            return Rendered(None, "Graphviz (dot) is not installed", "")
        r = _run([exe, "-Tpng", "-Gdpi=120"], work, stdin=(src.code or "").encode())
        if r.returncode != 0 or not r.stdout:
            err = r.stderr.decode("utf-8", "replace").strip().splitlines()
            return Rendered(None, "dot failed: " + (err[0][:200] if err else "no output"), "")
        return Rendered(fit_png(r.stdout), "", "")
    if k == "mermaid":
        exe = tool("mmdc")
        if not exe:
            return Rendered(None, "mmdc (Mermaid CLI) is not installed", "")
        (work / "in.mmd").write_text(src.code or "", encoding="utf-8")
        r = _run([exe, "-i", "in.mmd", "-o", "out.png", "-b", "white"], work)
        out = work / "out.png"
        if r.returncode != 0 or not out.is_file():
            return Rendered(None, "mmdc failed", "")
        return Rendered(fit_png(out.read_bytes()), "", "")
    if k == "tikz":
        return _render_tikz(src, preamble, paper, work)
    return Rendered(None, f"unsupported figure type: {k}", "")


# ---- TikZ / pgfplots --------------------------------------------------------------------------
def standalone_preamble(preamble: str) -> str:
    """Packages, TikZ libraries, macros and \\pgfplotsset of the manuscript's preamble; things
    that break a standalone picture (class options, bibliography, page layout) are left out."""
    out: list[str] = []
    for m in _KEEP.finditer(preamble):
        name = m.group(1)
        i = m.end()
        if name in ("def", "let"):
            mm = re.match(r"\s*\\[A-Za-z@]+[^{]*", preamble[i:])
            if not mm:
                continue
            i += mm.end()
            if name == "let":
                out.append(preamble[m.start() : i].strip())
                continue
        # optional and mandatory arguments that follow
        while True:
            j = i
            while j < len(preamble) and preamble[j] in " \t":
                j += 1
            if j < len(preamble) and preamble[j] in "[{":
                e = match_group(preamble, j, preamble[j])
                if e is None:
                    break
                i = e
                continue
            if name in ("newcommand", "renewcommand", "providecommand", "DeclareMathOperator",
                        "DeclareRobustCommand", "newlength", "setlength", "newif", "newcounter",
                        "colorlet") and preamble[j : j + 1] == "\\":  # fmt: skip
                mm = re.match(r"\\[A-Za-z@]+", preamble[j:])
                if mm:
                    i = j + mm.end()
                    continue
            break
        stmt = preamble[m.start() : i].strip()
        if name in ("usepackage", "RequirePackage"):
            pk = re.search(r"\{([^}]*)\}", stmt)
            names = [p.strip() for p in pk.group(1).split(",")] if pk else []
            keep = [p for p in names if p and p not in _DROP_PACKAGES]
            if not keep:
                continue
            if len(keep) != len(names):
                stmt = "\\usepackage{" + ",".join(keep) + "}"
        out.append(stmt)
    return "\n".join(out)


def _tikz_document(code: str, pre: str) -> str:
    if "\\documentclass" in code:  # a standalone file of its own
        return code
    body = code
    if "\\begin{tikzpicture}" not in body:
        body = "\\begin{tikzpicture}\n" + body + "\n\\end{tikzpicture}"
    if "tikz" not in pre:
        pre = "\\usepackage{tikz}\n" + pre
    if "\\begin{axis}" in body and "pgfplots" not in pre:
        pre += "\n\\usepackage{pgfplots}\n\\pgfplotsset{compat=newest}"
    return ("\\documentclass[border=4pt]{standalone}\n" + pre + "\n\\begin{document}\n" + body
            + "\n\\end{document}\n")  # fmt: skip


def referenced_files(code: str, base: Path, paper: Path) -> list[Path]:
    """Files the picture code reads (tables, inputs, images), inside the paper folder."""
    names = re.findall(r"table\s*(?:\[[^\]]*\])?\s*\{([^}\n]+)\}", code)
    names += re.findall(r"\\(?:input|include|includegraphics)\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}",
                        code)  # fmt: skip
    out = []
    for n in names:
        p = (base / n.strip()).resolve()
        for c in [p, p.with_name(p.name + ".tex")]:
            if c.is_file() and inside(paper, c):
                out.append(c)
                break
    return out


def tikz_key_extra(src, preamble: str, paper: Path) -> bytes:
    base = Path(src.base_dir) if src.base_dir else paper
    extra = standalone_preamble(preamble).encode()
    for f in referenced_files(src.code or "", base, paper):
        extra += b"\0" + hashlib.sha256(f.read_bytes()).hexdigest().encode()
    return extra


def _render_tikz(src, preamble: str, paper: Path, work: Path) -> Rendered:
    engines = [e for e in ("pdflatex", "lualatex") if tool(e)]
    if not engines:
        return Rendered(None, "pdflatex is not installed (TeX Live or MiKTeX)", "")
    base = Path(src.base_dir) if src.base_dir else paper
    for f in referenced_files(src.code or "", base, paper):
        try:
            dest = work / f.relative_to(base.resolve())
        except ValueError:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dest)
    for sty in list(base.glob("*.sty"))[:20]:  # the author's own packages next to the manuscript
        if inside(paper, sty):
            shutil.copyfile(sty, work / sty.name)
    full = standalone_preamble(preamble)
    libs = r"\\(usetikzlibrary|usepgfplotslibrary|pgfplotsset|tikzset|definecolor)"
    attempts = [full, _MINIMAL + "\n".join(x for x in full.splitlines() if re.match(libs, x))]
    why = ""
    for engine in engines:
        for pre in attempts:
            (work / "figure.tex").write_text(_tikz_document(src.code or "", pre), encoding="utf-8")
            r = _run([tool(engine) or engine, "-no-shell-escape", "-interaction=nonstopmode",
                      "-halt-on-error", "figure.tex"], work)  # fmt: skip
            pdf = work / "figure.pdf"
            if r.returncode == 0 and pdf.is_file():
                png, why = _pdf_to_png(pdf, work)
                if png:
                    return Rendered(png, "", "")
                return Rendered(None, why, "")
            why = _latex_error(work / "figure.log") or f"{engine} failed"
    return Rendered(None, why, "")


def _latex_error(log: Path) -> str:
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r"^! (.+)$", text, re.M)
    return f"LaTeX error: {m.group(1)[:200]}" if m else ""


# ---- figures, with the cache ------------------------------------------------------------------
def source_key(src, preamble: str, paper: Path) -> str:
    h = hashlib.sha256(f"{RENDER_VERSION}\0{src.kind}\0".encode())
    if src.path and src.kind != "tikz":
        try:
            h.update(Path(src.path).read_bytes())
        except OSError:
            h.update(src.path.encode())
    h.update((src.code or "").encode())
    if src.kind == "missing":
        h.update(src.name.encode())
    if src.kind == "tikz":
        h.update(tikz_key_extra(src, preamble, paper))
    return h.hexdigest()


def render_figure(fig: Figure, preamble: str, paper: Path, cache_root: Path, out_dir: Path) -> None:
    """Render every picture of `fig` (cached), combine them, and write the PNG the model and the
    reports use to `out_dir/<sha256>.png`. Sets status, reason, png_sha and render_key."""
    cache = cache_root / "figures"
    cache.mkdir(parents=True, exist_ok=True)
    pngs, keys, reasons = [], [], []
    for src in fig.sources:
        key = source_key(src, preamble, paper)
        keys.append(key)
        hit, fail = cache / f"{key}.png", cache / f"{key}.fail"
        if hit.is_file():
            pngs.append(hit.read_bytes())
            continue
        if fail.is_file():
            reasons.append(fail.read_text(encoding="utf-8"))
            continue
        r = render_source(src, preamble, paper)
        if r.png:
            _atomic(hit, r.png)
            pngs.append(r.png)
        else:
            reasons.append(r.reason)
            if src.kind in ("tikz", "dot") and "not installed" not in r.reason:
                _atomic(fail, r.reason.encode())  # a compile error: do not retry until edited
    fig.render_key = hashlib.sha256("\0".join(keys).encode()).hexdigest()
    if not fig.sources:
        fig.status, fig.reason = STATUS_FAILED, "the figure has no picture texclaim can read"
        return
    if reasons or not pngs:
        fig.status, fig.reason = STATUS_FAILED, "; ".join(dict.fromkeys(reasons)) or "no picture"
        return
    png = combine(pngs)
    fig.png_sha = hashlib.sha256(png).hexdigest()
    fig.status, fig.reason = STATUS_OK, ""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{fig.png_sha}.png"
    if not dest.is_file():
        _atomic(dest, png)


def _atomic(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".fig.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
