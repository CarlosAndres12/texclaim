"""Multi-document projects (PLAN_V4 phase 30).

A project may hold several documents that are all manuscripts: a report series, a set of
policies, a website's pages, chapters kept as separate files. With `check --all` (or the setting
`documents = "all"`, or a list of documents) each document is parsed and checked as a manuscript,
and the other documents of the project are its folder of evidence: a statement is checked against
its own document (`@self`) and against the best passages of the other documents (`@corpus`, the
folder retrieval of phase 27), never against their full text.

The choice made on the command line is stored in `.texclaim/documents.json` (kept by `texclaim
clean`, committable), so later commands (reports rebuilt after a verdict, the stale marker, the
web app) read the same documents. `--main FILE` checks one document and ignores the stored
choice. A project with one document is never multi-document: its claim keys and unit keys are
exactly those of a single manuscript.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from texclaim import paths
from texclaim.config import ConfigError

FILE = "documents.json"
ALL = "all"


def state_path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / FILE


def load_choice(paper: Path) -> list[str] | None:
    """The stored choice (["all"] or a list of documents), or None."""
    try:
        d = json.loads(state_path(paper).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    v = d.get("documents") if isinstance(d, dict) else None
    if isinstance(v, str):
        v = [v]
    return [str(x) for x in v] if isinstance(v, list) and v else None


def save_choice(paper: Path, value: list[str] | None) -> None:
    """Store the choice (None removes it: the project has one manuscript again)."""
    p = state_path(paper)
    if not value:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"documents": list(value)}, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def tag(document: str) -> str:
    """A short, stable tag of a document's path (claim keys of copies in later documents)."""
    return hashlib.sha256(document.encode()).hexdigest()[:6]


def slug(document: str) -> str:
    """A folder name for the document's converted (shadow) copy."""
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", document).strip("_")[:40] or "doc"
    return f"{base}-{tag(document)}"


def _excluded(paper: Path, settings) -> list[Path]:
    out: list[Path] = []
    against = getattr(settings, "against", None)
    if against and not re.match(r"^https?://", against, re.I):
        out.append((paper / against).resolve())
    corpus = getattr(settings, "corpus", None)
    for f in getattr(corpus, "folders", None) or []:
        p = Path(f.path).expanduser()
        out.append((p if p.is_absolute() else paper / p).resolve())
    for d in getattr(settings, "pdf_dirs", None) or []:
        out.append((paper / d).resolve())
    out.append((paper / "sources_export").resolve())
    return out


def _latex_roots(paper: Path) -> list[Path]:
    from texclaim.parser.masking import mask_comments
    from texclaim.parser.root_finder import _DOCCLASS, tex_files

    out = []
    for f in tex_files(paper):
        try:
            mask = mask_comments(f.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue
        dc = _DOCCLASS.search(mask)
        if not dc or "\\begin{document}" not in mask:
            continue
        if dc.group(1).strip() in {"standalone", "subfiles"}:
            continue
        out.append(f)
    return out


def discover(paper: Path, settings=None) -> list[str]:
    """Every manuscript document of the folder, by path: LaTeX roots (a `\\documentclass` and a
    `\\begin{document}`), Markdown, Word, ODT, RTF, EPUB, HTML and text files. PDFs count only
    when listed by name (a folder's PDFs are usually cited works). Attached folders of documents,
    the reference document, the PDF folders and README-like files are never documents."""
    from texclaim import formats

    paper = paper.resolve()
    skip = tuple(_excluded(paper, settings))
    exts = formats.MANUSCRIPT_EXT - formats.PDF_EXT
    found = [p.resolve() for p in formats._candidates(paper, exts, skip)]
    found += [
        p.resolve()
        for p in _latex_roots(paper)
        if not any(p.resolve() == d or p.resolve().is_relative_to(d) for d in skip)
    ]
    rel = sorted({os.path.relpath(p, paper) for p in found if paths.STATE_DIRNAME not in p.parts})
    return [r.replace(os.sep, "/") for r in rel]


def expand(paper: Path, value: list[str], settings=None) -> list[str]:
    """A choice turned into documents: "all", file names and glob patterns."""
    paper = paper.resolve()
    out: list[str] = []
    for item in value:
        item = str(item).strip()
        if not item:
            continue
        if item.lower() == ALL:
            out += discover(paper, settings)
            continue
        if any(ch in item for ch in "*?["):
            hits = sorted(p for p in paper.glob(item) if p.is_file())
            out += [os.path.relpath(p, paper).replace(os.sep, "/") for p in hits]
            continue
        p = Path(item)
        p = p if p.is_absolute() else paper / p
        if not p.is_file():
            raise ConfigError(f"document not found: {item}")
        rp = p.resolve()
        if not rp.is_relative_to(paper):
            raise ConfigError(f"a document must be inside the project folder: {item}")
        out.append(os.path.relpath(rp, paper).replace(os.sep, "/"))
    return list(dict.fromkeys(out))


def choice(paper: Path, settings) -> list[str] | None:
    """The documents setting in force: the setting, else the stored choice; None with --main."""
    if getattr(settings, "main", None):
        return None
    value = getattr(settings, "documents", None)
    if value:
        return list(value)
    return load_choice(paper)


def resolve(paper: Path, settings) -> list[str] | None:
    """The project's documents when it is multi-document (two or more), else None (one
    manuscript, found as before)."""
    value = choice(paper, settings)
    if not value:
        return None
    docs = expand(paper, value, settings)
    if not docs:
        raise ConfigError(f"no manuscript documents found in {paper}")
    return docs if len(docs) >= 2 else None


def single_main(paper: Path, settings) -> str | None:
    """With a documents choice that names exactly one document, that document is the main file."""
    value = choice(paper, settings)
    if not value:
        return None
    docs = expand(paper, value, settings)
    return docs[0] if len(docs) == 1 else None


def in_db(conn) -> list[str]:
    """The documents of the last check, in reading order ([] for one manuscript)."""
    try:
        rows = conn.execute(
            "SELECT document, MIN(claim_pk) AS first FROM claims WHERE document != ''"
            " GROUP BY document ORDER BY first"
        ).fetchall()
    except Exception:  # noqa: BLE001 - an old database without the column
        return []
    return [r[0] for r in rows]


def of_claims(conn) -> dict[str, str]:
    """claim key -> document, for multi-document projects ({} otherwise)."""
    try:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT claim_key, document FROM claims WHERE document != ''") if r[0]}  # fmt: skip
    except Exception:  # noqa: BLE001
        return {}
