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
from texclaim.parser.bib_parser import BibDatabase, parse_project_bibs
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
    links: list = field(default_factory=list)  # texclaim.formats.citations.Link (PLAN_V4 §6.4)
    # the reference document of `check --against`: {"file", "name", "text_sha256", "pages"}
    reference: dict | None = None
    fmt: object = None  # texclaim.formats.Prepared
    # the attached folders of documents, opened and indexed (texclaim.corpus.service.Library);
    # kept open only with prepare(keep_library=True), closed by the caller
    library: object = None
    corpus_matches: object = None  # texclaim.corpus.match.MatchResult


def inventory_only(parsed: ParseResult) -> None:
    """Uncited statements stay in the claim inventory without a `@self` unit."""
    for c in parsed.claims:
        if c.origin == "internal":
            c.citations = [k for k in c.citations if k.bib_key != "@self"]
            if not c.citations:  # a `@corpus` unit keeps the statement checked (phase 27)
                c.origin = "uncited"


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
    on_index: Callable | None = None,
    keep_library: bool = False,
    on_sources: Callable[[int, int], None] | None = None,
) -> Prepared:
    """`on_index(folder, progress)` follows the indexing of attached folders of documents;
    `on_sources(done, total)` the cited works being located."""
    folder = folder.resolve()
    stage = on_stage or (lambda _name: None)
    if settings.corpus.folders:  # no linked page is fetched while a confidential folder is on
        from texclaim.corpus.privacy import without_fetching

        settings = without_fetching(settings)
    stage("parse")
    if is_url(settings.main):  # a web page as the manuscript: fetched once, archived copy kept
        try:
            materialize(folder, settings.main, offline=settings.offline)
        except FetchError as e:
            raise ConfigError(f"{settings.main}: {e}") from e
    # Uncited sentences are always extracted: they are the claim inventory (verdicts can be set
    # on them). Without internal checks they get no `@self` unit, so nothing new is checked.
    fmt, parsed, profile = formats.parse(folder, settings)
    # a multi-document project (phase 30): the other documents are each one's folder
    pages = [f.document for f in fmt.docs] if fmt.kind == "multi" else []
    against = settings.against
    if against:  # every statement is checked against the reference document
        from texclaim import against as ag

        ag.attach(parsed.claims)
    elif not settings.internal.enabled:
        inventory_only(parsed)
    folders_or_pages = bool(settings.corpus.folders) or bool(pages)
    use_corpus = folders_or_pages and not against and settings.corpus.uncited
    if use_corpus:  # uncited statements are checked against the folders (phase 27)
        from texclaim.corpus.units import attach as corpus_attach

        corpus_attach(parsed.claims)
    formats.remap(fmt, parsed)
    notices = list(fmt.notices)
    from texclaim import profiles

    if not profiles.is_academic(profile):  # "according to X": recorded on the statement
        from texclaim.formats.citations import attribution

        for c in parsed.claims:
            c.attribution = attribution(c.text_norm)
    bibdb = parse_project_bibs(folder, parsed)
    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    figures: list = []
    reference: dict | None = None
    library = None
    matches = None
    if not settings.corpus.folders and not pages:
        from texclaim.corpus.match import save_state

        save_state(folder, None)
    try:
        if settings.corpus.folders or pages:
            from texclaim.corpus.service import open_library

            stage("index folders")
            library = open_library(folder, settings, cache_dir, index=True, on_progress=on_index,
                                   pages=pages)  # fmt: skip
        if settings.figures.enabled and not pages:  # one manuscript only (phase 30 deferred)
            from texclaim.figures.service import prepare_figures

            stage("figures")
            figures = prepare_figures(folder, parsed, fmt, cache.root)
        tables: list = []
        if settings.tables.enabled and not profiles.is_academic(profile) and not pages:
            from texclaim.tables import manuscript as mt

            tables = mt.inventory(parsed, fmt.kind == "latex")
            mt.attach(parsed.claims, tables)
        key = openalex_key or resolve_secret("openalex_api_key")
        stage("resolve, download and extract")
        validator = ExtractingValidator(cache, extractor)
        # links and footnotes without a DOI are read by texclaim.sources.links, not looked up
        non_academic = {x.key for x in fmt.links if x.key and not (x.doi or x.arxiv)}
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
                skip=non_academic,
                on_each=on_sources,
            )
        )
        link_docs: dict = {}
        if fmt.links:
            from texclaim.sources.catalog import cited_keys
            from texclaim.sources.links import resolve_links

            ls = resolve_links(folder, fmt.links, set(cited_keys(parsed)), settings, profile,
                               cache)  # fmt: skip
            results.update(ls.results)
            link_docs = ls.docs
            if ls.not_fetched:
                notices.append(
                    f"{ls.not_fetched} linked web page(s) were not fetched, so the statements "
                    "citing them were not checked against them: web fetching is on for news "
                    'articles only; turn it on with --fetch-links (or links.web_fetch = "on")'
                )
            if ls.failed:
                notices.append(f"{ls.failed} linked web page(s) could not be fetched; see the "
                               "sources list for why")  # fmt: skip
        ref_doc = None
        if against:
            from texclaim import against as ag

            stage("reference document")
            ref_doc, ref_file = ag.read_reference(folder, against, cache, extractor)
            parsed.files.append(ref_file)
        log.debug("resolved %d sources", len(results))
        conn = open_db(folder)
        try:
            index_sources(conn, results, cache, extractor)
            from texclaim.db.source_store import store_doc
            from texclaim.text_utils import detect_language

            for k, doc in link_docs.items():  # the non-PDF route: text only, no PDF blob
                r = results[k]
                r.text_sha256 = store_doc(conn, doc)
                r.language = r.language or detect_language(doc.full_text[:5000])
            if library is not None:  # cited works, links and footnotes found in the folders
                from texclaim.corpus.match import match_sources, save_state

                matches = match_sources(library, folder, results, bibdb, fmt.links, conn)
                save_state(folder, matches, [f.model_dump() for f in settings.corpus.folders])
                if use_corpus:
                    from texclaim.corpus.units import source_result

                    results["@corpus"] = source_result(settings)
            from texclaim.quotes.service import prepare_stage

            stage("attributions and quotations")  # phase 28 (PLAN_V4 §6.4, §6.7)
            qstage = prepare_stage(folder, conn, parsed, results, library, fmt.links, link_docs,
                                   bibdb, profile)  # fmt: skip
            notices.extend(qstage.notices)
            if ref_doc is not None:
                from texclaim import against as ag

                sha = store_doc(conn, ref_doc)
                name = ag.ref_path(folder, against).name
                results[ag.REF_KEY] = ag.reference_result(
                    sha, name, detect_language(ref_doc.full_text[:5000])
                )
                reference = {"file": ref_file.path, "name": name, "text_sha256": sha,
                             "pages": len(ref_doc.pages)}  # fmt: skip
            spans: list = []
            if settings.internal.enabled and not against:
                from texclaim.internal import SELF_KEY, build_self_doc, self_result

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
            if tables:  # the manuscript's own tables that statements refer to
                from texclaim.tables import manuscript as mt

                fig_results = {**fig_results, **mt.results(conn, tables, mt.used_keys(parsed))}
                results.update(fig_results)
            write_snapshot(conn, parsed, bibdb, results)
            write_figures(conn, figures, used)
            clean_renders(folder, conn)
            write_self_spans(conn, results.get("@self"), spans)
            results.pop("@self", None)  # the manuscript is not a cited work
            results.pop("@doc", None)  # nor is the reference document
            results.pop("@corpus", None)  # nor are the folders
            for k in qstage.keys:  # nor are the transcripts and attributed documents
                results.pop(k, None)
            for k in fig_results:  # nor are the figures and tables
                results.pop(k, None)
            gc_sources(conn)
        finally:
            conn.close()
    except BaseException:
        if library is not None:
            library.close()
        raise
    finally:
        cache.close()
    if library is not None and not keep_library:
        library.close()
        library = None
    return Prepared(parsed, bibdb, results, budget, figures, profile, notices, list(fmt.links),
                    reference, fmt, library, matches)  # fmt: skip
