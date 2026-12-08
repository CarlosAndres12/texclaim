"""Every evaluation's fast tier at once, within one wall-clock budget: `make eval-fast MODEL=M`.

    python evals/fast.py --model cli:codex/gpt-6-luna [--budget 300] [--concurrency 24]
                         [--only holdout-dev,tables]

The tiers run side by side, each a subprocess with the same deadline (`--budget`, default
300 s: new model calls stop 30 s before it, calls still running end at it) and a share of the
calls in flight (`--concurrency`, split evenly over the tiers that call a model). Every tier
answers from its own answer bank first (`evals/fasttier.py`, `texclaim.verifier.bank`), so a
second run with nothing changed makes no model call and takes seconds; a tier the deadline cut
is reported incomplete, and the next run continues where it stopped (what was asked is kept).

Tiers: `holdout-dev` (the link checks of the primary configuration on the development papers,
`evals/holdout/score.py --dev`), `papers` and `synthetic` (`evals/papers.py`), `deps`
(`evals/deps/score.py`), `docs` (`evals/docs/run.py`: the non-academic documents, which also
runs `corpus`, `tables` and `quotes`; those three run alone only with `--only`), and the model-free
`cascade` and `corpus-recall`. Prints one table: status, seconds, model calls, bank hits and
misses, per-call time.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PRIMARY = HERE / "holdout" / "configs" / "primary.json"


INSIDE_DOCS = ("corpus", "tables", "quotes")


def tiers(model: str) -> dict[str, tuple[list[str], bool]]:
    """name -> (command after `python`, calls a model)."""
    py = []
    return {
        "holdout-dev": (py + [str(HERE / "holdout" / "score.py"), str(PRIMARY), "--dev"], True),
        "papers": (py + [str(HERE / "papers.py"), "--set", "papers", "--model", model], True),
        "synthetic": (
            py + [str(HERE / "papers.py"), "--set", "synthetic", "--model", model],
            True,
        ),  # fmt: skip
        "deps": (py + [str(HERE / "deps" / "score.py"), "--model", model], True),
        "corpus": (py + [str(HERE / "corpus" / "run.py"), "check", "--model", model], True),
        "tables": (py + [str(HERE / "tables" / "run.py"), "--model", model], True),
        "quotes": (py + [str(HERE / "quotes" / "run.py"), "--model", model], True),
        "docs": (py + [str(HERE / "docs" / "run.py"), "--model", model], True),
        "cascade": (py + [str(HERE / "cascade" / "run.py")], False),
        "corpus-recall": (py + [str(HERE / "corpus" / "run.py"), "recall"], False),
    }


def summary_of(name: str, out: str) -> dict:
    """The tier's FAST_SUMMARY line, or what score.py prints (the held-out scorer)."""
    for ln in reversed(out.splitlines()):
        if ln.startswith("FAST_SUMMARY "):
            return json.loads(ln[len("FAST_SUMMARY ") :])
    if name == "holdout-dev":
        for ln in reversed(out.splitlines()):
            if ln.startswith("Time: "):
                import re

                m = re.search(r"model calls: (\d+) \(p50 (\S+) s, p90 (\S+) s.*bank: (\d+) "
                              r"found, (\d+) asked.*; (complete|incomplete)$", ln)  # fmt: skip
                if m:
                    return {"calls": int(m[1]), "call_seconds_p50": m[2], "call_seconds_p90": m[3],
                            "hits": int(m[4]), "misses": int(m[5]),
                            "complete": m[6] == "complete"}  # fmt: skip
    return {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--budget", type=float, default=300.0, help="wall-clock seconds (300)")
    ap.add_argument("--margin", type=float, default=30.0, help="no new call this close to the end")
    ap.add_argument("--concurrency", type=int, default=24, help="calls in flight, all tiers")
    ap.add_argument("--only", default="", help="comma-separated tier names")
    a = ap.parse_args(argv)
    t0 = time.time()
    all_tiers = tiers(a.model)
    # `docs` runs the folder, tables and quotes evaluations itself (sharing their banks), so
    # by default they are not run a second time beside it
    only = [x for x in a.only.split(",") if x]
    names = [n for n in all_tiers if ((n in only) if only else (n not in INSIDE_DOCS))]
    model_tiers = [n for n in names if all_tiers[n][1]]
    share = max(2, a.concurrency // max(1, len(model_tiers)))
    # the outer deadline: every tier keeps it (texclaim.verifier.bank.Deadline.from_env)
    end = t0 + a.budget
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "TEXCLAIM_EVAL_STOP": f"{end - a.margin:.3f}",
        "TEXCLAIM_EVAL_DEADLINE": f"{end:.3f}",
    }

    def one(name: str) -> dict:
        cmd, calls_model = all_tiers[name]
        cmd = [sys.executable, *cmd]
        if calls_model:
            left = max(1.0, end - time.time())
            cmd += ["--deadline", f"{left:.0f}", "--margin", str(a.margin),
                    "--concurrency", str(share)]  # fmt: skip
        s = time.time()
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=ROOT,
                               timeout=a.budget + 120)  # fmt: skip
            code, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:
            code, out, err = (
                -1,
                (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else "",
                "",
            )
        info = summary_of(name, out)
        ok = code in (0, 3) and (info.get("complete", code == 0) is not False)
        return {"tier": name, "exit": code, "seconds": round(time.time() - s, 1),
                "status": "complete" if ok and code == 0 else ("incomplete" if code in (0, 3)
                                                               else "failed"),
                **{k: info.get(k) for k in ("calls", "hits", "misses", "call_seconds_p50",
                                            "call_seconds_p90")},
                "error": "" if code in (0, 3) else (err or out)[-400:]}  # fmt: skip

    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        rows = list(ex.map(one, names))
    print(
        "| Tier | Status | Seconds | Model calls | Bank hits | Bank misses | Call p50 / p90 (s) |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- |")

    def cell(x) -> str:
        return "-" if x is None else str(x)

    for r in rows:
        print(
            f"| {r['tier']} | {r['status']} | {r['seconds']} | {cell(r['calls'])} "
            f"| {cell(r['hits'])} | {cell(r['misses'])} | "
            f"{cell(r['call_seconds_p50'])} / {cell(r['call_seconds_p90'])} |"
        )
    for r in rows:
        if r["error"]:
            print(f"\n{r['tier']} failed (exit {r['exit']}):\n{r['error']}")
    total = time.time() - t0
    print(
        f"\nTotal: {total:.0f} s (budget {a.budget:.0f} s), {share} calls in flight per model tier"
    )
    if any(r["status"] == "failed" for r in rows):
        return 1
    return 0 if all(r["status"] == "complete" for r in rows) else 3


if __name__ == "__main__":
    raise SystemExit(main())
