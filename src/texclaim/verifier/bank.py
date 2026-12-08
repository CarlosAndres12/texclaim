"""The answer bank for evaluations: every model answer an eval uses, stored once and reused.

Evaluations (``evals/``) ask the same questions again and again: a re-score after a change in
the scorer, a second configuration that shares the first one's checks, a run interrupted half
way. The bank stores each answer under

    (the exact request: model, framing or prompt text, inputs) + repeat index

so only answers whose key changed are asked again. A prompt change changes the request text,
so it re-asks that prompt only. The **repeat index** (r0, r1, r2) gives run-to-run variation:
repeat r of a request is asked once and then read back, instead of asking afresh every run.

Two ways in:

- **Requests** (any eval that runs ``texclaim check`` or the verifiers in-process): when
  ``TEXCLAIM_ANSWER_BANK`` names a bank file, ``CliAgentVerifier.run`` and
  ``LiteLLMVerifier._complete`` look the request up first and store what they had to ask
  (``banked``). ``TEXCLAIM_ANSWER_BANK_REPEAT`` is the repeat index (default 0) and
  ``TEXCLAIM_ANSWER_BANK_SESSION`` names the run whose hits and misses are counted. Without
  ``TEXCLAIM_ANSWER_BANK`` nothing changes.
- **Items** (link checks and model links, which are cached per item, not per request):
  ``BankLinks`` stands in for the global cache's ``get_links`` / ``put_links`` at one repeat
  index, so a sample, a subset configuration or a different batch reuses every item answer.

**Deadline**: ``TEXCLAIM_EVAL_STOP`` (epoch seconds) stops new model calls; a call asked after it
fails with ``DeadlineReached`` (a provider error: the run is reported incomplete).
``TEXCLAIM_EVAL_DEADLINE`` ends agent-CLI calls still running at that time. Both only apply when
set, which only evaluations do.

The bank stores answers, never prompts; it can hold text quoted from the documents (a check's
reason), so a sealed set's bank lives in the sealed folder.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from texclaim.verifier.llm_client import ProviderError

ENV_PATH = "TEXCLAIM_ANSWER_BANK"
ENV_REPEAT = "TEXCLAIM_ANSWER_BANK_REPEAT"
ENV_SESSION = "TEXCLAIM_ANSWER_BANK_SESSION"
ENV_STOP = "TEXCLAIM_EVAL_STOP"
ENV_DEADLINE = "TEXCLAIM_EVAL_DEADLINE"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS answers(
  key TEXT NOT NULL, rep INTEGER NOT NULL, kind TEXT, model TEXT, value TEXT NOT NULL,
  seconds REAL, created_at TEXT NOT NULL, PRIMARY KEY(key, rep));
CREATE TABLE IF NOT EXISTS events(
  session TEXT, event TEXT NOT NULL, model TEXT, seconds REAL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_by_session ON events(session);
"""


class DeadlineReached(ProviderError):
    """The evaluation's deadline passed: no new model call starts."""


def request_key(kind: str, model: str | None, payload: Any) -> str:
    """The key of one request: its kind, model and exact inputs (prompt text included)."""
    body = json.dumps([kind, model or "", payload], sort_keys=True, ensure_ascii=False,
                      default=str)  # fmt: skip
    return f"{kind}:" + hashlib.sha256(body.encode()).hexdigest()


def _retry(fn, tries: int = 40):
    """Run `fn`, waiting and retrying while another process holds the file (several evals and
    their `texclaim check` subprocesses share one bank)."""
    delay = 0.05
    for i in range(tries):
        try:
            return fn()
        except sqlite3.OperationalError as e:
            if ("locked" not in str(e) and "busy" not in str(e)) or i == tries - 1:
                raise
            time.sleep(delay)
            delay = min(1.0, delay * 2)
    return None


class AnswerBank:
    """A SQLite file of answers keyed by (request key, repeat index). Safe for threads and for
    several processes (WAL, busy timeout, retries)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, isolation_level=None, timeout=30,
                                   check_same_thread=False)  # fmt: skip
        self._db.execute("PRAGMA busy_timeout=30000")

        def init() -> None:
            mode = self._db.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "wal":  # set once; it stays with the file
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)

        _retry(init)

    def _exec(self, sql: str, args: tuple = ()):
        with self._lock:
            return _retry(lambda: self._db.execute(sql, args).fetchall())

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def get(self, key: str, rep: int = 0) -> Any | None:
        rows = self._exec("SELECT value FROM answers WHERE key=? AND rep=?", (key, int(rep)))
        return json.loads(rows[0][0]) if rows else None

    def put(self, key: str, rep: int, value: Any, *, kind: str = "", model: str | None = None,
            seconds: float | None = None) -> None:  # fmt: skip
        self._exec(
            "INSERT OR REPLACE INTO answers VALUES (?,?,?,?,?,?,?)",
            (key, int(rep), kind, model or "", json.dumps(value, ensure_ascii=False),
             seconds, datetime.now(UTC).isoformat()),
        )  # fmt: skip

    def note(self, session: str | None, event: str, model: str | None = None,
             seconds: float | None = None) -> None:  # fmt: skip
        """Count one event of a run: hit, miss (asked and stored), refused (deadline), call
        (one request to the model, with its time)."""
        self._exec("INSERT INTO events VALUES (?,?,?,?,?)",
                   (session or "", event, model or "", seconds,
                    datetime.now(UTC).isoformat()))  # fmt: skip

    def usage(self, session: str) -> dict:
        """Counts of a run: hits, misses, refused, calls and their times (p50, p90, mean)."""
        rows = self._exec("SELECT event, seconds FROM events WHERE session=?", (session,))
        names = {"hit": "hits", "miss": "misses", "refused": "refused", "call": "calls"}
        out = {"hits": 0, "misses": 0, "refused": 0, "calls": 0}
        secs = []
        for ev, s in rows:
            out[names.get(ev, ev)] = out.get(names.get(ev, ev), 0) + 1
            if ev == "call" and s is not None:
                secs.append(s)
        out.update(call_times(secs))
        return out

    def size(self) -> int:
        return self._exec("SELECT COUNT(*) FROM answers")[0][0]


def call_times(secs: list[float]) -> dict:
    secs = sorted(secs)
    if not secs:
        return {"call_seconds_p50": None, "call_seconds_p90": None, "call_seconds_mean": None}
    return {"call_seconds_p50": round(secs[len(secs) // 2], 1),
            "call_seconds_p90": round(secs[min(len(secs) - 1, int(0.9 * len(secs)))], 1),
            "call_seconds_mean": round(sum(secs) / len(secs), 1)}  # fmt: skip


# ---- the bank of this process (from the environment) ------------------------------------------
_active: dict[tuple, AnswerBank] = {}
_active_lock = threading.Lock()


def active() -> tuple[AnswerBank, int, str] | None:
    """(bank, repeat index, session) when ``TEXCLAIM_ANSWER_BANK`` is set, else None."""
    path = os.environ.get(ENV_PATH)
    if not path:
        return None
    rep = int(os.environ.get(ENV_REPEAT) or 0)
    session = os.environ.get(ENV_SESSION) or ""
    k = (os.getpid(), path)
    with _active_lock:
        bank = _active.get(k)
        if bank is None:
            bank = _active[k] = AnswerBank(path)
    return bank, rep, session


def _env_time(name: str) -> float | None:
    v = os.environ.get(name)
    try:
        return float(v) if v else None
    except ValueError:
        return None


def stopped() -> bool:
    """No new model call may start (``TEXCLAIM_EVAL_STOP`` has passed)."""
    t = _env_time(ENV_STOP)
    return t is not None and time.time() >= t


def time_left() -> float | None:
    """Seconds until ``TEXCLAIM_EVAL_DEADLINE`` (calls still running then are ended)."""
    t = _env_time(ENV_DEADLINE)
    return None if t is None else max(0.0, t - time.time())


async def banked(kind: str, model: str | None, payload: Any,
                 call: Callable[[], Awaitable[Any]]) -> Any:  # fmt: skip
    """Answer a request from the bank, or ask (`call`, returning a JSON value) and store it.
    After the stop time a request the bank cannot answer raises ``DeadlineReached``. Errors are
    never stored: the next run asks again."""
    act = active()
    key = request_key(kind, model, payload) if act else ""
    if act:
        bank, rep, session = act
        got = bank.get(key, rep)
        if got is not None:
            bank.note(session, "hit", model)
            return got
    if stopped():
        if act:
            act[0].note(act[2], "refused", model)
        raise DeadlineReached("evaluation deadline reached: no new model call")
    t0 = time.perf_counter()
    value = await call()
    secs = time.perf_counter() - t0
    if act:
        bank, rep, session = act
        bank.put(key, rep, value, kind=kind, model=model, seconds=round(secs, 2))
        bank.note(session, "call", model, secs)
        bank.note(session, "miss", model)
    return value


# ---- item answers (link checks, model links) ----------------------------------------------------
class BankLinks:
    """The global cache's `get_links` / `put_links`, answered from the bank at one repeat index;
    every other method goes to `base` (a GlobalCache, or None). Hits and misses are counted in
    `hits` / `misses` and as bank events of `session`."""

    def __init__(self, bank: AnswerBank, rep: int, base=None, session: str = "") -> None:
        self.bank, self.rep, self.base, self.session = bank, int(rep), base, session
        self.hits = 0
        self.misses = 0
        self._lock = threading.Lock()

    def get_links(self, cache_key: str) -> list | None:
        got = self.bank.get(f"links:{cache_key}", self.rep)
        if got is not None:
            with self._lock:
                self.hits += 1
            self.bank.note(self.session, "hit")
        return got

    def put_links(self, cache_key: str, items: list) -> None:
        self.bank.put(f"links:{cache_key}", self.rep, items, kind="links")
        with self._lock:
            self.misses += 1
        self.bank.note(self.session, "miss")

    def close(self) -> None:
        if self.base is not None:
            self.base.close()

    def __getattr__(self, name: str):
        if self.base is None:
            raise AttributeError(name)
        return getattr(self.base, name)


# ---- a deadline and a shared cap on calls in flight -----------------------------------------
class Deadline:
    """A wall-clock budget: new calls stop `margin` seconds before the end (a call started then
    would not finish in time), and calls still running at the end are ended. `seconds` 0 or
    None: no deadline. Usable as a `stop` event (`is_set()`)."""

    def __init__(self, seconds: float | None, margin: float = 0.0,
                 start: float | None = None) -> None:  # fmt: skip
        self.start = time.time() if start is None else start
        self.end = self.start + seconds if seconds else None
        self.stop = None if self.end is None else max(self.start, self.end - max(0.0, margin))

    @classmethod
    def from_env(cls) -> Deadline:
        d = cls(None)
        d.end, d.stop = _env_time(ENV_DEADLINE), _env_time(ENV_STOP)
        if d.stop is None:
            d.stop = d.end
        return d

    def is_set(self) -> bool:
        return self.stop is not None and time.time() >= self.stop

    def remaining(self) -> float | None:
        return None if self.end is None else max(0.0, self.end - time.time())

    def env(self) -> dict[str, str]:
        out = {}
        if self.stop is not None:
            out[ENV_STOP] = f"{self.stop:.3f}"
        if self.end is not None:
            out[ENV_DEADLINE] = f"{self.end:.3f}"
        return out


class Throttle:
    """A verifier's `ask` behind a cap shared by threads (`sem`), refusing new calls once the
    deadline's stop time passed, and recording each call's time (`times`, and as bank events
    when `bank` is given)."""

    def __init__(self, inner, sem: threading.Semaphore, deadline: Deadline | None = None,
                 bank: AnswerBank | None = None, session: str = "") -> None:  # fmt: skip
        self.inner, self.sem, self.deadline = inner, sem, deadline
        self.bank, self.session = bank, session
        self.model = getattr(inner, "model", None)
        self.times: list[float] = []
        self.refused = 0
        self._lock = threading.Lock()

    async def ask(self, messages: list[dict], max_tokens: int = 2000) -> tuple[str | None, float]:
        if self.deadline is not None and self.deadline.is_set():
            with self._lock:
                self.refused += 1
            return None, 0.0
        await asyncio.to_thread(self.sem.acquire)
        try:
            if self.deadline is not None and self.deadline.is_set():
                with self._lock:
                    self.refused += 1
                return None, 0.0
            t0 = time.perf_counter()
            out = await self.inner.ask(messages, max_tokens=max_tokens)
            secs = time.perf_counter() - t0
            with self._lock:
                self.times.append(secs)
            if self.bank is not None:
                self.bank.note(self.session, "call", self.model, secs)
            return out
        finally:
            self.sem.release()


def default_concurrency(model: str | None) -> int:
    """Calls in flight for an evaluation: 12 for agent CLIs (each call is its own process and
    waits on the network, PLAN_LINKS "Fast tier"), else 4 (texclaim's default)."""
    env = os.environ.get("TEXCLAIM_EVAL_CONCURRENCY")
    if env and env.isdigit() and int(env) > 0:
        return int(env)
    return 12 if (model or "").startswith("cli:") else 4
