"""Stages shared by `fetch` and `check`: parse, resolve sources, write the snapshot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from texclaim import formats, paths
from texclaim.config import ConfigError, Settings, resolve_secret
from texclaim.db.source_store import gc_sources
from texclaim.db.state_store import open_db
from texclaim.formats.fetch import FetchError, is_url, materialize
from texclaim.parser import ParseResult
from texclaim.parser.bib_parser import BibDatabase, parse_bib_files
from texclaim.snapshot import write_snapshot
from texclaim.sources.budget import RunBudget
from texclaim.sources.catalog import resolve_sources
from texclaim.sources.global_cache import GlobalCache
from texclaim.sources.indexing import index_sources
from texclaim.sources.locator import ExtractingValidator, SourceResult

log = logging.getLogger(__name__)


@dataclass
class Prepared:
    parsed: ParseResult
    bibdb: BibDatabase
    results: dict[str, SourceResult]
    budget: RunBudget
    figures: list = field(default_factory=list)  # texclaim.figures.Figure, in document order
    profile: str = "academic"  # texclaim.profiles
    notices: list[str] = field(default_factory=list)  # from the format conversion


def inventory_only(parsed: ParseResult) -> None:
    """Uncited statements stay in the claim inventory without a `@self` unit."""
    for c in parsed.claims:
        if c.origin == "internal":
            c.origin = "uncited"
            c.citations = [k for k in c.citations if k.bib_key != "@self"]


def write_self_spans(conn, self_result: SourceResult | None, spans: list) -> None:
    """Where each sentence sits in the `@self` text (claim keys are set by the snapshot)."""
    from texclaim.db.state_store import transaction

    with transaction(conn):
        conn.execute("DELETE FROM self_spans")
        if self_result is None or not self_result.text_sha256:
            return
        conn.executemany(
            "INSERT OR IGNORE INTO self_spans VALUES (?,?,?,?)",
            [(self_result.text_sha256, c.claim_key, a, b) for c, a, b in spans if c.claim_key],
        )


def prepare(
    folder: Path,
    settings: Settings,
    *,
    cache_dir: Path | None = None,
    openalex_key: str | None = None,
    extractor=None,
    on_stage: Callable[[str], None] | None = None,
) -> Prepared:
    folder = folder.resolve()
    stage = on_stage or (lambda _name: None)
    stage("parse")
    if is_url(settings.main):  # a web page as the manuscript: fetched once, archived copy kept
        try:
            materialize(folder, settings.main, offline=settings.offline)
        except FetchError as e:
            raise ConfigError(f"{settings.main}: {e}") from e
    # Uncited sentences are always extracted: they are the claim inventory (verdicts can be set
    # on them). Without internal checks they get no `@self` unit, so nothing new is checked.
    fmt, parsed, profile = formats.parse(folder, settings)
    if not settings.internal.enabled:
        inventory_only(parsed)
    formats.remap(fmt, parsed)
    bibdb = parse_bib_files(folder, parsed.root, parsed.bib_resources)
    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    figures: list = []
    try:
        if settings.figures.enabled:
            from texclaim.figures.service import prepare_figures

            stage("figures")
            figures = prepare_figures(folder, parsed, fmt, cache.root)
        key = openalex_key or resolve_secret("openalex_api_key")
        stage("resolve, download and extract")
        validator = ExtractingValidator(cache, extractor)
        results, budget = asyncio.run(
            resolve_sources(
                folder,
                parsed,
                bibdb,
                settings,
                cache,
                openalex_key=key,
                validator=validator,
                asta_key=resolve_secret("asta_api_key"),
            )
        )
        log.debug("resolved %d sources", len(results))
        conn = open_db(folder)
        try:
            index_sources(conn, results, cache, extractor)
            spans: list = []
            if settings.internal.enabled:
                from texclaim.internal import SELF_KEY, build_self_doc, self_result
                from texclaim.text_utils import detect_language

                doc = build_self_doc(parsed, spans)
                if doc is not None:
                    results[SELF_KEY] = self_result(
                        conn, doc, detect_language(doc.full_text[:5000])
                    )
                else:  # nothing to check against: the uncited claims stay inventory only
                    inventory_only(parsed)
            from texclaim.figures.service import (
                clean_renders,
                figure_results,
                used_keys,
                write_figures,
            )

            used = used_keys(parsed)
            fig_results = figure_results(conn, figures, used)
            results.update(fig_results)
            write_snapshot(conn, parsed, bibdb, results)
            write_figures(conn, figures, used)
            clean_renders(folder, conn)
            write_self_spans(conn, results.get("@self"), spans)
            results.pop("@self", None)  # the manuscript is not a cited work
            for k in fig_results:  # nor are the figures
                results.pop(k, None)
            gc_sources(conn)
        finally:
            conn.close()
    finally:
        cache.close()
    return Prepared(parsed, bibdb, results, budget, figures, profile, list(fmt.notices))
