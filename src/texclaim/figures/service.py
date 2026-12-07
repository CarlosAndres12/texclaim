"""Figures in the pipeline: inventory, references, rendering, pseudo-sources and the DB table."""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from texclaim import paths
from texclaim.figures import FIGURES_DIR, STATUS_OK, Figure, is_figure_key
from texclaim.figures.attach import attach
from texclaim.figures.data import describe, doc_text
from texclaim.figures.inventory import latex_figures, markdown_figures, preamble
from texclaim.figures.render import render_figure

log = logging.getLogger(__name__)


def figures_dir(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / FIGURES_DIR


def collect(folder: Path, parsed, fmt) -> list[Figure]:
    """Every figure of the manuscript, in order."""
    try:
        if fmt.kind == "latex":
            return latex_figures(folder, parsed)
        if fmt.md_text is not None and fmt.original:
            base = Path(fmt.md_base) if fmt.md_base else (folder / fmt.original).parent
            return markdown_figures(fmt.md_text, fmt.original, base, folder,
                                    paragraphs=fmt.unit_label != "line")  # fmt: skip
    except Exception as e:  # noqa: BLE001 - figures never stop a check
        log.warning("figure inventory failed: %s", e)
    return []


def prepare_figures(folder: Path, parsed, fmt, cache_root: Path) -> list[Figure]:
    """Find the figures, attach them to the statements that refer to them, and render the ones
    that are referred to (cached). Unreferenced figures are listed but not rendered."""
    figures = collect(folder, parsed, fmt)
    if not figures:
        return []
    attach(parsed.claims, figures)
    used = used_keys(parsed)
    pre = preamble(folder, parsed.root) if fmt.kind == "latex" else ""
    out = figures_dir(folder)
    for f in figures:
        if f.key not in used:
            continue
        describe(f, folder)
        render_figure(f, pre, folder, cache_root, out)
    return figures


def used_keys(parsed) -> set[str]:
    return {k.bib_key for c in parsed.claims for k in c.citations if is_figure_key(k.bib_key)}


def figure_results(conn: sqlite3.Connection, figures: list[Figure], used: set[str]) -> dict:
    """One pseudo-source per referenced figure: a page holding its caption and data (its hash
    covers the image fingerprint, so the unit key changes with any of them)."""
    from texclaim.db.source_store import store_doc
    from texclaim.sources.extractor import ExtractedDoc, Page
    from texclaim.sources.locator import SourceResult

    results = {}
    for f in figures:
        if f.key not in used:
            continue
        doc = ExtractedDoc([Page(1, None, doc_text(f))], {"figure": True})
        sha = store_doc(conn, doc)
        results[f.key] = SourceResult(f.key, f.status, provider="figure", version=f.kind,
                                      text_sha256=sha)  # fmt: skip
    return results


def write_figures(conn: sqlite3.Connection, figures: list[Figure], used: set[str]) -> None:
    from texclaim.db.state_store import transaction

    with transaction(conn):
        conn.execute("DELETE FROM figures")
        conn.executemany(
            "INSERT OR REPLACE INTO figures(fig_key, label, number, caption, kind, file_path,"
            " line, names_json, aliases_json, status, reason, png_sha, render_key, data, used)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(f.key, f.label, f.number, f.caption, f.kind, f.file_path, f.line,
              json.dumps([s.name for s in f.sources]), json.dumps(f.aliases),
              f.status if f.key in used else "UNUSED", f.reason, f.png_sha, f.render_key,
              f.data, int(f.key in used)) for f in figures],
        )  # fmt: skip


def clean_renders(folder: Path, conn: sqlite3.Connection) -> None:
    """Drop rendered PNGs no figure uses any more."""
    d = figures_dir(folder)
    if not d.is_dir():
        return
    live = {r[0] for r in conn.execute("SELECT png_sha FROM figures WHERE png_sha IS NOT NULL")}
    for p in d.glob("*.png"):
        if p.stem not in live:
            p.unlink(missing_ok=True)


# ---- reading back ------------------------------------------------------------------------------
def figure_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    try:
        return conn.execute("SELECT * FROM figures ORDER BY file_path, line").fetchall()
    except sqlite3.OperationalError:
        return []


def figure_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    try:
        return conn.execute("SELECT * FROM figures WHERE fig_key=?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None


def png_path(folder: Path, row) -> Path | None:
    """The rendered PNG of a figure row, only from the project's render folder."""
    sha = row["png_sha"] if row is not None else None
    if not sha or not all(c in "0123456789abcdef" for c in sha) or len(sha) != 64:
        return None
    p = figures_dir(folder) / f"{sha}.png"
    return p if p.is_file() else None


def paper_of(conn: sqlite3.Connection) -> Path | None:
    """The paper folder of an open state DB (.texclaim/state.db)."""
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main" and row[2]:
            return Path(row[2]).parent.parent
    return None


def unit_images(conn: sqlite3.Connection, key: str) -> list[Path] | None:
    """The PNG a figure unit is checked against (None when it was not rendered)."""
    folder = paper_of(conn)
    row = figure_row(conn, key)
    if folder is None or row is None or row["status"] != STATUS_OK:
        return None
    p = png_path(folder, row)
    return [p] if p else None


def figure_info(row, number_label: bool = True) -> dict:
    return {
        "key": row["fig_key"], "label": row["label"], "number": row["number"],
        "caption": row["caption"], "kind": row["kind"], "file": row["file_path"],
        "line": row["line"], "files": json.loads(row["names_json"] or "[]"),
        "status": row["status"], "reason": row["reason"], "png_sha": row["png_sha"],
        "image": f".texclaim/{FIGURES_DIR}/{row['png_sha']}.png" if row["png_sha"] else None,
        "used": bool(row["used"]),
    }  # fmt: skip
