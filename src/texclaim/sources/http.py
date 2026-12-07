"""Shared async HTTP client: limits, retries, download hygiene (PLAN §7.4).

No request can block a run: connect and read timeouts, an overall deadline per attempt (a
server that accepts the connection and then never answers, or trickles bytes, is cut off), at
most one retry after a timeout, and a per-host breaker: after `breaker` failed attempts in a row
a host is skipped for the rest of the run, so a lookup service that stopped answering costs
seconds, not hours. Answers 429/5xx count as failed attempts too, and a host that asks to wait
longer than MAX_RETRY_AFTER (a spent quota) is skipped at once instead of slept on.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

MAX_BYTES = 100 * 1024 * 1024
RETRY_STATUS = {429, 500, 502, 503, 504}
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 30.0  # no byte for this long: the attempt fails
DEADLINE = 120.0  # one attempt, every byte included (a 100 MB PDF at ~1 MB/s)
# A Retry-After longer than this is not waited for: the host is out of quota (OpenAlex answers
# 429 with Retry-After 120 once the daily budget is spent) and is skipped for the run.
MAX_RETRY_AFTER = 30.0


class OfflineError(RuntimeError):
    """A network request was attempted in --offline mode."""


class HttpError(RuntimeError):
    """Transport failure after all retries."""


@dataclass
class HttpResult:
    status: int
    headers: Mapping[str, str]
    body: bytes
    url: str

    def json(self):
        import json

        return json.loads(self.body)


class HttpClient:
    def __init__(
        self,
        user_agent: str,
        *,
        offline: bool = False,
        host_intervals: Mapping[str, float] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        retries: int = 4,
        backoff: float = 0.5,
        per_host: int = 2,
        overall: int = 6,
        max_bytes: int = MAX_BYTES,
        connect_timeout: float = CONNECT_TIMEOUT,
        read_timeout: float = READ_TIMEOUT,
        deadline: float = DEADLINE,
        timeout_retries: int = 1,
        breaker: int = 3,
        max_retry_after: float = MAX_RETRY_AFTER,
    ) -> None:
        self.user_agent = user_agent
        self.offline = offline
        self.intervals = dict(host_intervals or {})
        self.sleep = sleep
        self.clock = clock
        self.retries = retries
        self.backoff = backoff
        self.max_bytes = max_bytes
        self.connect_timeout, self.read_timeout = connect_timeout, read_timeout
        self.deadline = deadline
        self.timeout_retries = timeout_retries
        self.breaker = breaker
        self.max_retry_after = max_retry_after
        self._fails: dict[str, int] = {}  # failed attempts in a row, per host
        self.broken: set[str] = set()  # hosts skipped for the rest of the run
        self.broken_why: dict[str, str] = {}
        self._per_host_n, self._overall_n = per_host, overall
        self._client: httpx.AsyncClient | None = None
        self._overall: asyncio.Semaphore | None = None
        self._hosts: dict[str, asyncio.Semaphore] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self.request_count = 0

    def _break(self, host: str, why: str) -> None:
        self.broken.add(host)
        self.broken_why[host] = why

    def set_interval(self, host: str, seconds: float) -> None:
        self.intervals[host] = seconds

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def _ensure(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.read_timeout, connect=self.connect_timeout),
                follow_redirects=True,
                max_redirects=10,
                headers={"User-Agent": self.user_agent},
            )
            self._overall = asyncio.Semaphore(self._overall_n)
        return self._client

    async def _throttle(self, host: str) -> None:
        interval = self.intervals.get(host, 0)
        if not interval:
            return
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self._last.get(host, float("-inf")) + interval - self.clock()
            if wait > 0:
                await self.sleep(wait)
            self._last[host] = self.clock()

    async def _once(self, url: str, headers, params) -> HttpResult:
        client = self._ensure()
        async with client.stream("GET", url, headers=headers, params=params) as r:
            chunks, total = [], 0
            async for chunk in r.aiter_bytes():
                total += len(chunk)
                if total > self.max_bytes:
                    raise HttpError(f"response from {urlparse(url).netloc} exceeds size cap")
                chunks.append(chunk)
            return HttpResult(r.status_code, dict(r.headers), b"".join(chunks), str(r.url))

    async def get(
        self, url: str, headers: Mapping[str, str] | None = None, params: Mapping | None = None
    ) -> HttpResult:
        if self.offline:
            raise OfflineError(f"offline mode: refusing request to {urlparse(url).netloc}")
        self._ensure()
        host = urlparse(url).netloc
        if host in self.broken:
            why = self.broken_why.get(host, "not answering")
            raise HttpError(f"{host}: {why}; skipped for the rest of this run")
        sem = self._hosts.setdefault(host, asyncio.Semaphore(self._per_host_n))
        last_exc: Exception | None = None
        result: HttpResult | None = None
        timeouts = 0
        for attempt in range(self.retries):
            async with self._overall, sem:  # type: ignore[union-attr]
                await self._throttle(host)
                self.request_count += 1
                try:
                    result = await asyncio.wait_for(self._once(url, headers, params), self.deadline)
                    last_exc = None
                except (httpx.TransportError, TimeoutError) as e:
                    last_exc, result = e, None
                    timeouts += isinstance(e, TimeoutError | httpx.TimeoutException)
            if result is not None and result.status not in RETRY_STATUS:
                self._fails[host] = 0
                return result
            self._fails[host] = self._fails.get(host, 0) + 1
            if self._fails[host] >= self.breaker:
                self._break(host, "rate limited" if result is not None else "not answering")
                break
            if result is None and timeouts > self.timeout_retries:
                break
            if attempt == self.retries - 1:
                break
            delay = self.backoff * 2**attempt + random.uniform(0, self.backoff)
            if result is not None:
                ra = result.headers.get("retry-after") or result.headers.get("Retry-After")
                if ra and ra.strip().isdigit():
                    if float(ra) > self.max_retry_after:
                        self._break(host, f"rate limited (asks to wait {ra.strip()} s)")
                        break
                    delay = max(delay, float(ra))
            await self.sleep(delay)
        if result is not None:
            return result
        name = "timeout" if isinstance(last_exc, TimeoutError) else type(last_exc).__name__
        raise HttpError(f"{host}: {name}")


def is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-" and len(data) > 10 * 1024
