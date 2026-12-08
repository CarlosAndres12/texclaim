"""Attributions and quotations evaluation (PLAN_V4 phase 28 gate).

    python evals/quotes/run.py --model demo                    # offline: no model call
    python evals/quotes/run.py --model cli:codex/gpt-6-luna    # end to end (model calls)

Checks a copy of examples/news_en (the article plus the paragraphs of `extra.html`) with its
folder `sources/` (an interview transcript, a press conference transcript, the council's annual
report, which the article also links to), offline (no lookups), with an isolated cache. Scores
each gold item of `gold.jsonl`:

- attribution: the source the attribution resolved to (`label:` part of the source's title,
  `speaker:` a person, `doc:` a folder document, or `unresolved`);
- quote status: what the deterministic alignment found (verbatim, wrong_speaker, near, context,
  translated, unmapped, not_in_transcript, none);
- verdict: the check's verdict (and reason) for the attribution or quotation; items without a
  gold verdict are not scored. A planted error is caught when it is flagged (Contradicted,
  Partly, Not found).

With `demo` the attribution targets, the quote statuses and the verdicts decided in code
(verbatim, wrong speaker, unmapped, not in transcript) are real; the other verdicts are made up.
Results go to `results/<date>-<model>[-label].json`.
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

EXAMPLE = ROOT / "examples" / "news_en"
RESULTS = HERE / "results"
CONFIG = '[corpus]\nfolders = ["sources"]\n\n[dependencies]\nverify = "off"\n'
FLAG = {"CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND"}
CODE = {"verbatim", "wrong_speaker", "unmapped", "not_in_transcript"}


def gold() -> list[dict]:
    return [json.loads(x) for x in (HERE / "gold.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()]  # fmt: skip


def _project(tmp: Path) -> Path:
    os.environ["TEXCLAIM_CACHE_DIR"] = str(tmp / "cache")
    paper = tmp / "news_en"
    shutil.copytree(EXAMPLE, paper, ignore=shutil.ignore_patterns(".texclaim", "texclaim_*"))
    art = paper / "article.html"
    html = art.read_text(encoding="utf-8")
    extra = (HERE / "extra.html").read_text(encoding="utf-8")
    art.write_text(html.replace("    </article>", extra + "    </article>", 1), encoding="utf-8")
    (paper / ".texclaim").mkdir()
    (paper / ".texclaim/config.toml").write_text(CONFIG, encoding="utf-8")
    return paper


def _norm(s: str) -> str:
    return " ".join((s or "").replace("’", "'").split())


def _target_ok(want: str, a: dict | None) -> bool:
    if a is None:
        return False
    if want == "unresolved":
        return a["status"] in ("unresolved", "tie")
    if a["status"] not in ("resolved", "cited_here", "yours"):
        return False
    kind, _, value = want.partition(":")
    if kind == "label":
        return value in (a.get("label") or "")
    if kind == "speaker":
        return (a.get("target") or "").startswith("speaker:") and value.split()[-1] in (
            a.get("label") or "")  # fmt: skip
    return a.get("target") == want


def _verdict_ok(g: dict, verdict: str | None, reason: str | None) -> bool:
    if g.get("accept"):
        return verdict in g["accept"]
    if g["error"]:
        return verdict in FLAG
    return verdict == g["verdict"]


def score(rep: dict, model: str) -> dict:
    sect = rep.get("attributions") or {}
    items, quotes = sect.get("items") or [], sect.get("quotes") or []
    rows = []
    for g in gold():
        key = _norm(g["contains"])
        if g["kind"] == "attribution":
            found = [a for a in items if key in _norm(a["text"])]
            a = found[0] if found else None
            row = {"id": g["id"], "kind": "attribution", "want_target": g["target"],
                   "got_status": a["status"] if a else None,
                   "got_target": (a.get("label") or a.get("target")) if a else None,
                   "target_ok": _target_ok(g["target"], a),
                   "verdict": a.get("verdict") if a else None,
                   "reason": a.get("reason_code") if a else None}  # fmt: skip
        else:
            found = [q for q in quotes if key in _norm(q["quote"]) or _norm(q["quote"]) in key]
            if g.get("line"):
                found = [q for q in found if q["line"] == g["line"]] or found
            q = found[0] if found else None
            row = {"id": g["id"], "kind": "quote", "want_status": g["status"],
                   "got_status": q["status"] if q else None,
                   "status_ok": bool(q) and q["status"] == g["status"],
                   "timestamp": q.get("timestamp") if q else None,
                   "verdict": q.get("verdict") if q else None,
                   "reason": q.get("reason_code") if q else None}  # fmt: skip
        row.update(error=g["error"], want_verdict=g.get("verdict"), want_reason=g.get("reason"))
        if g.get("verdict") or g.get("accept"):
            row["verdict_ok"] = _verdict_ok(g, row["verdict"], row["reason"])
            row["reason_ok"] = not g.get("reason") or row["reason"] == g["reason"]
        rows.append(row)
    att = [r for r in rows if r["kind"] == "attribution"]
    qs = [r for r in rows if r["kind"] == "quote"]
    scored = [r for r in rows if "verdict_ok" in r]
    errs = [r for r in rows if r["error"]]
    q_errs = [r for r in qs if r["error"]]
    offline = [r for r in q_errs if r["got_status"] in ("wrong_speaker", "near", "context",
                                                         "not_in_transcript")]  # fmt: skip
    coded = [r for r in qs if r["got_status"] in CODE and "verdict_ok" in r]
    correct = [r for r in scored if not r["error"]]
    return {
        "model": model, "date": date.today().isoformat(), "status": rep["run"]["status"],
        "attributions": len(att),
        "attribution_accuracy": round(sum(r["target_ok"] for r in att) / len(att), 3),
        "attributions_right": f"{sum(r['target_ok'] for r in att)}/{len(att)}",
        "quote_status_right": f"{sum(r['status_ok'] for r in qs)}/{len(qs)}",
        "quote_errors_flagged_offline": f"{len(offline)}/{len(q_errs)}",
        "decided_in_code_right": f"{sum(r['verdict_ok'] for r in coded)}/{len(coded)}",
        "verdicts_right": f"{sum(r['verdict_ok'] for r in scored)}/{len(scored)}",
        "reasons_right": f"{sum(r['verdict_ok'] and r['reason_ok'] for r in scored)}/{len(scored)}",
        "planted_errors_caught": f"{sum(r.get('verdict_ok', False) for r in errs)}/{len(errs)}",
        "false_alarms_on_correct": sum(r["verdict"] in FLAG for r in correct),
        "confusion": dict(Counter(f"{r['want_verdict']} -> {r['verdict']}" for r in scored)),
        "llm_calls": rep["run"]["llm_calls"], "llm_cost_usd": rep["run"]["llm_cost_usd"],
        "rows": rows,
    }  # fmt: skip


def run(args) -> dict:
    from texclaim.check import CheckOptions, make_verifier, run_check
    from texclaim.config import load_settings
    from texclaim.reporting.write import write_reports

    t0 = time.time()
    with tempfile.TemporaryDirectory() as d:
        paper = _project(Path(d))
        settings = load_settings(paper, cli={"model": args.model, "offline": True,
                                             "privacy.tool_cli_consent": True})  # fmt: skip
        tier = fasttier.setup(args, args.model, "quotes")
        if not args.full and not getattr(args, "label", ""):
            args.label = "fast"  # the whole (small) set within the deadline
        verifier = make_verifier(settings)
        out = run_check(paper, settings, verifier, CheckOptions(concurrency=tier.concurrency))
        _md, _js, rep = write_reports(paper, settings, out)
    res = score(rep, args.model)
    res["minutes"] = round((time.time() - t0) / 60, 1)
    if args.label:
        res["label"] = args.label
    RESULTS.mkdir(exist_ok=True)
    name = f"{res['date']}-{re.sub(r'[^A-Za-z0-9.-]+', '_', args.model)}"
    name += f"-{args.label}" if args.label else ""
    (RESULTS / f"{name}.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n",
                                          encoding="utf-8")  # fmt: skip
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=2, ensure_ascii=False))
    tier.finish(complete=rep["run"]["status"] == "completed")
    for r in res["rows"]:
        bad = (r.get("target_ok") is False or r.get("status_ok") is False
               or r.get("verdict_ok") is False)  # fmt: skip
        if bad:
            print("miss", json.dumps(r, ensure_ascii=False))
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    fasttier.add_args(ap, RESULTS / "bank" / "answers.db")
    ap.add_argument("--label", default="", help="e.g. 'run2-tuned' for a run after fixes")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
