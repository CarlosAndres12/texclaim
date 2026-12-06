"""Figures and graphs (PLAN_V4 §15.2): claims about a figure are checked against the figure.

The manuscript's figures are found (`inventory`), rendered to PNG (`render`), described by the
text that comes with them (`data`: caption, pgfplots coordinates and tables, SVG labels) and
attached to the sentences that refer to them (`attach`). Each (sentence, figure) pair becomes a
unit with the pseudo-source key ``@fig:<label>``, checked by a vision model (`vision`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

FIG_PREFIX = "@fig:"
RENDER_VERSION = 1  # bump when rendering changes what the model sees (re-renders every figure)
MAX_SIDE = 1568  # long side of the PNG sent to the model, in pixels
IMAGE_TOKENS = 1600  # input tokens one image costs, roughly (dry-run estimates)
STATUS_OK = "FULL_TEXT"  # a rendered figure is checked like a source with its full text
STATUS_FAILED = "FIGURE_NOT_RENDERED"
FIGURES_DIR = "figures"  # under .texclaim/: the project's rendered figures, by content hash


def is_figure_key(key: str | None) -> bool:
    return bool(key) and key.startswith(FIG_PREFIX)


def is_pseudo_key(key: str | None) -> bool:
    """`@self`, `@fig:…`, `@corpus…`: units that are not a cited work."""
    return bool(key) and key.startswith("@")


@dataclass
class FigureSource:
    """One picture of a figure: a file (raster, PDF, EPS, SVG) or inline code (TikZ, Mermaid,
    Graphviz)."""

    kind: str  # raster | pdf | eps | svg | tikz | mermaid | dot | missing
    path: str | None = None  # absolute path of the file, when there is one
    code: str | None = None  # inline code (TikZ/pgfplots, Mermaid, dot)
    name: str = ""  # as written in the manuscript (file name or environment)
    base_dir: str | None = None  # folder that relative paths in the code are read from


@dataclass
class Figure:
    fid: str  # the label, or a stable id when the figure has none
    label: str | None
    number: str  # "3", or "" when unnumbered
    caption: str  # plain text
    file_path: str  # manuscript file, relative to the paper folder
    line: int
    sources: list[FigureSource] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)  # subfigure labels
    sub_captions: list[str] = field(default_factory=list)
    data: str = ""  # text sent with the image: data points, labels
    # where the caption is (a statement of its own: checked against the figure)
    cap_span: tuple[int, int] | None = None  # offsets in the manuscript file (LaTeX)
    cap_line: int = 0
    section: str = ""
    # set by the renderer
    status: str = STATUS_OK
    reason: str = ""
    png_sha: str | None = None
    render_key: str = ""

    @property
    def key(self) -> str:
        return FIG_PREFIX + self.fid

    @property
    def kind(self) -> str:
        kinds = list(dict.fromkeys(s.kind for s in self.sources))
        return "+".join(kinds) or "none"
