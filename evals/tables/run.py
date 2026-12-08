"""Table lookup evaluation (PLAN_V4 phase 27b gate).

    python evals/tables/run.py --model demo                    # no model: heuristic extraction
    python evals/tables/run.py --model cli:codex/gpt-6-luna    # end to end (model calls)

Checks a copy of examples/statistics_es (the brief plus the extra statements of `extra.md`)
against its tables folder `datos/` (CSV, XLSX, PC-Axis) and the brief's own Table 1, with the
statistics profile, screening off and an isolated cache. Scores each gold statement:

- right cell: every cell the gold names is among the cells the lookup used (any of the units of
  the statement; for statements about Table 1 the manuscript table's cells also count);
- verdict: the statement's verdict is the most severe over its units (what a reader is shown);
  `NO_DATA` (the figure is in no table) accepts Not found and Can't tell;
- decided in code: the statement has a unit decided by the lookup (origin `table`).

With `demo` only the lookup and the code-decided verdicts mean something (the demo model's own
verdicts are made up). Results go to `results/<date>-<model>.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE.parent))
import fasttier  # noqa: E402

EXAMPLE = ROOT / "examples" / "statistics_es"
RESULTS = HERE / "results"
SEVERITY = ["CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND", "UNCHECKABLE", "SUPPORTED"]
FLAG = {"CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND"}
CONFIG = (
    'profile = "statistics"\nclaim_scope = "sentence"\n\n[corpus]\nfolders = ["datos"]\n\n'
    '[internal]\nscreening = "none"\n\n[dependencies]\nverify = "off"\n'
)


def norm(s: str) -> str:
    return " ".join(re.sub(r"\[@[^\]]*\]|[\[\]]", "", s).split()).lower()


def gold() -> list[dict]:
    return [json.loads(x) for x in (HERE / "gold.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()]  # fmt: skip


def _project(tmp: Path) -> Path:
    os.environ["TEXCLAIM_CACHE_DIR"] = str(tmp / "cache")
    paper = tmp / "statistics_es"
    shutil.copytree(EXAMPLE, paper, ignore=shutil.ignore_patterns(".texclaim", "texclaim_*"))
    brief = paper / "informe.md"
    brief.write_text(brief.read_text(encoding="utf-8") + (HERE / "extra.md").read_text(
        encoding="utf-8"), encoding="utf-8")  # fmt: skip
    (paper / ".texclaim").mkdir()
    (paper / ".texclaim/config.toml").write_text(CONFIG, encoding="utf-8")
    return paper


def score(rep: dict, model: str) -> dict:
    rows = []
    for g in gold():
        key = norm(g["text"])
        # the checks against tables; `@self` units check the statement against the rest of
        # the manuscript, which is not what this eval measures
        units = [u for u in rep["units"] if key in norm(u["claim_text"])
                 and u["bib_key"] != "@self"]  # fmt: skip
        cells = {c["cell"] for u in units for f in (u.get("table_lookup") or {}).get("figures", [])
                 for c in f.get("cells", [])}  # fmt: skip
        right = None
        if g["cells"]:
            right = any(set(alt) <= cells for alt in g["cells"])
        every = [u for u in rep["units"] if key in norm(u["claim_text"])]
        got_all = min((u["verdict"] for u in every), key=SEVERITY.index, default=None)
        coded = [u for u in units if u["origin"] == "table"]
        got = min((u["verdict"] for u in units), key=SEVERITY.index, default=None)
        want = g["verdict"]
        ok = got in ("NOT_FOUND", "UNCHECKABLE") if want == "NO_DATA" else got == want
        ok_all = (got_all in ("NOT_FOUND", "UNCHECKABLE") if want == "NO_DATA"
                  else got_all == want)  # fmt: skip
        # what a reader is shown: the report's findings on the statement (a `@self` check that
        # an outside source covers is neutral, `covered_by`); "before" adds those back
        keys = {u["claim_key"] for u in every}
        shown = [
            f
            for f in rep["findings"]
            if not f["suppressed"]
            and (f.get("claim_key") in keys or key in norm(f.get("claim_text") or ""))
        ]
        covered = [u for u in every if u.get("covered_by")]
        got_cov = min((u["verdict"] for u in every if not u.get("covered_by")),
                      key=SEVERITY.index, default=None)  # fmt: skip
        ok_cov = (got_cov in ("NOT_FOUND", "UNCHECKABLE") if want == "NO_DATA"
                  else got_cov == want)  # fmt: skip
        rows.append({"id": g["id"], "want": want, "got": got, "ok": ok, "right_cell": right,
                     "ok_all_units": ok_all, "ok_all_units_covered": ok_cov,
                     "finding": bool(shown),
                     "finding_before": bool(shown) or any(u["verdict"] in FLAG for u in covered),
                     "self": [{"verdict": u["verdict"], "reason": u["reason_code"],
                               "covered_by": u.get("covered_by")} for u in every
                              if u["bib_key"] == "@self"],
                     "error": g["error"], "decided_in_code": bool(coded),
                     "code_verdict": min((u["verdict"] for u in coded), key=SEVERITY.index,
                                         default=None),
                     "cells": sorted(cells), "units": len(units),
                     "detail": [{"key": u["bib_key"], "origin": u["origin"],
                                 "verdict": u["verdict"],
                                 "lookup": (u.get("table_lookup") or {}).get("status"),
                                 "specs": [f.get("spec") for f in (u.get("table_lookup") or {})
                                           .get("figures", [])]} for u in units],
                     "what_is_wrong": next((u["what_is_wrong"] for u in units
                                            if u["what_is_wrong"]), None)})  # fmt: skip
    with_cells = [r for r in rows if r["right_cell"] is not None]
    coded = [r for r in rows if r["decided_in_code"]]
    flag = {"CONTRADICTED", "PARTIALLY_SUPPORTED"}
    errs = [r for r in rows if r["error"]]
    fp = sum(1 for r in rows if r["want"] == "SUPPORTED" and r["got"] in flag)
    correct = [r for r in rows if r["want"] == "SUPPORTED"]
    return {
        "model": model, "date": date.today().isoformat(), "status": rep["run"]["status"],
        "statements": len(rows),
        "lookup_right_cell": f"{sum(r['right_cell'] for r in with_cells)}/{len(with_cells)}",
        "lookup_accuracy": round(sum(r["right_cell"] for r in with_cells) / len(with_cells), 3),
        "verdict_accuracy": round(sum(r["ok"] for r in rows) / len(rows), 3),
        "verdicts_right": f"{sum(r['ok'] for r in rows)}/{len(rows)}",
        "verdicts_right_all_units": f"{sum(r['ok_all_units'] for r in rows)}/{len(rows)}",
        "decided_in_code": f"{len(coded)}/{len(rows)}",
        "code_verdict_accuracy": round(sum(r["code_verdict"] == r["want"] for r in coded)
                                       / max(1, len(coded)), 3),  # fmt: skip
        "planted_errors_caught": f"{sum(r['got'] in flag for r in errs)}/{len(errs)}",
        "false_alarms_on_correct": fp,
        "verdicts_right_all_units_covered":
            f"{sum(r['ok_all_units_covered'] for r in rows)}/{len(rows)}",
        "correct_with_a_finding": f"{sum(r['finding'] for r in correct)}/{len(correct)}",
        "correct_with_a_finding_before": (
            f"{sum(r['finding_before'] for r in correct)}/{len(correct)}"),
        "errors_with_a_finding": f"{sum(r['finding'] for r in errs)}/{len(errs)}",
        "confusion": dict(Counter(f"{r['want']} -> {r['got']}" for r in rows)),
        "llm_calls": rep["run"]["llm_calls"], "llm_cost_usd": rep["run"]["llm_cost_usd"],
        "rows": rows,
    }  # fmt: skip


def _slim(rep: dict) -> dict:
    """What `score` reads, saved next to the results so a scoring change needs no model call
    (`--rescore FILE`)."""
    ukeys = (
        "claim_text",
        "claim_key",
        "bib_key",
        "verdict",
        "reason_code",
        "origin",
        "covered_by",
        "table_lookup",
        "what_is_wrong",
    )
    fkeys = ("kind", "id", "claim_key", "claim_text", "suppressed", "bib_key", "verdict")
    return {"run": {k: rep["run"][k] for k in ("status", "llm_calls", "llm_cost_usd")},
            "units": [{k: u.get(k) for k in ukeys} for u in rep["units"]],
            "findings": [{k: f.get(k) for k in fkeys} for f in rep["findings"]]}  # fmt: skip


def run(args) -> dict:
    if args.rescore:
        rep = json.loads(Path(args.rescore).read_text(encoding="utf-8"))
        res = score(rep, args.model)
        print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=2,
                         ensure_ascii=False))  # fmt: skip
        return res
    from texclaim.check import CheckOptions, make_verifier, run_check
    from texclaim.config import load_settings
    from texclaim.reporting.write import write_reports

    t0 = time.time()
    with tempfile.TemporaryDirectory() as d:
        paper = _project(Path(d))
        settings = load_settings(paper, cli={"model": args.model, "offline": True,
                                             "privacy.tool_cli_consent": True})  # fmt: skip
        tier = fasttier.setup(args, args.model, "tables")
        if not args.full and not getattr(args, "label", ""):
            args.label = "fast"  # the whole (small) set within the deadline
        verifier = make_verifier(settings)
        out = run_check(paper, settings, verifier, CheckOptions(concurrency=tier.concurrency))
        _md, _js, rep = write_reports(paper, settings, out)
    res = score(rep, args.model)
    slim = _slim(rep)
    res["minutes"] = round((time.time() - t0) / 60, 1)
    if args.label:
        res["label"] = args.label
    RESULTS.mkdir(exist_ok=True)
    name = f"{res['date']}-{re.sub(r'[^A-Za-z0-9.-]+', '_', args.model)}"
    name += f"-{args.label}" if args.label else ""
    (RESULTS / f"{name}.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n",
                                          encoding="utf-8")  # fmt: skip
    (RESULTS / f"{name}-report.json").write_text(json.dumps(slim, ensure_ascii=False) + "\n",
                                                 encoding="utf-8")  # fmt: skip
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=2, ensure_ascii=False))
    tier.finish(complete=rep["run"]["status"] == "completed")
    for r in res["rows"]:
        if not r["ok"] or r["right_cell"] is False:
            print("miss", r["id"], r["want"], "->", r["got"], "cell ok:", r["right_cell"],
                  r["cells"][:6])  # fmt: skip
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    fasttier.add_args(ap, RESULTS / "bank" / "answers.db")
    ap.add_argument("--label", default="", help="e.g. 'tuned' for a run after fixes")
    ap.add_argument("--rescore", default="", help="score a saved *-report.json (no model)")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
