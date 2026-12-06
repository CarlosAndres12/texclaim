"""Crossref: second opinion on bibliographic metadata when OpenAlex has no record.

Only metadata is used (title, authors, year, journal, volume, issue, pages, retractions); Crossref
holds no full text. Requests go to the public REST API, identified by the same User-Agent as the
other providers (with the contact e-mail when one is configured, which puts them in the "polite"
pool). Records are cached machine-wide for 30 days and misses for 7.
"""

from __future__ import annotations

import re
from urllib.parse import quote

from texclaim.parser.bib_parser import BibEntry, normalize_doi
from texclaim.sources.global_cache import GlobalCache
from texclaim.sources.http import HttpClient, HttpError, OfflineError
from texclaim.sources.openalex_client import OpenAlexWork, accept_title_match

API = "https://api.crossref.org"
PROVIDER = "crossref"


def _year(m: dict) -> int | None:
    for k in ("published-print", "published-online", "issued", "published", "created"):
        parts = ((m.get(k) or {}).get("date-parts") or [[None]])[0]
        if parts and parts[0]:
            return int(parts[0])
    return None


def _retracted(m: dict) -> bool:
    """Crossref lists retraction notices (including Retraction Watch data) in `updated-by`."""
    for u in m.get("updated-by") or []:
        if "retract" in str(u.get("type", "")).lower():
            return True
    return False


def parse_crossref(m: dict) -> OpenAlexWork:
    """A Crossref `message` in the shape the comparison code expects."""
    authors, surnames = [], []
    for a in m.get("author") or []:
        family = (a.get("family") or a.get("name") or "").strip()
        if not family:
            continue
        given = (a.get("given") or "").strip()
        authors.append(f"{given} {family}".strip())
        surnames.append(family.split()[-1])
    pages = str(m.get("page") or "")
    first, _, last = pages.partition("-")
    title = (m.get("title") or [None])[0]
    if title:
        title = re.sub(r"<[^>]+>", "", title)  # JATS markup such as <i>
    doi = normalize_doi(m.get("DOI"))
    return OpenAlexWork(
        openalex_id=f"crossref:{doi}",
        doi=doi,
        title=title,
        year=_year(m),
        surnames=surnames,
        language=m.get("language"),
        is_retracted=_retracted(m),
        pmid=None,
        arxiv_id=None,
        has_pdf_content=False,
        has_grobid=False,
        landing_page=m.get("URL"),
        raw=m,
        authors=authors,
        venues=[v for v in (m.get("container-title") or []) if v],
        volume=m.get("volume"),
        issue=m.get("issue"),
        first_page=first or None,
        last_page=last or None,
    )


class CrossrefClient:
    def __init__(self, http: HttpClient, cache: GlobalCache) -> None:
        self.http, self.cache = http, cache
        http.set_interval("api.crossref.org", 0.2)

    async def work_by_doi(self, doi: str) -> OpenAlexWork | None:
        cached = self.cache.get_crossref(doi)
        if cached:
            return parse_crossref(cached)
        if self.cache.is_negative("doi", doi, PROVIDER):
            return None
        r = await self.http.get(f"{API}/works/{quote(doi, safe='/')}")
        if r.status == 404:
            self.cache.add_negative("doi", doi, PROVIDER, "not in Crossref")
            return None
        if r.status != 200:
            return None
        m = r.json().get("message") or {}
        self.cache.put_crossref(doi, m)
        return parse_crossref(m)

    async def search(self, entry: BibEntry) -> OpenAlexWork | None:
        """Bibliographic search on title and first author, accepted only on a strict match."""
        if not entry.title:
            return None
        key = f"q:{entry.key}:{entry.entry_hash[:16]}"
        if self.cache.is_negative("query", key, PROVIDER):
            return None
        q = entry.title + (f" {entry.first_surname}" if entry.first_surname else "")
        params = {"query.bibliographic": q, "rows": 5}
        r = await self.http.get(f"{API}/works", None, params)
        if r.status != 200:
            return None
        for m in (r.json().get("message") or {}).get("items") or []:
            cand = parse_crossref(m)
            if cand.doi and accept_title_match(entry, cand):
                self.cache.put_crossref(cand.doi, m)
                return cand
        self.cache.add_negative("query", key, PROVIDER, "no match")
        return None

    async def lookup(self, entry: BibEntry) -> OpenAlexWork | None:
        try:
            if entry.doi:
                return await self.work_by_doi(entry.doi)
            return await self.search(entry)
        except (HttpError, OfflineError):
            return None


def cached_lookup(cache: GlobalCache, entry: BibEntry) -> OpenAlexWork | None:
    """Offline: whatever Crossref record the machine-wide cache already holds."""
    raw = entry.doi and cache.get_crossref(entry.doi)
    return parse_crossref(raw) if raw else None
