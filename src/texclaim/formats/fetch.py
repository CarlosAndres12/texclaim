"""Fetching a web page as the manuscript (PLAN_V4 §6.3, guards of §6.8).

A separate HTTP client from the one that looks up cited works: no automatic redirects (each hop
is checked), no proxies from the environment, only http and https, every host resolved and
refused when any address is private, loopback, link-local, multicast, reserved or unspecified,
single-label host names refused, and the checked address pinned for the connection (the name is
kept for the Host header and TLS), so a second DNS answer cannot point the request elsewhere
(DNS rebinding). 10 MB and 20 s caps; a generic User-Agent, never the contact email. The page as
fetched is kept: `<folder>/<name>.html` is the manuscript and `.texclaim/archive/` keeps every
copy with its URL and date.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from texclaim import paths

MAX_BYTES = 10 * 1024 * 1024
TIMEOUT = 20.0
MAX_HOPS = 5
USER_AGENT = "Mozilla/5.0 (compatible; texclaim-fetch/1.0)"
ARCHIVE = "archive"
FETCHED = "fetched.json"

Resolver = Callable[[str, int], list[str]]


class FetchError(Exception):
    """The page cannot or must not be fetched; the message says why."""


def is_url(s: str | None) -> bool:
    return bool(s) and bool(re.match(r"^https?://", str(s), re.I))


def _resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise FetchError(f"{host}: the name does not resolve") from e
    return list(dict.fromkeys(i[4][0] for i in infos))


def _public(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast
                or a.is_reserved or a.is_unspecified or not a.is_global)  # fmt: skip


def check_target(url: str, resolve: Resolver = _resolve) -> tuple[str, str, int, str]:
    """(scheme, host, port, pinned ip) for a URL that may be fetched; FetchError otherwise."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise FetchError(f"only http and https addresses can be fetched, not {scheme or '?'}:")
    if parts.username or parts.password:
        raise FetchError("addresses with a user name or password are refused")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise FetchError("the address has no host")
    port = parts.port or (443 if scheme == "https" else 80)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is None:
        if (
            "." not in host
            or host == "localhost"
            or host.endswith((".localhost", ".local", ".internal", ".lan"))
        ):
            raise FetchError(f"{host}: local or single-label host names are refused")
        ips = resolve(host, port)
    else:
        ips = [str(literal)]
    if not ips:
        raise FetchError(f"{host}: the name does not resolve")
    bad = [ip for ip in ips if not _public(ip)]
    if bad:
        raise FetchError(f"{host} points to a private or local address ({bad[0]}); refused")
    return scheme, host, port, ips[0]


@dataclass
class Fetched:
    url: str  # as asked
    final_url: str  # after redirects
    status: int
    content_type: str
    body: bytes
    fetched_at: str
    hops: list[str]

    @property
    def text(self) -> str:
        m = re.search(r"charset=([\w-]+)", self.content_type, re.I)
        enc = m.group(1) if m else None
        if enc is None:
            head = self.body[:2048].decode("ascii", "ignore")
            mm = re.search(r"<meta[^>]+charset=[\"']?([\w-]+)", head, re.I)
            enc = mm.group(1) if mm else "utf-8"
        try:
            return self.body.decode(enc, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def fetch(
    url: str,
    *,
    resolve: Resolver = _resolve,
    transport: httpx.BaseTransport | None = None,
    max_bytes: int = MAX_BYTES,
    timeout: float = TIMEOUT,
    max_hops: int = MAX_HOPS,
    clock: Callable[[], float] = time.monotonic,
    accept_pdf: bool = False,
) -> Fetched:
    """GET a page with the guards above; every redirect hop is checked like the first URL.
    `accept_pdf`: a PDF is accepted too (a linked source, not a manuscript)."""
    deadline = clock() + timeout
    hops: list[str] = []
    current = url
    with httpx.Client(
        follow_redirects=False, trust_env=False, transport=transport,
        timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)),
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
    ) as client:  # fmt: skip
        for _ in range(max_hops + 1):
            scheme, host, port, ip = check_target(current, resolve)
            hops.append(current)
            parts = urlsplit(current)
            netloc = f"[{ip}]" if ":" in ip else ip
            if parts.port:
                netloc += f":{parts.port}"
            pinned = urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))
            default = port == (443 if scheme == "https" else 80)
            req = client.build_request(
                "GET", pinned, headers={"Host": host if default else f"{host}:{port}"},
                extensions={"sni_hostname": host, "timeout": _left(deadline, clock)},
            )  # fmt: skip
            try:
                r = client.send(req, stream=True)
            except httpx.HTTPError as e:
                raise FetchError(f"{host}: {type(e).__name__}") from e
            try:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    current = urljoin(current, r.headers["location"])
                    continue
                chunks, total = [], 0
                for chunk in r.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise FetchError(f"the page is larger than {max_bytes // (1024 * 1024)} MB")
                    if clock() > deadline:
                        raise FetchError(f"the page took longer than {timeout:g} s")
                    chunks.append(chunk)
            except httpx.HTTPError as e:
                raise FetchError(f"{host}: {type(e).__name__}") from e
            finally:
                r.close()
            if r.status_code >= 400:
                raise FetchError(f"{host} answered HTTP {r.status_code}")
            ctype = r.headers.get("content-type", "")
            kinds = r"html|xml|text/plain" + (r"|application/pdf" if accept_pdf else "")
            if ctype and not re.search(kinds, ctype, re.I):
                raise FetchError(f"not a web page ({ctype.split(';')[0]})")
            return Fetched(url, current, r.status_code, ctype, b"".join(chunks),
                           datetime.now(UTC).isoformat(timespec="seconds"), hops)  # fmt: skip
    raise FetchError(f"more than {max_hops} redirects")


def _left(deadline: float, clock: Callable[[], float]) -> dict:
    left = max(0.5, deadline - clock())
    return {"connect": min(10.0, left), "read": left, "write": left, "pool": left}


# ---- the archived copy ---------------------------------------------------------------------
def _name_for(url: str) -> str:
    parts = urlsplit(url)
    stem = [s for s in parts.path.split("/") if s]
    base = re.sub(r"\.(html?|php|aspx?)$", "", stem[-1], flags=re.I) if stem else parts.hostname
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", base or "article").strip("-")[:60] or "article"
    return f"{base}.html"


def registry(folder: Path) -> dict:
    try:
        d = json.loads((paths.paper_state_dir(folder) / FETCHED).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def archived_main(folder: Path, url: str) -> str | None:
    """The manuscript file already fetched from `url`, if it is still there."""
    entry = registry(folder).get(url)
    if entry and (folder / entry["file"]).is_file():
        return entry["file"]
    return None


def save_page(folder: Path, f: Fetched) -> str:
    """Write the fetched page as the manuscript and keep an archived copy. Returns the file."""
    reg = registry(folder)
    name = reg.get(f.url, {}).get("file") or _name_for(f.final_url)
    if f.url not in reg and (folder / name).exists():
        stem = name[:-5]
        name = f"{stem}-{hashlib.sha256(f.url.encode()).hexdigest()[:6]}.html"
    sha = hashlib.sha256(f.body).hexdigest()
    (folder / name).write_bytes(f.body)
    state = paths.paper_state_dir(folder)
    arch = state / ARCHIVE
    arch.mkdir(parents=True, exist_ok=True)
    (arch / f"{sha[:16]}.html").write_bytes(f.body)
    copies = reg.get(f.url, {}).get("copies", [])
    copies.append({"sha256": sha, "fetched_at": f.fetched_at, "final_url": f.final_url,
                   "file": f"{ARCHIVE}/{sha[:16]}.html"})  # fmt: skip
    reg[f.url] = {"file": name, "final_url": f.final_url, "fetched_at": f.fetched_at,
                  "sha256": sha, "content_type": f.content_type, "copies": copies}  # fmt: skip
    tmp = state / (FETCHED + ".tmp")
    tmp.write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state / FETCHED)
    return name


def fetched_file(folder: Path, rel: str) -> dict | None:
    """The registry entry of a manuscript file that was fetched from a URL."""
    for url, e in registry(folder).items():
        if e.get("file") == rel:
            return {"url": url, **e}
    return None


def materialize(folder: Path, url: str, *, offline: bool = False, refresh: bool = False) -> str:
    """The manuscript file for a URL: the archived copy, else fetched now."""
    have = archived_main(folder, url)
    if have and not refresh:
        return have
    if offline:
        raise FetchError("offline: the page has not been fetched yet")
    return save_page(folder, fetch(url))
