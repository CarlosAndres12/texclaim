"""Host allow-list and Origin check for the local web app (PLAN_V4 §6.8).

DNS rebinding: a page on another site can make its own host name resolve to 127.0.0.1 and then
read and write this app with the browser's help. Such requests carry that site's name in the
`Host` header, so only these hosts are accepted:

- loopback names and any IP address (a rebinding attack needs a host name);
- the host given to `--host`, unless it is a wildcard;
- with a wildcard bind (`0.0.0.0`, `::`), this machine's own names: its hostname, its fully
  qualified name and `<hostname>.local`, `.lan`, `.home`, `.internal`, `.localdomain`,
  `.home.arpa` (so `http://intel2.lan:8765` works on a home network);
- every name given with `--allow-host` or `TEXCLAIM_ALLOW_HOSTS` (comma-separated).

Requests that change something (POST, PUT, PATCH, DELETE) must also come from the app's own
page: an `Origin` header, when present, must name the same host and port as `Host`, and
`Sec-Fetch-Site: cross-site` is refused. Requests without either header (curl, scripts) pass.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

LOOPBACK = {"localhost", "127.0.0.1", "::1", "localhost.localdomain"}
WILDCARD = {"0.0.0.0", "::", ""}
LOCAL_SUFFIXES = ("local", "lan", "home", "internal", "localdomain", "home.arpa")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def host_name(value: str | None) -> str:
    """'Intel2.LAN:8765' -> 'intel2.lan'; '[::1]:8765' -> '::1'."""
    v = (value or "").strip().lower()
    if v.startswith("["):
        return v[1 : v.find("]")] if "]" in v else v[1:]
    if v.count(":") == 1:
        v = v.split(":", 1)[0]
    return v.rstrip(".")


def _is_ip(h: str) -> bool:
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        return False


def machine_names() -> set[str]:
    names: set[str] = set()
    for n in (socket.gethostname(), socket.getfqdn()):
        n = host_name(n)
        if n:
            names.add(n)
            short = n.split(".")[0]
            names.add(short)
            names.update(f"{short}.{s}" for s in LOCAL_SUFFIXES)
    return names


class HostPolicy:
    def __init__(self, bind: str | None = None, allow: list[str] | None = None) -> None:
        extra = list(allow or [])
        extra += [x for x in (os.environ.get("TEXCLAIM_ALLOW_HOSTS") or "").split(",") if x]
        self.names = set(LOOPBACK) | {host_name(x) for x in extra if host_name(x)}
        b = host_name(bind)
        if bind is not None and b not in WILDCARD:
            self.names.add(b)
        self.wildcard = bind is not None and b in WILDCARD
        if self.wildcard:
            self.names |= machine_names()

    def allowed(self, host: str | None) -> bool:
        h = host_name(host)
        return bool(h) and (h in self.names or _is_ip(h))


def same_origin(origin: str, host: str | None) -> bool:
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and parts.netloc.lower() == (host or "").lower()


class GuardMiddleware:
    """Pure ASGI (does not buffer the server-sent event stream)."""

    def __init__(self, app, policy: HostPolicy) -> None:
        self.app, self.policy = app, policy

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host")
        refusal = None
        if not self.policy.allowed(host):
            name = host_name(host)
            refusal = (f"host {name!r} is not allowed; start texclaim serve with "
                       f"--allow-host {name} to use this name")  # fmt: skip
        elif scope["method"] not in SAFE_METHODS:
            origin = headers.get("origin")
            if (origin is not None and not same_origin(origin, host)) or headers.get(
                "sec-fetch-site"
            ) == "cross-site":
                refusal = "cross-site request refused"
        if refusal is None:
            return await self.app(scope, receive, send)
        return await JSONResponse({"detail": refusal}, status_code=403)(scope, receive, send)
