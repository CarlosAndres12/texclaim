"""Reference-document mode (PLAN_V4 §6.5): `check --against contract.pdf`.

Every statement of the manuscript gets one unit against the reference document, under the
pseudo-key `@doc`: the full text when it fits the model's budget, otherwise the passages a
clause- and section-aware retrieval picks (pinpointed clauses, the definitions they use and the
clauses they cross-refer to, then BM25; texclaim.sources.structure). Uncited statements are
checked against the reference document instead of against the manuscript itself (`@self`).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from texclaim.config import ConfigError
from texclaim.models import CitationRec, SourceFile
from texclaim.sources.docs import DocumentError, read_document
from texclaim.sources.extractor import ExtractedDoc
from texclaim.sources.locator import SourceResult

REF_KEY = "@doc"


def is_reference_key(key: str | None) -> bool:
    return key == REF_KEY


def ref_path(paper: Path, against: str) -> Path:
    p = Path(against).expanduser()
    return p if p.is_absolute() else (paper / p)


def read_reference(
    paper: Path, against: str, cache=None, extractor=None
) -> tuple[ExtractedDoc, SourceFile]:
    """The reference document's text and its file record (for the stale marker)."""
    p = ref_path(paper, against)
    if not p.is_file():
        raise ConfigError(f"reference document not found: {against}")
    try:
        doc = read_document(p, cache, extractor)
    except DocumentError as e:
        raise ConfigError(f"reference document {against}: {e}") from e
    raw = p.read_bytes()
    try:
        rel = os.path.relpath(p.resolve(), paper.resolve())
    except ValueError:
        rel = str(p)
    if rel.startswith(".."):
        rel = str(p.resolve())
    return doc, SourceFile(rel, "reference", hashlib.sha256(raw).hexdigest(), len(raw))


def reference_result(sha: str, name: str, language: str | None) -> SourceResult:
    return SourceResult(REF_KEY, "FULL_TEXT", provider="reference", version=name,
                        text_sha256=sha, language=language)  # fmt: skip


def attach(claims) -> int:
    """One `@doc` citation per statement; `@self` units are replaced (the statement is checked
    against the reference document instead). Returns the number of statements."""
    n = 0
    for c in claims:
        c.citations = [k for k in c.citations if k.bib_key not in ("@self", REF_KEY)]
        if c.origin == "uncited":  # inventory-only statements are checked too
            c.origin = "internal"
        c.citations.append(
            CitationRec(
                REF_KEY, "", None, None, [REF_KEY], c.text_norm, c.char_start, c.char_start
            )  # fmt: skip
        )
        n += 1
    return n
