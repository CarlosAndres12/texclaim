"""Blind link checks: precision and recall of verified links, and over-propagation.

Two steps, so the model is asked once and every configuration is scored from the same answers:

    # 1. ask: every candidate link of the four papers, with all three framings
    python evals/deps/verify_eval.py collect --work DIR --model cli:codex/gpt-6-luna [--batch 8]
    # 2. score every configuration (1, 2 or 3 checks, batched or not, confidence filter)
    python evals/deps/verify_eval.py analyse

`DIR/<paper>/` must hold a checked copy of each paper with internal checks on (for instance kept
by `python evals/deps/score.py --model ... --keep DIR`): the evidence links come from its @self
results. The candidates are what the detectors propose with the current code: duplicates,
evidence quotes, cues and, with `--llm`, model links (asked once, cached in the global cache).
Basis links are not checked (they never cap). Answers are cached in `DIR/cache_b<batch>` so each
batch size is asked separately, and stored in `evals/deps/results/<date>-verify-<model>-b<N>.json`.

A configuration's verified links are the candidates whose checks all agree
(`texclaim.deps.verify.consensus`). They are scored like `score.py` (precision against required
and acceptable gold links, recall against required ones), per detector, and fed to
`evals/cascade/overprop.py` in place of the active links.
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "evals" / "cascade"))

from score import NAMES, load_gold  # noqa: E402

from texclaim.deps import verify as dv  # noqa: E402

RESULTS = HERE / "results"


def _claim_lines(conn) -> dict[str, set[int]]:
    out = {}
    for r in conn.execute("SELECT claim_key, line_start, line_end, unit_kind FROM claims"):
        lines = set(range(r["line_start"], max(r["line_start"], r["line_end"]) + 1))
        if r["unit_kind"] == "table_row":
            lines.add(r["line_start"] + 1)
        out[r["claim_key"]] = lines
    return out


def _first(conn) -> dict[str, int]:
    return {r["claim_key"]: r["line_start"]
            for r in conn.execute("SELECT claim_key, line_start FROM claims")}  # fmt: skip


def collect(work: Path, model: str, batch: int, llm: bool, concurrency: int) -> Path:
    from texclaim import paths
    from texclaim.check import make_verifier
    from texclaim.config import Settings
    from texclaim.db.state_store import open_db
    from texclaim.deps import detect as dd
    from texclaim.deps.llm import model_links
    from texclaim.sources.global_cache import GlobalCache

    verifier = make_verifier(Settings(model=model))
    link_cache = GlobalCache(paths.global_cache_dir(None))
    cache = GlobalCache(work / f"cache_b{batch}")
    plan = [(f, model) for f in dv.FRAMING_ORDER]
    out = {"model": model, "batch": batch, "llm": llm, "date": datetime.now(UTC).isoformat(),
           "prompt_version": dv.VERIFY_PROMPT_VERSION, "framings": list(dv.FRAMING_ORDER),
           "papers": {}}  # fmt: skip
    total_calls = 0
    for name in NAMES:
        conn = open_db(work / name)
        try:
            sents = dd.sentences(conn)
            links = dd.detect(conn, work / name, evidence_setting="auto")
            if llm:
                extra, _c, _u = model_links(sents, links, verifier, link_cache, model=model)
                links = dd.merge(links + extra, sents)
            todo = dv.candidates(links, set())
            results, stats = dv.run_checks([ln.pair for ln in todo], sents, plan,
                                           {model: verifier}, cache, batch=batch,
                                           concurrency=concurrency)  # fmt: skip
            total_calls += stats.calls
            lines, first = _claim_lines(conn), _first(conn)
        finally:
            conn.close()
        gold = load_gold(name)
        rows = []
        for ln in todo:
            dl, pl = lines.get(ln.dependent, set()), lines.get(ln.premise, set())
            hit = next((g for g in gold if g["dependent"] in dl and g["premise"] in pl), None)
            rev = next((g for g in gold if g["dependent"] in pl and g["premise"] in dl), None)
            rows.append({
                "dependent": first.get(ln.dependent), "premise": first.get(ln.premise),
                "kind": ln.kind, "status": ln.status, "methods": ln.detail.get("methods",
                                                                              [ln.method]),
                "gold": None if hit is None else {k: hit[k] for k in ("dependent", "premise",
                                                                      "kind", "required")},
                "gold_reverse": rev is not None,
                "checks": results.get(ln.pair),
            })  # fmt: skip
        out["papers"][name] = {"rows": rows, "calls": stats.calls, "cached": stats.cached}
        print(f"{name}: {len(rows)} candidates, {stats.calls} calls, {stats.cached} cached",
              flush=True)  # fmt: skip
    link_cache.close()
    cache.close()
    RESULTS.mkdir(exist_ok=True)
    safe = model.replace("/", "_").replace(":", "_")
    path = RESULTS / (
        f"{datetime.now(UTC):%Y-%m-%d}-verify-p{dv.VERIFY_PROMPT_VERSION}-{safe}-b{batch}.json"
    )
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {path} ({total_calls} calls)")
    return path


# ---- scoring -------------------------------------------------------------------------------------
def _ratio(k: int, n: int) -> dict:
    return {"value": round(k / n, 4) if n else None, "k": k, "n": n}


def _fmt(r: dict) -> str:
    return "n/a" if r["value"] is None else f"{r['value']:.2f} ({r['k']}/{r['n']})"


def decide(row: dict, framings: tuple[str, ...], min_conf: str | None = None) -> tuple[str, str]:
    """(status, kind) of a candidate under a configuration."""
    by = {c["framing"]: c for c in row["checks"] if c}
    checks = [by.get(f) for f in framings]
    if min_conf and any(c and c["confidence"] == "low" for c in checks):
        if all(c and c["direction"] == "forward" for c in checks):
            return "suggested", row["kind"]
    outcome, kind = dv.consensus(checks)
    if outcome == "verified":
        return "active", kind or row["kind"]
    if outcome == "rejected":
        return "rejected", row["kind"]
    return "suggested", row["kind"]


def score(
    raw: dict, framings: tuple[str, ...] | None, min_conf: str | None = None, free: bool = False
) -> dict:
    """framings None = the detectors' own statuses (no checks)."""
    out = {"papers": {}, "by_method": {}}
    all_rows = []
    required = 0
    found: set[tuple[str, int, int]] = set()
    per_method: dict[str, dict] = {}
    rejected_good = rejected = 0
    kind_ok = kind_n = 0
    for name, data in raw["papers"].items():
        gold = load_gold(name)
        required += sum(1 for g in gold if g["required"])
        rows = []
        for r in data["rows"]:
            if free and set(r["methods"]) <= {"model"}:
                continue  # only the model proposed it: not a candidate without --llm
            if framings is None:
                st, kind = r["status"], r["kind"]
            else:
                st, kind = decide(r, framings, min_conf)
            rows.append({**r, "status": st, "kind": kind})
            if st == "rejected":
                rejected += 1
                rejected_good += bool(r["gold"])
            for m in r["methods"]:
                pm = per_method.setdefault(m, {"active": 0, "good": 0, "candidates": 0,
                                               "cand_good": 0, "found": set()})  # fmt: skip
                pm["candidates"] += 1
                pm["cand_good"] += bool(r["gold"])
                if st == "active":
                    pm["active"] += 1
                    pm["good"] += bool(r["gold"])
                    if r["gold"] and r["gold"]["required"]:
                        pm["found"].add((name, r["gold"]["dependent"], r["gold"]["premise"]))
            if st == "active" and r["gold"]:
                kind_n += 1
                kind_ok += kind in r["gold"]["kind"]
                if r["gold"]["required"]:
                    found.add((name, r["gold"]["dependent"], r["gold"]["premise"]))
        out["papers"][name] = {"rows": rows}
        all_rows += rows
    act = [r for r in all_rows if r["status"] == "active"]
    out["active"] = {"precision": _ratio(sum(bool(r["gold"]) for r in act), len(act)),
                     "recall": _ratio(len(found), required)}  # fmt: skip
    out["rejected"] = {"links": rejected, "correct_links_rejected": rejected_good}
    out["kind_accuracy"] = _ratio(kind_ok, kind_n)
    for m, pm in sorted(per_method.items()):
        out["by_method"][m] = {
            "candidates": pm["candidates"], "candidate_precision": _ratio(pm["cand_good"],
                                                                          pm["candidates"]),
            "precision": _ratio(pm["good"], pm["active"]),
            "recall": _ratio(len(pm["found"]), required),
        }  # fmt: skip
    return out


def overprop(scored: dict) -> dict:
    import overprop as op

    run = {"papers": {}}
    for name, d in scored["papers"].items():
        rows = []
        for r in d["rows"]:
            rows.append({"dependent": r["dependent"], "premise": r["premise"], "kind": r["kind"],
                         "status": r["status"], "gold": r["gold"]})  # fmt: skip
        run["papers"][name] = {"rows": rows}
    m = op.measure(run, statuses=("active",))
    t = m["totals"]
    t["share"] = round(t["wrong"] / t["capped"], 4) if t["capped"] else 0.0
    return m


CONFIGS = [((f,),) for f in dv.FRAMING_ORDER] + [
    (c,) for n in (2, 3) for c in itertools.combinations(dv.FRAMING_ORDER, n)
]


def analyse(paths: list[Path], free: bool = False) -> str:
    lines = []
    for path in paths:
        raw = json.loads(path.read_text(encoding="utf-8"))
        n = sum(
            1
            for p in raw["papers"].values()
            for r in p["rows"]
            if not (free and set(r["methods"]) <= {"model"})
        )
        calls = sum(p["calls"] for p in raw["papers"].values())
        lines += [f"### {raw['model']}, {raw['batch']} link(s) per request "
                  f"({n} candidates, {calls} calls for 3 framings, {raw['date'][:10]})", "",
                  "| Checks | Low confidence | Verified precision | Verified recall | Kind "
                  "accuracy | Rejected (of them correct) | Capped | Wrongly capped | Missed |",
                  "| " + " | ".join(["---"] * 9) + " |"]  # fmt: skip
        rows = [("detectors only (no checks)", None, None)]
        for (fr,) in CONFIGS:
            rows.append((" + ".join(fr), fr, None))
            if len(fr) >= 2:
                rows.append((" + ".join(fr), fr, "low"))
        for label, fr, mc in rows:
            s = score(raw, fr, mc, free)
            o = overprop(s)["totals"]
            lines.append(
                f"| {label} | {'excluded' if mc else ('-' if fr is None else 'counted')} | "
                f"{_fmt(s['active']['precision'])} | {_fmt(s['active']['recall'])} | "
                f"{_fmt(s['kind_accuracy'])} | "
                f"{s['rejected']['links']} ({s['rejected']['correct_links_rejected']}) | "
                f"{o['capped']} | {o['wrong']} ({o['share']:.0%}) | {o['missed']} of "
                f"{o['gold_capped']} |"
            )
        lines.append("")
    return "\n".join(lines)


def per_method_table(path: Path, framings: tuple[str, ...], free: bool = False) -> str:
    raw = json.loads(path.read_text(encoding="utf-8"))
    base = score(raw, None, None, free)
    s = score(raw, framings, None, free)
    lines = [
        "| Detector | Candidates | Candidates correct | Active before (precision) | "
        "Verified precision | Verified recall |",
        "| " + " | ".join(["---"] * 6) + " |",
    ]
    for m, x in s["by_method"].items():
        b = base["by_method"][m]
        lines.append(
            f"| {m} | {x['candidates']} | {_fmt(x['candidate_precision'])} | "
            f"{_fmt(b['precision'])} | {_fmt(x['precision'])} | {_fmt(x['recall'])} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--work", type=Path, required=True)
    c.add_argument("--model", required=True)
    c.add_argument("--batch", type=int, default=1)
    c.add_argument("--llm", action="store_true", help="also model links as candidates")
    c.add_argument("--concurrency", type=int, default=4)
    a = sub.add_parser("analyse")
    a.add_argument("files", nargs="*", type=Path)
    a.add_argument("--free", action="store_true", help="only candidates of the free detectors")
    a.add_argument("--by-method", default="rests,if_false",
                   help="framings of the per-detector table")  # fmt: skip
    args = ap.parse_args(argv)
    if args.cmd == "collect":
        collect(args.work, args.model, args.batch, args.llm, args.concurrency)
        return 0
    files = args.files or sorted(RESULTS.glob("*-verify-*.json"))
    print(analyse(files, args.free))
    for f in files:
        print(f"\nPer detector, {f.name}, checks {args.by_method}:\n")
        print(per_method_table(f, tuple(args.by_method.split(",")), args.free))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
