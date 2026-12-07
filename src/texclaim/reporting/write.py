"""Write texclaim_report.md / .json for a finished check (PLAN §13)."""

from __future__ import annotations

import json
from pathlib import Path

from texclaim import paths
from texclaim.config import Settings
from texclaim.db.state_store import open_db
from texclaim.reporting import review
from texclaim.reporting.integrity import (
    compute_corrections,
    compute_integrity,
    corrections_bib,
    write_integrity,
)
from texclaim.reporting.json_report import build_report
from texclaim.reporting.markdown import CORRECTIONS_BIB, render_markdown
from texclaim.sources.global_cache import GlobalCache
from texclaim.text_utils import detect_language

REPORT_MD = "texclaim_report.md"
REPORT_JSON = "texclaim_report.json"


def resolve_report_language(settings: Settings, claim_texts: list[str]) -> str:
    """'auto' follows the manuscript: Spanish when most cited claims are Spanish."""
    if settings.report_language != "auto":
        return settings.report_language
    es = sum(detect_language(t) == "es" for t in claim_texts)
    return "es" if claim_texts and es * 2 > len(claim_texts) else "en"


def write_reports(
    folder: Path,
    settings: Settings,
    outcome,
    *,
    report_dir: Path | None = None,
    cache_dir: Path | None = None,
    list_uncited: bool = False,
    report_language: str = "en",
) -> tuple[Path, Path, dict]:
    conn = open_db(folder)
    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    try:
        from texclaim.reporting.doccheck import compute_doc_checks

        issues = compute_integrity(outcome.prepared, conn, list_uncited=list_uncited)
        issues += compute_doc_checks(outcome.prepared, conn, report_language)
        write_integrity(conn, issues)
        rep = build_report(
            conn, folder, settings, run_id=outcome.run_id, cache=cache, notes=outcome.notices,
            includeonly=outcome.prepared.parsed.includeonly, report_language=report_language,
            list_uncited=list_uncited,
        )  # fmt: skip
        rep["bib_corrections"] = compute_corrections(outcome.prepared)
    finally:
        cache.close()
        conn.close()
    out = Path(report_dir) if report_dir else folder
    out.mkdir(parents=True, exist_ok=True)
    md, js = out / REPORT_MD, out / REPORT_JSON
    previous = None
    if js.exists():
        try:
            previous = json.loads(js.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
    rep["changes"] = review.changes(previous, rep)
    md.write_text(render_markdown(rep, report_language), encoding="utf-8")
    js.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    fixes = out / CORRECTIONS_BIB
    if rep["bib_corrections"]:
        fixes.write_text(corrections_bib(rep["bib_corrections"]), encoding="utf-8")
    elif fixes.exists():
        fixes.unlink()  # stale: the bibliography no longer disagrees
    return md, js, rep


def rebuild_reports(
    folder: Path, settings: Settings | None = None, *, cache_dir: Path | None = None
) -> dict | None:
    """Rewrite texclaim_report.{md,json} from state.db after a verdict change: no parsing, no
    network, no model calls. Keeps what only a check computes (notes, suggested .bib corrections,
    the comparison with the check before). Returns the report, or None before the first check."""
    from texclaim.config import load_settings

    if not paths.paper_db_path(folder).exists():
        return None
    js = folder / REPORT_JSON
    previous: dict = {}
    if js.exists():
        try:
            previous = json.loads(js.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
    run = previous.get("run") or {}
    settings = settings or load_settings(folder)
    language = run.get("report_language") or "en"
    conn = open_db(folder)
    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    try:
        rep = build_report(
            conn, folder, settings, run_id=run.get("run_id"), cache=cache,
            notes=run.get("notes") or [], report_language=language,
            list_uncited=bool(previous.get("list_uncited")),
        )  # fmt: skip
    finally:
        cache.close()
        conn.close()
    rep["bib_corrections"] = previous.get("bib_corrections") or []
    rep["changes"] = previous.get("changes")
    from texclaim.stale import stale

    marker = stale(folder, settings)
    if marker["files_changed"]:
        rep["stale"] = marker
    (folder / REPORT_MD).write_text(render_markdown(rep, language), encoding="utf-8")
    _atomic_write(js, json.dumps(rep, indent=2, ensure_ascii=False) + "\n")
    return rep


def _atomic_write(path: Path, text: str) -> None:
    import os
    import tempfile

    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


REPORT_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:900px;
margin:2rem auto;
padding:0 1rem;line-height:1.55;color:#1f2328}
h1,h2,h3{line-height:1.25} h3{border-top:1px solid #d0d7de;padding-top:1rem}
blockquote{border-left:4px solid #d9c36a;margin:.5rem 0;padding:.25rem 1rem;color:#1f2328;
background:#f6f8fa;border-radius:0 6px 6px 0}
h3{font-size:1.05rem;margin-top:2rem} p{margin:.5rem 0} em{color:#57606a}
table{border-collapse:collapse} td,th{border:1px solid #d0d7de;padding:4px 8px}
code{background:#f6f8fa;padding:1px 4px;border-radius:4px}
"""


def strip_local_links(text: str) -> str:
    """Local file:// links to cached PDFs only work on this machine: drop them from exports."""
    import re

    text = re.sub(r" · \[[^\]]+\]\(file://[^)]*\)", "", text)
    return re.sub(r"\[[^\]]+\]\(file://[^)]*\)", "", text)


def convert_report(md_path: Path, fmt: str, out: Path | None = None) -> Path:
    """Markdown report to html or docx with pandoc."""
    import subprocess

    from texclaim.formats import pandoc_bin

    if fmt not in ("html", "docx"):
        raise ValueError(f"unsupported format: {fmt}")
    out = out or md_path.with_suffix("." + fmt)

    text = strip_local_links(md_path.read_text(encoding="utf-8"))
    src = md_path.parent / ".texclaim" / "report_export.md"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(text, encoding="utf-8")
    title = text.splitlines()[0].lstrip("# ").strip() if text else "texclaim"
    # Untrusted text is escaped by markdown.esc (pandoc's gfm reader keeps raw HTML even with
    # -raw_html); bare URLs in quotes are not turned into links.
    args = [pandoc_bin(), str(src), "-f", "gfm-autolink_bare_uris", "-o", str(out),
            "--standalone", "--metadata", f"pagetitle={title}",
            "--resource-path", str(md_path.parent)]  # images in .texclaim/figures  # fmt: skip
    if fmt == "html":
        css = md_path.parent / ".texclaim" / "report.css"
        css.write_text(REPORT_CSS, encoding="utf-8")
        args += ["--embed-resources", "--css", str(css)]
    subprocess.run(args, check=True, capture_output=True, timeout=120)
    return out
