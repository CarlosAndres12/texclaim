"""The fast tier shared by the evaluations (PLAN_LINKS "Fast tier"; DECISIONS.md 2026-12-08).

Every model eval (`papers.py`, `corpus/run.py`, `tables/run.py`, `quotes/run.py`,
`deps/score.py`) takes the same options:

    --fast (default) / --full     a fixed sample within a deadline / everything, no deadline
    --deadline S                  wall-clock seconds (fast default 300); new calls stop
                                  --margin S (30) before it, calls still running end at it
    --concurrency N               model calls in flight (default 12 for agent CLIs, else 4)
    --bank PATH                   the eval's answer bank (default <eval>/results/bank/answers.db)
    --repeat R                    the repeat index answers are read and stored under (0)

`setup` points `texclaim.verifier.bank` at the bank (environment variables, so `texclaim check`
subprocesses use it too), so a request already answered makes no call; `finish` prints one line
`FAST_SUMMARY {json}` (calls, bank hits and misses, per-call time, seconds, complete) that
`evals/fast.py` (`make eval-fast`) collects. `pick` draws a fixed sample by a seeded hash of
each item's identity, never by its answer.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from texclaim.verifier import bank as B  # noqa: E402

FAST_DEADLINE = 300.0
CALL_MARGIN = 30.0  # measured p90 of one cli:codex/gpt-6-luna call: 26 s


def add_args(ap, bank_default: Path) -> None:
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--fast", dest="full", action="store_false", default=False,
                   help="fixed sample within the deadline (default)")  # fmt: skip
    g.add_argument("--full", dest="full", action="store_true", help="everything, no deadline")
    ap.add_argument(
        "--deadline",
        type=float,
        default=None,
        help=f"wall-clock seconds (fast default {FAST_DEADLINE:.0f}; full: none)",
    )
    ap.add_argument(
        "--margin",
        type=float,
        default=CALL_MARGIN,
        help="no new model call this many seconds before the deadline",
    )
    ap.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="model calls in flight (default 12 for agent CLIs, else 4)",
    )
    ap.add_argument("--bank", type=Path, default=bank_default, help="the answer bank file")
    ap.add_argument("--repeat", type=int, default=0, help="repeat index of the answers")


class Tier:
    """The bank, deadline and counters of one eval run."""

    def __init__(self, args, model: str | None, name: str) -> None:
        self.name, self.model, self.full = name, model, bool(getattr(args, "full", False))
        self.t0 = time.time()
        secs = args.deadline if args.deadline is not None else (0 if self.full else FAST_DEADLINE)
        # an outer deadline (make eval-fast) is kept when it is earlier
        outer = B.Deadline.from_env()
        self.deadline = B.Deadline(secs, args.margin, start=self.t0)
        if outer.end is not None and (self.deadline.end is None or outer.end < self.deadline.end):
            self.deadline = outer
        self.concurrency = args.concurrency or B.default_concurrency(model)
        self.session = uuid.uuid4().hex
        self.bank_path = Path(args.bank)
        self.bank = B.AnswerBank(self.bank_path)
        os.environ.update({B.ENV_PATH: str(self.bank_path), B.ENV_REPEAT: str(args.repeat),
                           B.ENV_SESSION: self.session, **self.deadline.env()})  # fmt: skip
        self.extra: dict = {}

    def usage(self) -> dict:
        return self.bank.usage(self.session)

    def finish(self, complete: bool = True, **extra) -> dict:
        use = self.usage()
        out = {"eval": self.name, "mode": "full" if self.full else "fast", "model": self.model,
               "seconds": round(time.time() - self.t0, 1), "concurrency": self.concurrency,
               **use, "complete": bool(complete and not use["refused"]),
               "bank": str(self.bank_path), **self.extra, **extra}  # fmt: skip
        print("FAST_SUMMARY " + json.dumps(out), flush=True)
        return out


def setup(args, model: str | None, name: str) -> Tier:
    return Tier(args, model, name)


def pick(items: list, k: int, ident, salt: str) -> list:
    """The first `k` items in the order of a seeded hash of `ident(item)`: a fixed sample."""

    def h(x) -> str:
        return hashlib.sha256(f"{salt}\x00{ident(x)}".encode()).hexdigest()

    return sorted(items, key=h)[: max(0, k)]


def stratified(items: list, k: int, ident, stratum, salt: str) -> list:
    """`k` items per stratum (`stratum(item)`), each drawn by `pick`; original order kept."""
    groups: dict = {}
    for it in items:
        groups.setdefault(stratum(it), []).append(it)
    chosen = {id(x) for s, g in groups.items() for x in pick(g, k, ident, f"{salt}:{s}")}
    return [x for x in items if id(x) in chosen]
