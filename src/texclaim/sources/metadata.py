"""Bibliographic metadata beyond the OpenAlex match: a Crossref fallback for entries OpenAlex does
not know, and the published version of cited preprints."""

from __future__ import annotations

import logging
import re

from texclaim.parser.bib_parser import BibEntry
from texclaim.sources.crossref_client import CrossrefClient, cached_lookup
from texclaim.sources.global_cache import GlobalCache
from texclaim.sources.http import HttpClient
from texclaim.sources.locator import SourceResult
from texclaim.sources.openalex_client import OpenAlexClient, OpenAlexWork

PREPRINT = re.compile(
    r"arxiv|biorxiv|medrxiv|chemrxiv|ssrn|preprint|research ?square|osf preprints", re.I
)
log = logging.getLogger(__name__)
REPOSITORY_VENUE = re.compile(r"arxiv|biorxiv|medrxiv|ssrn|zenodo|research ?square", re.I)


def is_preprint_entry(e: BibEntry) -> bool:
    f = e.raw_fields
    venue = " ".join(
        f.get(k, "") for k in ("journal", "journaltitle", "booktitle", "howpublished", "publisher")
    )
    if PREPRINT.search(venue) or (e.doi or "").startswith("10.48550/"):
        return True
    return bool(e.arxiv_id) and not (
        f.get("journal") or f.get("journaltitle") or f.get("booktitle")
    )


def is_preprint_work(w: OpenAlexWork) -> bool:
    if (w.doi or "").startswith("10.48550/"):
        return True
    return not [v for v in w.venues if not REPOSITORY_VENUE.search(v)]


async def attach_metadata(
    entries: list[BibEntry],
    results: dict[str, SourceResult],
    cache: GlobalCache,
    http: HttpClient,
    *,
    offline: bool,
    openalex: OpenAlexClient | None,
) -> None:
    crossref = None if offline else CrossrefClient(http, cache)
    for e in entries:
        r = results.get(e.key)
        if r is None:
            continue
        if r.work is None:
            try:  # a second opinion only: a failure here never stops the check
                meta = cached_lookup(cache, e) if crossref is None else await crossref.lookup(e)
            except Exception as exc:  # noqa: BLE001
                log.debug("crossref lookup failed for %s: %s", e.key, exc)
                meta = None
            if meta:
                r.metadata, r.metadata_source = meta, "Crossref"
        if not is_preprint_entry(e):
            continue
        w = r.work
        if w and not is_preprint_work(w):
            r.published = w  # OpenAlex merged the preprint with its published version
        elif openalex is not None and not offline:
            try:
                r.published = await openalex.published_version(e, w)
            except Exception as exc:  # noqa: BLE001
                log.debug("published-version lookup failed for %s: %s", e.key, exc)
