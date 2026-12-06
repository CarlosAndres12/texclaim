"""Over-propagation of the cascade on the dependency-link eval (PLAN_V4 phase 25).

Uses the links a stored `evals/deps` run found (no model calls) and the gold links in
`evals/deps/*.jsonl`. For every statement that is a premise in the gold links, a person marks it
False; every other statement keeps a supported verdict, so only the cascade changes anything.
Then:

- wrongly capped: statements the cascade caps with the detected links but that no gold link (or
  chain of gold links, required or acceptable, of a capping kind) connects to the False premise;
- missed: statements a chain of required gold links of a capping kind connects to it, but the
  detected links do not cap.

    python evals/cascade/overprop.py [evals/deps/results/<run>.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from texclaim.deps import cascade as cc  # noqa: E402

DEPS = ROOT / "evals" / "deps"
CAPPING = {"derives", "restates", "repeats"}
DEFAULT_RUN = DEPS / "results" / "2026-12-06-cli_codex_gpt-6-luna.json"


def load_gold(paper: str) -> list[dict]:
    out = []
    for line in (DEPS / f"{paper}.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            out.append(json.loads(line))
    return out


def capped(nodes: set[int], links: list[tuple[int, int, str]], false: int) -> set[int]:
    claims = [cc.ClaimIn(str(n), f"L{n}", f"L{n}", None) for n in sorted(nodes)]
    units = {str(n): [cc.UnitIn("@self", cc.S)] for n in nodes}
    lk = [cc.LinkIn(str(d), str(p), k) for d, p, k in links if d != p]
    out = cc.compute(claims, units, {str(false): cc.C}, lk)
    return {int(k) for k, s in out.items() if int(k) != false and s.effective != cc.S}


def measure(run: dict, *, statuses=("active",)) -> dict:
    totals = {"premises": 0, "capped": 0, "wrong": 0, "missed": 0, "gold_capped": 0}
    papers = {}
    for name, data in run["papers"].items():
        gold = load_gold(name)
        detected = []
        for r in data["rows"]:
            if r["status"] not in statuses or r["kind"] not in CAPPING:
                continue
            g = r.get("gold")  # the gold lines when the link matched (table rows, line spans)
            d, p = (g["dependent"], g["premise"]) if g else (r["dependent"], r["premise"])
            detected.append((d, p, r["kind"]))
        loose = [(g["dependent"], g["premise"], next(k for k in g["kind"] if k in CAPPING))
                 for g in gold if CAPPING & set(g["kind"])]  # fmt: skip
        strict = [(g["dependent"], g["premise"], g["kind"][0]) for g in gold
                  if g["required"] and g["kind"][0] in CAPPING]  # fmt: skip
        nodes = {x for d, p, _k in [*detected, *loose] for x in (d, p)}
        premises = sorted({g["premise"] for g in gold})
        row = {"premises": len(premises), "capped": 0, "wrong": 0, "missed": 0, "gold_capped": 0,
               "examples": []}  # fmt: skip
        for p in premises:
            got = capped(nodes, detected, p)
            ok = capped(nodes, loose, p)
            need = capped(nodes, strict, p)
            wrong, missed = got - ok, need - got
            row["capped"] += len(got)
            row["wrong"] += len(wrong)
            row["missed"] += len(missed)
            row["gold_capped"] += len(need)
            if wrong:
                row["examples"].append({"false": p, "wrongly_capped": sorted(wrong)})
        papers[name] = row
        for k in totals:
            totals[k] += row[k]
    return {"statuses": list(statuses), "totals": totals, "papers": papers}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    path = Path(argv[0]) if argv else DEFAULT_RUN
    run = json.loads(path.read_text(encoding="utf-8"))
    for statuses in (("active",), ("active", "suggested")):
        m = measure(run, statuses=statuses)
        t = m["totals"]
        share = t["wrong"] / t["capped"] if t["capped"] else 0.0
        print(f"links: {'+'.join(statuses)} ({run['model']}, {run['date'][:10]})")
        print(f"  false premises tried: {t['premises']}; statements capped: {t['capped']}; "
              f"wrongly capped: {t['wrong']} ({share:.0%}); missed: {t['missed']} of "
              f"{t['gold_capped']} the gold links cap")  # fmt: skip
        for name, row in m["papers"].items():
            print(f"  {name}: {row['premises']} premises, capped {row['capped']}, wrong "
                  f"{row['wrong']}, missed {row['missed']}/{row['gold_capped']}"
                  + (f"; e.g. {row['examples'][0]}" if row["examples"] else ""))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
