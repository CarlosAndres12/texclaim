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


def dev_negatives(conn, folder: Path, name: str, target: int) -> list[tuple[str, str, str]]:
    """Hard negatives of a development paper by the held-out rule (evals/holdout/build.py
    `negatives`, with no labeler decoys): reversed gold links, same-number, same-topic and
    transitive non-links; `target` pairs at most. Deterministic per paper."""
    sys.path.insert(0, str(ROOT / "evals" / "holdout"))
    import anchors
    import build

    idx = anchors.Index(anchors.load_claims(folder / ".texclaim" / "state.db"))
    gold, req = set(), set()
    for ln in (
        (ROOT / "evals" / "holdout" / "dev" / f"{name}.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ):
        if not ln.strip():
            continue
        g = json.loads(ln)
        d, p = idx.end(g["dependent"]), idx.end(g["premise"])
        if d is None or p is None or d.key == p.key:
            continue
        gold.add((d.key, p.key))
        if g["required"]:
            req.add((d.key, p.key))
    old = build.NEG_TARGET
    build.NEG_TARGET = target
    try:
        negs = build.negatives(idx, gold, req, [], name)
    finally:
        build.NEG_TARGET = old
    out = []
    for n in negs:
        d, p = idx.end(n["dependent"]), idx.end(n["premise"])
        if d is not None and p is not None and d.key != p.key:
            out.append((d.key, p.key, n["type"]))
    return out


def collect(work: Path, model: str, batch: int, llm: bool, concurrency: int,
            tag: str = "", seed: int | None = None, links_from: str | None = None,
            negatives: int = 0, framings: tuple[str, ...] | None = None,
            candidates_from: Path | None = None) -> Path:  # fmt: skip
    """Ask every candidate link (and, with `negatives`, that many hard negatives per paper)
    with every framing. `tag` names a fresh collection: its own answer cache
    (`DIR/cache_<tag>`) and its own model-link cache (`DIR/links_<tag>`, or the one of
    `links_from`, so two collections can share their candidates); without a tag the global
    cache holds the model links, as before. `seed` shuffles the links (and so the batches).
    `candidates_from` (an earlier collection's JSON) asks exactly that collection's candidates,
    so two collections (another prompt, another model) answer the same links."""
    import random

    from texclaim import paths
    from texclaim.check import make_verifier
    from texclaim.config import Settings
    from texclaim.db.state_store import open_db
    from texclaim.deps import detect as dd
    from texclaim.deps.llm import model_links
    from texclaim.sources.global_cache import GlobalCache

    verifier = make_verifier(Settings(model=model))
    if tag:
        link_cache = GlobalCache(work / f"links_{links_from or tag}")
        cache = GlobalCache(work / f"cache_{tag}")
    else:
        link_cache = GlobalCache(paths.global_cache_dir(None))
        cache = GlobalCache(work / f"cache_b{batch}")
    framings = tuple(framings or dv.FRAMING_ORDER)
    plan = [(f, model) for f in framings]
    out = {"model": model, "batch": batch, "llm": llm, "date": datetime.now(UTC).isoformat(),
           "prompt_version": dv.VERIFY_PROMPT_VERSION, "framings": list(framings),
           "tag": tag, "seed": seed, "links_from": links_from, "papers": {}}  # fmt: skip
    total_calls = 0
    rng = random.Random(seed)
    source = json.loads(candidates_from.read_text(encoding="utf-8")) if candidates_from else None
    if source is not None:
        out["candidates_from"] = candidates_from.name
    for name in NAMES:
        conn = open_db(work / name)
        try:
            sents = dd.sentences(conn)
            if source is not None:
                at_line: dict[int, str] = {}  # a sentence or caption before a table header row
                for r in conn.execute("SELECT claim_key, line_start, unit_kind FROM claims "
                                      "ORDER BY unit_kind = 'table_row', claim_pk"):  # fmt: skip
                    at_line.setdefault(r["line_start"], r["claim_key"])
                todo = [dd.Link(at_line[r["dependent"]], at_line[r["premise"]], r["kind"],
                                r["methods"][0], r["status"], None, {"methods": r["methods"]})
                        for r in source["papers"][name]["rows"]]  # fmt: skip
            else:
                links = dd.detect(conn, work / name, evidence_setting="auto")
                if llm:
                    extra, _c, _u = model_links(sents, links, verifier, link_cache, model=model)
                    links = dd.merge(links + extra, sents)
                todo = dv.candidates(links, set())
            negs = dev_negatives(conn, work / name, name, negatives) if negatives else []
            taken = {ln.pair for ln in todo}
            negs = [x for x in negs if (x[0], x[1]) not in taken]
            pairs = [ln.pair for ln in todo] + [(d, p) for d, p, _t in negs]
            if seed is not None:
                rng.shuffle(pairs)
            results, stats = dv.run_checks(pairs, sents, plan, {model: verifier}, cache,
                                           batch=batch, concurrency=concurrency)  # fmt: skip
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
        neg_rows = [{"dependent": first.get(d), "premise": first.get(p), "type": t,
                     "checks": results.get((d, p))} for d, p, t in negs]  # fmt: skip
        out["papers"][name] = {"rows": rows, "negatives": neg_rows, "calls": stats.calls,
                               "cached": stats.cached}  # fmt: skip
        print(f"{name}: {len(rows)} candidates, {stats.calls} calls, {stats.cached} cached",
              flush=True)  # fmt: skip
    link_cache.close()
    cache.close()
    RESULTS.mkdir(exist_ok=True)
    safe = model.replace("/", "_").replace(":", "_")
    suffix = f"-{tag}" if tag else ""
    path = RESULTS / (
        f"{datetime.now(UTC):%Y-%m-%d}-verify-p{dv.VERIFY_PROMPT_VERSION}-{safe}-b{batch}"
        f"{suffix}.json"
    )
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {path} ({total_calls} calls)")
    return path


# ---- scoring -------------------------------------------------------------------------------------
def _ratio(k: int, n: int) -> dict:
    return {"value": round(k / n, 4) if n else None, "k": k, "n": n}


def _fmt(r: dict) -> str:
    return "n/a" if r["value"] is None else f"{r['value']:.2f} ({r['k']}/{r['n']})"


def _by_framing(row: dict) -> dict[str, dict]:
    """A row's answers by framing; a joined row (`join`) names them framing@tag."""
    return {c.get("slot") or c["framing"]: c for c in row["checks"] or [] if c}


def decide(row: dict, framings: tuple[str, ...], min_conf: str | None = None,
           tiebreak: str | None = None) -> tuple[str, str]:  # fmt: skip
    """(status, kind) of a candidate under a configuration; `tiebreak` names the framing that
    decides a forward/none split of two checks (PLAN_LINKS L3)."""
    by = _by_framing(row)
    checks = [by.get(f) for f in framings]
    if min_conf and any(c and c["confidence"] == "low" for c in checks):
        if all(c and c["direction"] == "forward" for c in checks):
            return "suggested", row["kind"]
    tb = by.get(tiebreak) if tiebreak else None
    outcome, kind = dv.consensus(checks, tiebreak=tb)
    if outcome == "verified":
        return "active", kind or row["kind"]
    if outcome == "rejected":
        return "rejected", row["kind"]
    return "suggested", row["kind"]


def score(
    raw: dict,
    framings: tuple[str, ...] | None,
    min_conf: str | None = None,
    free: bool = False,
    tiebreak: str | None = None,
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
                st, kind = decide(r, framings, min_conf, tiebreak)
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
    out["wrong_verified"] = sorted((n, r["dependent"], r["premise"]) for n, d in
                                   out["papers"].items() for r in d["rows"]
                                   if r["status"] == "active" and not r["gold"])  # fmt: skip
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


# ---- L3: run-to-run variation, tie-break, second model -------------------------------------------
L3_CONFIGS = [
    ("two checks (if_false + rests, the default)", ("if_false", "rests"), None),
    ("two checks + tie-break (reviewer)", ("if_false", "rests"), "reviewer"),
    ("one check (if_false)", ("if_false",), None),
    ("all three must agree", ("if_false", "rests", "reviewer"), None),
]


def _key(name: str, r: dict) -> tuple:
    return (name, r["dependent"], r["premise"])


def specificity(raw: dict, framings: tuple[str, ...], tiebreak: str | None = None) -> dict:
    """Hard negatives (collected with --negatives) the configuration does not verify."""
    n = ok = 0
    for d in raw["papers"].values():
        for r in d.get("negatives") or []:
            n += 1
            st, _k = decide({**r, "kind": "derives"}, framings, None, tiebreak)
            ok += st != "active"
    return _ratio(ok, n)


def variation(paths: list[Path], free: bool = False, configs=None) -> str:
    """Run-to-run variation of fresh collections of the same questions (PLAN_LINKS L3, C5):
    per configuration and run, verified precision and recall, wrong verified links and the
    over-propagation measure; across runs, the spread and the flip rate (share of candidates
    present in every run whose answer or status differs between runs)."""
    configs = configs or L3_CONFIGS
    raws = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
    lines = [f"Runs: {', '.join(p.name for p in paths)}", ""]
    common = None
    for raw in raws:
        keys = {_key(n, r) for n, d in raw["papers"].items() for r in d["rows"]
                if not (free and set(r["methods"]) <= {"model"})}  # fmt: skip
        common = keys if common is None else common & keys
    common = common or set()
    lines += [f"Candidates in every run: {len(common)}", "",
              "| Framing | Answers that differ between runs (direction) | Kind differs |",
              "| --- | --- | --- |"]  # fmt: skip
    index = [{_key(n, r): r for n, d in raw["papers"].items() for r in d["rows"]}
             for raw in raws]  # fmt: skip
    for f in raws[0]["framings"]:
        flip = kflip = n = 0
        for k in common:
            ans = [_by_framing(ix[k]).get(f) for ix in index]
            if any(a is None for a in ans):
                continue
            n += 1
            flip += len({a["direction"] for a in ans}) > 1
            kflip += len({a["kind"] for a in ans}) > 1
        lines.append(f"| {f} | {_fmt(_ratio(flip, n))} | {_fmt(_ratio(kflip, n))} |")
    lines += ["", "| Configuration | Run | Verified | Precision | Recall | Wrong verified | "
              "Capped | Wrongly capped | Missed caps | Verified in some runs only |",
              "| " + " | ".join(["---"] * 10) + " |"]  # fmt: skip
    for label, fr, tb in configs:
        statuses = []
        recalls = []
        for i, raw in enumerate(raws, start=1):
            s = score(raw, fr, None, free, tb)
            o = overprop(s)["totals"]
            st = {_key(n, r): r["status"] for n, d in s["papers"].items() for r in d["rows"]}
            statuses.append(st)
            recalls.append(s["active"]["recall"]["value"] or 0.0)
            act = s["active"]["precision"]["n"]
            lines.append(f"| {label} | {i} | {act} | {_fmt(s['active']['precision'])} | "
                         f"{_fmt(s['active']['recall'])} | {len(s['wrong_verified'])} | "
                         f"{o['capped']} | {o['wrong']} | {o['missed']} of {o['gold_capped']} | "
                         "|")  # fmt: skip
        differ = sum(1 for k in common if len({st.get(k) == "active" for st in statuses}) > 1)
        lines.append(f"| {label} | spread | | | {min(recalls):.2f}-{max(recalls):.2f} "
                     f"({max(recalls) - min(recalls):.2f}) | | | | | "
                     f"{_fmt(_ratio(differ, len(common)))} |")  # fmt: skip
    neg = [r for r in raws if any(d.get("negatives") for d in r["papers"].values())]
    if neg:
        lines += ["", "| Configuration | Run | Specificity on hard negatives |",
                  "| --- | --- | --- |"]  # fmt: skip
        for label, fr, tb in configs:
            for raw in neg:
                lines.append(f"| {label} | {raw.get('tag') or raw['date'][:10]} | "
                             f"{_fmt(specificity(raw, fr, tb))} |")  # fmt: skip
    return "\n".join(lines)


def join(a: dict, b: dict, tag_a: str, tag_b: str) -> dict:
    """Two collections of the same links (same candidates and negatives, another model or
    prompt) as one, each answer named framing@tag, for mixed configurations."""
    out = {**a, "framings": [f"{f}@{t}" for t, r in ((tag_a, a), (tag_b, b))
                             for f in r["framings"]], "papers": {}}  # fmt: skip

    def named(checks, tag):
        return [None if c is None else {**c, "slot": f"{c['framing']}@{tag}"}
                for c in checks or []]  # fmt: skip

    for name, pa in a["papers"].items():
        pb = b["papers"].get(name) or {"rows": [], "negatives": []}
        out["papers"][name] = {"calls": pa["calls"] + pb.get("calls", 0)}
        for part in ("rows", "negatives"):
            ib = {(r["dependent"], r["premise"]): r for r in pb.get(part) or []}
            rows = []
            for r in pa.get(part) or []:
                o = ib.get((r["dependent"], r["premise"]))
                if o is None:
                    continue
                rows.append({**r, "checks": named(r["checks"], tag_a)
                             + named(o["checks"], tag_b)})  # fmt: skip
            out["papers"][name][part] = rows
    return out


def independence(joined: dict, f1: str, f2: str) -> dict:
    """On wrong items (hard negatives and candidates not in the gold): P(check 2 says forward |
    check 1 says forward) against P(check 2 says forward), for the slots f1 and f2.
    "Independent enough" when the first is at most 1.5 times the second (PLAN_LINKS L3)."""
    both = one = two = n = 0
    for d in joined["papers"].values():
        items = list(d.get("negatives") or []) + [r for r in d["rows"] if not r["gold"]]
        for r in items:
            by = _by_framing(r)
            a, b = by.get(f1), by.get(f2)
            if a is None or b is None:
                continue
            n += 1
            fa, fb = a["direction"] == "forward", b["direction"] == "forward"
            one += fa
            two += fb
            both += fa and fb
    cond = both / one if one else None
    marg = two / n if n else None
    ratio = (cond / marg) if cond is not None and marg else None
    return {"items": n, "check1_accepts": one, "check2_accepts": two, "both": both,
            "p2_given_1": cond, "p2": marg, "ratio": ratio,
            "independent_enough": ratio is not None and ratio <= 1.5}  # fmt: skip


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
    c.add_argument("--tag", default="", help="a fresh collection: its own caches")
    c.add_argument("--seed", type=int, default=None, help="shuffle the links and batches")
    c.add_argument("--links-from", default=None, help="reuse the model links of this tag")
    c.add_argument("--negatives", type=int, default=0, help="hard negatives per paper")
    c.add_argument("--framings", default=None, help="comma-separated (default: all three)")
    c.add_argument("--candidates-from", type=Path, default=None,
                   help="ask the candidates of this earlier collection (JSON)")  # fmt: skip
    v = sub.add_parser("variation", help="run-to-run variation of fresh collections")
    v.add_argument("files", nargs="+", type=Path)
    v.add_argument("--free", action="store_true")
    a = sub.add_parser("analyse")
    a.add_argument("files", nargs="*", type=Path)
    a.add_argument("--free", action="store_true", help="only candidates of the free detectors")
    a.add_argument("--by-method", default="rests,if_false",
                   help="framings of the per-detector table")  # fmt: skip
    args = ap.parse_args(argv)
    if args.cmd == "collect":
        collect(args.work, args.model, args.batch, args.llm, args.concurrency, args.tag,
                args.seed, args.links_from, args.negatives,
                tuple(args.framings.split(",")) if args.framings else None,
                args.candidates_from)  # fmt: skip
        return 0
    if args.cmd == "variation":
        print(variation(args.files, args.free))
        return 0
    files = args.files or sorted(RESULTS.glob("*-verify-*.json"))
    print(analyse(files, args.free))
    for f in files:
        print(f"\nPer detector, {f.name}, checks {args.by_method}:\n")
        print(per_method_table(f, tuple(args.by_method.split(",")), args.free))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
