"""Sources of links and source footnotes (PLAN_V4 §6.4, §6.8).

A link or footnote citation (texclaim.formats.citations) is read from:
- a local file it points to (relative links, or an intranet address mapped to a folder by
  `links.folders`), only inside the paper folder or a mapped folder, never anywhere else;
- the web, with the guarded client of texclaim.formats.fetch (no automatic redirects, private
  hosts refused, address pinned, 10 MB / 20 s caps, generic User-Agent), when web fetching is on:
  `links.web_fetch` = on, or auto for the news profile. A news project keeps an archived snapshot
  of each linked page with its date (`.texclaim/archive/links/`, listed in `fetched.json`) and
  later runs read the snapshot, so the check sees the pages as they were when first checked; other
  profiles reuse a fetched page from the global cache for `links.fetch_ttl_days`.
Links to doi.org and arXiv are not handled here: they are looked up like academic citations.
Every source here takes the non-PDF route (texclaim.sources.docs): no identity check, no size
minimum; identity is the path, the address or the page title.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from texclaim import paths
from texclaim.formats.citations import Link
from texclaim.sources.docs import DocumentError, read_document
from texclaim.sources.extractor import ExtractedDoc
from texclaim.sources.locator import SourceResult

log = logging.getLogger(__name__)
LINKS_ARCHIVE = "links"


@dataclass
class LinkSources:
    results: dict[str, SourceResult] = field(default_factory=dict)
    docs: dict[str, ExtractedDoc] = field(default_factory=dict)  # key → text to store
    not_fetched: int = 0  # web links left unchecked because fetching is off
    fetched: int = 0
    failed: int = 0


def fetch_allowed(settings, profile: str) -> bool:
    mode = settings.links.web_fetch
    return mode == "on" or (mode == "auto" and profile == "news")


def _inside(p: Path, roots: list[Path]) -> bool:
    try:
        rp = p.resolve()
    except OSError:
        return False
    return any(rp.is_relative_to(r) for r in roots)


def resolve_links(
    paper: Path,
    links: list[Link],
    cited: set[str],
    settings,
    profile: str,
    cache=None,
    *,
    fetcher: Callable | None = None,
    now: Callable[[], float] = time.time,
) -> LinkSources:
    """SourceResults for the cited link and footnote keys that are not academic (no DOI/arXiv)."""
    paper = paper.resolve()
    out = LinkSources()
    roots = [paper] + [Path(f).expanduser().resolve() for f in settings.links.folders.values()]
    allowed = fetch_allowed(settings, profile)
    by_key: dict[str, Link] = {}
    for link in links:
        if link.key and link.key in cited and link.key not in by_key:
            by_key[link.key] = link
    for key, link in by_key.items():
        if link.doi or link.arxiv:
            continue  # a work with a DOI: looked up like any academic citation
        res = SourceResult(key, "NO_SOURCE")
        out.results[key] = res
        if link.path:
            p = Path(link.path)
            p = p if p.is_absolute() else paper / p
            provider = "intranet" if link.kind == "intranet" else "file"
            if not _inside(p, roots):
                res.trail.append(
                    {
                        "provider": provider,
                        "outcome": "refused",
                        "detail": "outside the project folder and the mapped folders",
                    }
                )
                continue  # fmt: skip
            if not p.is_file():
                res.trail.append({"provider": provider, "outcome": "missing",
                                  "detail": link.path})  # fmt: skip
                continue
            _accept_file(out, res, key, p, provider, cache, paper)
            continue
        if link.url:
            if not allowed:
                out.not_fetched += 1
                res.trail.append({"provider": "web", "outcome": "skipped",
                                  "detail": "web fetching is off"})  # fmt: skip
                continue
            _web(out, res, key, link.url, paper, settings, profile, cache, fetcher, now)
            continue
        res.trail.append({"provider": "footnote", "outcome": "miss",
                          "detail": "the note names no address or file"})  # fmt: skip
    return out


def _accept_file(out, res, key, p: Path, provider, cache, paper) -> None:
    try:
        doc = read_document(p, cache)
    except DocumentError as e:
        res.status = "SCANNED_PDF" if "no text layer" in str(e) else "EXTRACTION_FAILED"
        res.failures.append({"code": res.status, "provider": provider, "detail": str(e)})
        res.trail.append({"provider": provider, "outcome": "unreadable", "detail": str(e)})
        return
    try:
        shown = str(p.resolve().relative_to(paper))
    except ValueError:
        shown = str(p)
    res.status, res.provider, res.version = "FULL_TEXT", provider, shown
    res.trail.append({"provider": provider, "outcome": "hit", "detail": shown})
    out.docs[key] = doc


# ---- the web -------------------------------------------------------------------------------
def _archive_dir(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / "archive" / LINKS_ARCHIVE


def _registry_path(paper: Path) -> Path:
    from texclaim.formats.fetch import FETCHED

    return paths.paper_state_dir(paper) / FETCHED


def _read_registry(paper: Path) -> dict:
    try:
        d = json.loads(_registry_path(paper).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _archived(paper: Path, url: str) -> tuple[bytes, dict] | None:
    entry = (_read_registry(paper).get("links") or {}).get(url)
    if not entry:
        return None
    p = paths.paper_state_dir(paper) / entry["file"]
    try:
        return p.read_bytes(), entry
    except OSError:
        return None


def _archive(paper: Path, url: str, body: bytes, meta: dict) -> None:
    """Keep the page as fetched, with its date (news: links as they were at publication)."""
    d = _archive_dir(paper)
    d.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(body).hexdigest()
    ext = ".pdf" if body[:5] == b"%PDF-" else ".html"
    (d / f"{sha[:16]}{ext}").write_bytes(body)
    reg = _read_registry(paper)
    reg.setdefault("links", {})[url] = {
        **meta, "sha256": sha, "file": f"archive/{LINKS_ARCHIVE}/{sha[:16]}{ext}",
    }  # fmt: skip
    p = _registry_path(paper)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def _cached(cache, url: str, ttl_days: float, now: Callable[[], float], offline: bool):
    if cache is None:
        return None
    d = Path(cache.root) / "web"
    name = hashlib.sha256(url.encode()).hexdigest()
    try:
        meta = json.loads((d / f"{name}.json").read_text(encoding="utf-8"))
        body = (d / f"{name}.body").read_bytes()
    except (OSError, ValueError):
        return None
    if not offline and now() - meta.get("saved", 0) > ttl_days * 86400:
        return None
    return body, meta


def _cache_put(cache, url: str, body: bytes, meta: dict, now: Callable[[], float]) -> None:
    if cache is None:
        return
    d = Path(cache.root) / "web"
    d.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(url.encode()).hexdigest()
    (d / f"{name}.body").write_bytes(body)
    (d / f"{name}.json").write_text(json.dumps({**meta, "saved": now()}), encoding="utf-8")


def _kind(content_type: str, body: bytes) -> str:
    if body[:5] == b"%PDF-" or "pdf" in content_type.lower():
        return ".pdf"
    if "text/plain" in content_type.lower():
        return ".txt"
    return ".html"


def _web(out, res, key, url, paper, settings, profile, cache, fetcher, now) -> None:
    from texclaim.formats.fetch import FetchError, fetch

    news = profile == "news"
    got = _archived(paper, url) if news else None
    how = "archived"
    if got is None:
        got = _cached(cache, url, settings.links.fetch_ttl_days, now, settings.offline)
        how = "cached"
    if got is None:
        if settings.offline:
            res.trail.append({"provider": "web", "outcome": "skipped", "detail": "offline"})
            return
        try:
            page = (fetcher or fetch)(url, accept_pdf=True)
        except FetchError as e:
            out.failed += 1
            res.trail.append({"provider": "web", "outcome": "error", "detail": str(e)})
            return
        meta = {"url": url, "final_url": page.final_url, "fetched_at": page.fetched_at,
                "content_type": page.content_type}  # fmt: skip
        got, how = (page.body, meta), "fetched"
        out.fetched += 1
        if news:
            _archive(paper, url, page.body, meta)
        _cache_put(cache, url, page.body, meta, now)
    body, meta = got
    try:
        doc = read_document(Path("page"), cache, data=body,
                            kind=_kind(meta.get("content_type", ""), body))  # fmt: skip
    except DocumentError as e:
        res.status = "EXTRACTION_FAILED"
        res.trail.append({"provider": "web", "outcome": "unreadable", "detail": str(e)})
        return
    title = doc.meta.get("title") or meta.get("final_url") or url
    doc.meta.update(url=url, fetched_at=meta.get("fetched_at"))
    res.status, res.provider = "FULL_TEXT", "web"
    res.version = f"{title} ({(meta.get('fetched_at') or '')[:10]})".strip()
    res.trail.append({"provider": "web", "outcome": how, "detail": meta.get("final_url") or url})
    out.docs[key] = doc
