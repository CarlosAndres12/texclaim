"""Folder-of-documents evaluation (PLAN_V4 phase 27 gate).

    python evals/corpus/run.py recall              # retrieval recall@6 (no model call)
    python evals/corpus/run.py scale [--files N]   # indexing time and memory, re-index
    python evals/corpus/run.py check --model cli:codex/gpt-6-luna   # end to end (model calls)

`recall` plans a check of `project/` (a dry run: parsing, indexing, screening off, passage
selection exactly as a real check) and, for every statement whose gold names documents, counts a
hit when one of the gold passages is in a passage selected for the statement (top 6 documents x
3 passages within the token budget). Reported overall and for numeric statements.

`check` runs a real check on a copy of `project/` and scores the `@corpus` verdicts against the
gold labels (NOT_IN_CORPUS = Not found with reason NOT_IN_CORPUS), plus coverage. Results go to
`results/<date>-<model>.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import resource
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

PROJECT = HERE / "project"
RESULTS = HERE / "results"
FLAG = {"CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND"}


def norm(s: str) -> str:
    return " ".join(re.sub(r"[‘’“”]", "'", s).split()).lower()


def gold() -> list[dict]:
    return [json.loads(x) for x in (HERE / "gold.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()]  # fmt: skip


def _isolated(tmp: Path) -> Path:
    """A copy of the project and a private cache: the eval never touches the user's cache."""
    os.environ["TEXCLAIM_CACHE_DIR"] = str(tmp / "cache")
    paper = tmp / "project"
    shutil.copytree(PROJECT, paper)
    return paper


def _match(units: list, statements: list[dict]) -> dict[str, object]:
    by_text = {}
    for u in units:
        if u.bib_key == "@corpus":
            by_text[norm(u.text_norm)] = u
    out = {}
    for s in statements:
        key = norm(s["text"])
        u = by_text.get(key) or next((v for k, v in by_text.items() if key[:60] in k), None)
        out[s["id"]] = u
    return out


def recall(args) -> dict:
    from texclaim.check import CheckOptions, run_check
    from texclaim.config import load_settings
    from texclaim.corpus.service import open_library

    with tempfile.TemporaryDirectory() as d:
        paper = _isolated(Path(d))
        settings = load_settings(paper, cli={"model": "demo"})
        out = run_check(paper, settings, None, CheckOptions(dry_run=True))
        units = _match(out.units, gold())
        lib = open_library(paper, settings)
        rows = []
        try:
            for s in gold():
                u = units.get(s["id"])
                chunks = list(u.corpus_chunks or []) if u is not None else []
                picked: dict[str, list[str]] = {}
                for cid in chunks:
                    got = lib.find_chunk(cid)
                    if got is None:
                        continue
                    f, row = got
                    picked.setdefault(row["path"], []).append(norm(row["text"]))
                hit = None
                if s["gold"]:
                    hit = any(norm(p) in t for doc, p in s["gold"] for t in picked.get(doc, []))
                rows.append({"id": s["id"], "numeric": s["numeric"], "label": s["label"],
                             "unit": u is not None, "hit": hit, "documents": sorted(picked),
                             "gold_documents": sorted({doc for doc, _ in s["gold"]})})  # fmt: skip
        finally:
            lib.close()
    scored = [r for r in rows if r["hit"] is not None]
    num = [r for r in scored if r["numeric"]]
    res = {
        "statements": len(rows),
        "with_unit": sum(r["unit"] for r in rows),
        "scored": len(scored),
        "recall_at_6": round(sum(r["hit"] for r in scored) / len(scored), 3),
        "numeric_scored": len(num),
        "recall_at_6_numeric": round(sum(r["hit"] for r in num) / len(num), 3),
        "misses": [r for r in scored if not r["hit"]],
    }
    print(json.dumps({k: v for k, v in res.items() if k != "misses"}, indent=2))
    for m in res["misses"]:
        print("miss", m["id"], "gold", m["gold_documents"], "picked", m["documents"])
    return res


def _peak_mb() -> float:
    me = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    kids = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(max(me, kids) / 1024, 1)  # Linux reports KB


def scale(args) -> dict:
    from texclaim.corpus.index import Corpus

    n = args.files
    with tempfile.TemporaryDirectory() as d:
        os.environ["TEXCLAIM_CACHE_DIR"] = str(Path(d) / "cache")
        root = Path(d) / "folder"
        kinds = ["txt", "md", "csv", "json", "html"]
        for i in range(n):
            sub = root / f"dept-{i % 10}" / f"year-{2020 + i % 5}"
            sub.mkdir(parents=True, exist_ok=True)
            k = kinds[i % len(kinds)]
            body = (f"Record {i}. Site {i % 37} reported {i * 3} incidents in quarter "
                    f"{i % 4 + 1} of {2020 + i % 5}. ") * 40  # fmt: skip
            if k == "csv":
                body = "site,quarter,incidents\n" + "".join(
                    f"{j},{j % 4 + 1},{(i + j) % 50}\n" for j in range(60)
                )
            elif k == "json":
                body = json.dumps({"record": i, "rows": [{"site": j, "n": i + j}
                                                         for j in range(40)]})  # fmt: skip
            elif k == "html":
                body = f"<html><body><h1>Report {i}</h1><p>{body}</p></body></html>"
            (sub / f"file-{i:05d}.{k}").write_text(body, encoding="utf-8")
        size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
        with Corpus(root) as c:
            t0 = time.perf_counter()
            st = c.index(workers=args.workers)
            first = time.perf_counter() - t0
            t0 = time.perf_counter()
            again = c.index(workers=args.workers)
            second = time.perf_counter() - t0
            status = c.status()
            t0 = time.perf_counter()
            hits = c.search('"incidents" OR "quarter"', 50)
            search_ms = (time.perf_counter() - t0) * 1000
    res = {
        "files": n, "bytes": size, "read": st.read, "errors": st.errors,
        "index_seconds": round(first, 2), "files_per_second": round(n / first, 1),
        "reindex_unchanged_seconds": round(second, 3), "unchanged": again.unchanged,
        "index_bytes": status["index_bytes"], "chunks": status["chunks"],
        "peak_rss_mb": _peak_mb(), "search_ms": round(search_ms, 1), "hits": len(hits),
        "workers": args.workers, "cpus": os.cpu_count(), "notes": sorted(set(st.notes)),
    }  # fmt: skip
    print(json.dumps(res, indent=2))
    return res


VERDICT = {"SUPPORTED": "SUPPORTED", "PARTIALLY_SUPPORTED": "PARTIALLY_SUPPORTED",
           "CONTRADICTED": "CONTRADICTED", "NOT_IN_CORPUS": "NOT_FOUND"}  # fmt: skip


def check(args) -> dict:
    from texclaim.check import CheckOptions, make_verifier, run_check
    from texclaim.config import load_settings
    from texclaim.reporting.write import write_reports

    t0 = time.time()
    with tempfile.TemporaryDirectory() as d:
        paper = _isolated(Path(d))
        settings = load_settings(paper, cli={"model": args.model,
                                             "privacy.tool_cli_consent": True,
                                             "dependencies.verify": "off"})  # fmt: skip
        tier = fasttier.setup(args, args.model, "corpus")
        if not args.full and not getattr(args, "label", ""):
            args.label = "fast"  # the whole (small) set within the deadline
        verifier = make_verifier(settings)
        out = run_check(paper, settings, verifier, CheckOptions(concurrency=tier.concurrency))
        _md, _js, rep = write_reports(paper, settings, out)
    # the folder check: `@corpus`, or (since phase 28) the check against the folder document an
    # "according to X" resolves to, which replaces it (`@att-…`)
    units = {u["claim_text"]: u for u in rep["units"]
             if u["bib_key"] == "@corpus" or u["bib_key"].startswith("@att-")}  # fmt: skip
    rows = []
    for s in gold():
        key = norm(s["text"])
        u = next((v for k, v in units.items() if norm(k) == key or key[:60] in norm(k)), None)
        want = VERDICT[s["label"]]
        got = (
            None
            if u is None
            else (
                u["verdict"]
                if not (u["verdict"] == "NOT_FOUND" and u.get("reason_code") != "NOT_IN_CORPUS")
                else "NOT_FOUND"
            )
        )
        docs = sorted({(q.get("doc") or {}).get("ref", "") for q in (u or {}).get("quotes", [])})
        # what a reader is shown: any finding on the statement (a covered `@self` Not found
        # is none, see `covered_by`); "before" counts those as findings again
        ck = (u or {}).get("claim_key")
        mine = [v for v in rep["units"] if ck and v.get("claim_key") == ck]
        shown = any(f.get("claim_key") == ck and not f["suppressed"] for f in rep["findings"])
        before = shown or any(v.get("covered_by") and v["verdict"] in FLAG for v in mine)
        rows.append({"id": s["id"], "label": s["label"], "want": want, "got": got,
                     "finding": shown, "finding_before": before,
                     "self": [v["verdict"] for v in mine if v["bib_key"] == "@self"],
                     "reason": (u or {}).get("reason_code"), "ok": got == want,
                     "quoted": docs, "numeric": s["numeric"],
                     "analysis": ((u or {}).get("analysis") or "")[:300]})  # fmt: skip
    checked = [r for r in rows if r["got"] is not None]
    flag = FLAG
    good = [r for r in rows if r["want"] not in flag]
    bad = [r for r in rows if r["want"] in flag]
    tp = sum(1 for r in rows if r["want"] in flag and r["got"] in flag)
    fp = sum(1 for r in rows if r["want"] not in flag and r["got"] in flag)
    fn = sum(1 for r in rows if r["want"] in flag and r["got"] not in flag)
    cov = (rep.get("corpus") or {}).get("coverage", {})
    res = {
        "model": args.model, "date": date.today().isoformat(), "status": rep["run"]["status"],
        "statements": len(rows), "checked": len(checked),
        "coverage_statements": round(len(checked) / len(rows), 3),
        "documents": cov.get("documents"), "unreadable_documents": cov.get("unreadable_documents"),
        "accuracy": round(sum(r["ok"] for r in rows) / len(rows), 3),
        "accuracy_numeric": round(sum(r["ok"] for r in rows if r["numeric"])
                                  / max(1, sum(r["numeric"] for r in rows)), 3),  # fmt: skip
        "flag_precision": round(tp / max(1, tp + fp), 3),
        "flag_recall": round(tp / max(1, tp + fn), 3),
        "false_alarms": fp,
        "correct_with_a_finding": f"{sum(r['finding'] for r in good)}/{len(good)}",
        "correct_with_a_finding_before": f"{sum(r['finding_before'] for r in good)}/{len(good)}",
        "wrong_with_a_finding": f"{sum(r['finding'] for r in bad)}/{len(bad)}",
        "confusion": dict(Counter(f"{r['want']} -> {r['got']}" for r in rows)),
        "llm_calls": rep["run"]["llm_calls"], "llm_cost_usd": rep["run"]["llm_cost_usd"],
        "minutes": round((time.time() - t0) / 60, 1),
        "rows": rows,
    }  # fmt: skip
    RESULTS.mkdir(exist_ok=True)
    name = f"{res['date']}-{re.sub(r'[^A-Za-z0-9.-]+', '_', args.model)}"
    name += (f"-{args.label}" if args.label else "") + ".json"
    (RESULTS / name).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n",
                                encoding="utf-8")  # fmt: skip
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=2))
    tier.finish(complete=rep["run"]["status"] == "completed")
    for r in rows:
        if not r["ok"]:
            print("wrong", r["id"], r["want"], "->", r["got"], r["reason"], r["quoted"])
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("recall")
    sc = sub.add_parser("scale")
    sc.add_argument("--files", type=int, default=1000)
    sc.add_argument("--workers", type=int, default=None)
    ck = sub.add_parser("check")
    ck.add_argument("--model", required=True)
    fasttier.add_args(ck, RESULTS / "bank" / "answers.db")
    ck.add_argument("--label", default="", help="appended to the results file name")
    args = ap.parse_args()
    {"recall": recall, "scale": scale, "check": check}[args.cmd](args)


if __name__ == "__main__":
    main()
