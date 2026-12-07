"""URL as manuscript (PLAN_V4 §6.8) and request deadlines for lookup services."""

import asyncio
import json
import socket
import threading
import time

import httpx
import pytest

from texclaim.formats import fetch as F
from texclaim.sources.http import HttpClient, HttpError

PAGE = (
    b"<html><body><article><h1>T</h1><p>Text of the article goes here.</p></article></body></html>"
)


def resolver(table):
    def resolve(host, port):
        if host not in table:
            raise F.FetchError(f"{host}: unknown host")
        v = table[host]
        return v() if callable(v) else v

    return resolve


def transport(handler):
    seen = []

    def h(request):
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(h), seen


def test_check_target_refuses_private_loopback_and_single_label():
    r = resolver(
        {
            "news.example.org": ["93.184.216.34"],
            "intranet": ["93.184.216.35"],
            "evil.example.org": ["10.0.0.5"],
            "v6.example.org": ["::1"],
            "meta.example.org": ["169.254.169.254"],
        }
    )
    assert F.check_target("https://news.example.org/a", r)[3] == "93.184.216.34"
    for url in (
        "http://127.0.0.1/",
        "http://localhost/",
        "http://intranet/x",
        "http://evil.example.org/",
        "http://v6.example.org/",
        "http://meta.example.org/latest",
        "ftp://news.example.org/",
        "file:///etc/passwd",
        "http://user:pw@news.example.org/",
    ):
        with pytest.raises(F.FetchError):
            F.check_target(url, r)


def test_fetch_pins_the_checked_ip_and_sends_a_generic_agent():
    t, seen = transport(
        lambda req: httpx.Response(200, headers={"content-type": "text/html"}, content=PAGE)
    )
    calls = iter([["93.184.216.34"], ["10.0.0.1"]])  # DNS rebinding: a second answer differs
    f = F.fetch(
        "https://news.example.org/story",
        resolve=resolver({"news.example.org": lambda: next(calls)}),
        transport=t,
    )
    assert f.body == PAGE and len(seen) == 1
    req = seen[0]
    assert req.url.host == "93.184.216.34" and req.headers["host"] == "news.example.org"
    assert req.extensions["sni_hostname"] == "news.example.org"
    assert req.headers["user-agent"] == F.USER_AGENT and "@" not in F.USER_AGENT


def test_redirects_are_checked_hop_by_hop():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "http://intranet/admin"})
        return httpx.Response(200, content=PAGE)

    t, seen = transport(handler)
    r = resolver({"news.example.org": ["93.184.216.34"], "intranet": ["93.184.216.40"]})
    with pytest.raises(F.FetchError, match="single-label|local"):
        F.fetch("https://news.example.org/a", resolve=r, transport=t)
    assert len(seen) == 1  # the private hop is never requested

    def to_private(req):
        return httpx.Response(301, headers={"location": "http://inside.example.org/"})

    t, seen = transport(to_private)
    r = resolver({"news.example.org": ["93.184.216.34"], "inside.example.org": ["192.168.1.9"]})
    with pytest.raises(F.FetchError):
        F.fetch("https://news.example.org/a", resolve=r, transport=t)
    assert len(seen) == 1

    def loop(req):
        return httpx.Response(302, headers={"location": "/a"})

    t, _ = transport(loop)
    with pytest.raises(F.FetchError, match="redirects"):
        F.fetch(
            "https://news.example.org/a",
            resolve=resolver({"news.example.org": ["93.184.216.34"]}),
            transport=t,
            max_hops=3,
        )


def test_size_and_time_caps():
    r = resolver({"news.example.org": ["93.184.216.34"]})
    big = httpx.MockTransport(lambda req: httpx.Response(200, content=b"x" * 5000))
    with pytest.raises(F.FetchError, match="larger"):
        F.fetch("https://news.example.org/", resolve=r, transport=big, max_bytes=1000)

    ticks = iter([0.0, 0.0, 50.0, 50.0, 50.0])
    slow = httpx.MockTransport(lambda req: httpx.Response(200, content=b"x" * 10))
    with pytest.raises(F.FetchError, match="longer"):
        F.fetch(
            "https://news.example.org/",
            resolve=r,
            transport=slow,
            timeout=20,
            clock=lambda: next(ticks, 99.0),
        )
    pdf = httpx.MockTransport(
        lambda req: httpx.Response(
            200, headers={"content-type": "application/pdf"}, content=b"%PDF"
        )
    )
    with pytest.raises(F.FetchError, match="not a web page"):
        F.fetch("https://news.example.org/", resolve=r, transport=pdf)


def test_archived_copy_and_materialize(tmp_path, monkeypatch):
    f = F.Fetched(
        "https://news.example.org/2026/bridge-reopens.html",
        "https://news.example.org/2026/bridge-reopens.html",
        200,
        "text/html",
        PAGE,
        "2026-12-01T10:00:00+00:00",
        [],
    )
    name = F.save_page(tmp_path, f)
    assert name == "bridge-reopens.html" and (tmp_path / name).read_bytes() == PAGE
    reg = json.loads((tmp_path / ".texclaim" / "fetched.json").read_text())
    entry = reg[f.url]
    assert (tmp_path / ".texclaim" / entry["copies"][0]["file"]).read_bytes() == PAGE
    monkeypatch.setattr(F, "fetch", lambda url: (_ for _ in ()).throw(AssertionError("refetched")))
    assert F.materialize(tmp_path, f.url) == name  # the archived copy is used
    assert F.materialize(tmp_path, f.url, offline=True) == name
    with pytest.raises(F.FetchError, match="offline"):
        F.materialize(tmp_path, "https://news.example.org/other", offline=True)


def test_url_main_uses_the_archived_copy(tmp_path):
    from texclaim import formats

    f = F.Fetched(
        "https://news.example.org/a",
        "https://news.example.org/a",
        200,
        "text/html",
        PAGE,
        "2026-12-01T10:00:00+00:00",
        [],
    )
    F.save_page(tmp_path, f)
    kind, doc = formats.detect(tmp_path, "https://news.example.org/a")
    assert kind == "html" and doc.name == "a.html"
    prep = formats.prepare(tmp_path, "https://news.example.org/a")
    assert prep.meta["url"] == "https://news.example.org/a" and prep.meta["fetched_at"]


# ---- lookup services: a server that accepts the connection and never answers ------------------
@pytest.fixture
def silent_server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    conns, stop = [], threading.Event()

    def accept():
        srv.settimeout(0.1)
        while not stop.is_set():
            try:
                conns.append(srv.accept()[0])  # accept, read nothing, answer nothing
            except OSError:
                continue

    th = threading.Thread(target=accept, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.getsockname()[1]}"
    stop.set()
    th.join(1)
    for c in conns:
        c.close()
    srv.close()


def test_silent_server_cannot_hang_a_run(silent_server):
    async def go():
        client = HttpClient(
            "t",
            read_timeout=0.3,
            deadline=0.5,
            backoff=0.01,
            retries=4,
            timeout_retries=1,
            breaker=3,
        )
        t0 = time.monotonic()
        with pytest.raises(HttpError, match="timeout|Timeout"):
            await client.get(silent_server + "/works/1")
        first = time.monotonic() - t0
        assert first < 3 and client.request_count == 2  # one retry after a timeout, no more
        with pytest.raises(HttpError):
            await client.get(silent_server + "/works/2")
        host = silent_server.split("//")[1]
        assert host in client.broken  # three failed attempts in a row: the host is skipped
        t1 = time.monotonic()
        with pytest.raises(HttpError, match="skipped"):
            await client.get(silent_server + "/works/3")
        assert time.monotonic() - t1 < 0.1
        await client.aclose()

    asyncio.run(go())


def test_deadline_cuts_a_trickling_server():
    async def go():
        async def trickle(reader, writer):
            await reader.read(1024)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
            try:
                for _ in range(1000):
                    writer.write(b"x")
                    await writer.drain()
                    await asyncio.sleep(0.05)  # a byte now and then: the read timeout never fires
            except (ConnectionError, OSError):
                pass

        server = await asyncio.start_server(trickle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        client = HttpClient("t", read_timeout=5, deadline=0.4, backoff=0.01, timeout_retries=0)
        t0 = time.monotonic()
        with pytest.raises(HttpError, match="timeout"):
            await client.get(f"http://127.0.0.1:{port}/x")
        assert time.monotonic() - t0 < 2
        await client.aclose()
        server.close()

    asyncio.run(go())
