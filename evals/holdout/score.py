"""Score one frozen link-check configuration on the sealed held-out set (PLAN_LINKS.md §4, §6).

    python evals/holdout/score.py CONFIG.json [--runs 3] [--burn]

CONFIG is a JSON file naming the configuration and its settings, for example

    {"name": "primary", "model": "cli:codex/gpt-6-luna",
     "dependencies": {"detect": "free", "verify": "model", "verify_checks": 2, "verify_batch": 8},
     "llm": false}

`dependencies` overrides texclaim's `[dependencies]` settings; `llm: true` also asks the model
for links (`links detect --llm`). The configuration hash is the SHA-256 of the canonical JSON and
the link-check prompt version; a second run of the same hash is refused unless `--burn` is given.
Every run is appended to `evals/holdout/LEDGER.md` (date, configuration hash, manifest hash, run
count, git commit, CLI version and model).

For each fresh run (`--runs`, default 3) and each document (natural, real and stress strata):
copy its checked work folder, run the configuration's link detection and blind checks with a
cache folder of the run (deleted afterwards), send its sealed hard negatives to the same checks,
and map the gold quote anchors to the statements (unmatched ends are counted as unreachable).
Per-link rows are written only inside the sealed folder (`runs/<hash>/`). The terminal gets
aggregate tables only: no sentence text, no per-link row.

Metrics (decision strata natural + real; stress reported apart, as diagnostics), pooled over
documents with a document-level (cluster) bootstrap of 10,000 draws, the Wilson interval on the
pooled counts, the per-document range and the leave-one-document-out minimum:

- precision of the links that cascade (active, kind repeats/restates/derives): strict (required
  gold) and lenient (required or acceptable);
- verified recall: required gold links among them;
- specificity: hard negatives the checks do not verify;
- over-propagation: every gold premise and every premise of a cascading link is made False in
  turn (all other statements supported); a statement is wrongly capped when no chain of gold
  links (with any-groups) connects it; per cap = wrongly capped / capped; per wrong link = wrongly
  capped statements per cascading link that is not in the gold;
- missed-cap rate: statements a chain of required gold links caps that the cascade does not;
- review recall: gold caps that are capped or shown under "may rest on this" (dependents, one hop
  from the False statement or a capped one, over suggested links and links the checks did not
  confirm);
- `repeats` precision, the kind confusion matrix and direction errors (a cascading link whose
  reverse is the gold link);
- with `--recheck-sample N` (default 10): over-propagation after the automatic re-check, on N
  sampled False premises per document that cap something (each a `texclaim check --recheck
  cascaded` on a copy, with the premise marked False);
- model calls, cost and time per document, and the link checks' share of a run's model calls
  (the full check's calls are read from the work folder's report).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(HERE))

import stats  # noqa: E402
from anchors import Index, load_claims  # noqa: E402

DEFAULT_ROOT = Path(os.environ.get("TEXCLAIM_HOLDOUT") or Path.home() / "texclaim-holdout")
CAPPING = ("derives", "restates", "repeats")
DECISION = ("natural", "real")
DIAGNOSTIC = ("stress",)
CHECK_CONFIG_HEAD = "# written by evals/holdout/score.py for one configuration\n"


# ---- configuration, manifest and ledger --------------------------------------------------------
def config_hash(cfg: dict) -> str:
    from texclaim.deps.verify import VERIFY_PROMPT_VERSION

    canon = json.dumps(cfg, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(f"{canon}\nverify_prompt_version={VERIFY_PROMPT_VERSION}".encode()
                          ).hexdigest()  # fmt: skip


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_manifest(root: Path, manifest: Path) -> str:
    """The manifest's hash, after checking that every sealed file it lists is unchanged."""
    bad = []
    for ln in manifest.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        h, rel = ln.split(None, 1)
        rel = rel.strip()
        if rel.startswith("sealed/"):
            p = root / rel[len("sealed/") :]
        elif rel.startswith("frozen/"):
            p = HERE / rel[len("frozen/") :]
        else:
            continue
        if not p.is_file() or sha256(p) != h:
            bad.append(rel)
    if bad:
        raise SystemExit(f"{len(bad)} sealed or frozen file(s) differ from the manifest; refusing")
    return sha256(manifest)


def ledger_runs(ledger: Path, chash: str) -> int:
    if not ledger.exists():
        return 0
    return sum(1 for ln in ledger.read_text(encoding="utf-8").splitlines()
               if ln.startswith("|") and f"`{chash[:16]}`" in ln)  # fmt: skip


LEDGER_HEAD = """# Ledger of the held-out link set

Appended by `evals/holdout/score.py` itself, one line per scoring of a configuration. A second
scoring of the same configuration hash is refused unless `--burn` is given (and then recorded).

| Date (UTC) | Configuration | Hash | Manifest | Runs | Burn | Commit | Model | CLI |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
"""


def append_ledger(ledger: Path, cfg: dict, chash: str, mhash: str, runs: int, burn: bool,
                  model_ids: str) -> None:  # fmt: skip
    if not ledger.exists():
        ledger.write_text(LEDGER_HEAD, encoding="utf-8")
    try:
        commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                                capture_output=True, text=True).stdout.strip()  # fmt: skip
    except OSError:
        commit = "?"
    from texclaim import __version__

    line = (f"| {datetime.now(UTC):%Y-%m-%d %H:%M} | {cfg.get('name', '?')} | `{chash[:16]}` | "
            f"`{mhash[:16]}` | {runs} | {'yes' if burn else 'no'} | {commit or '?'} | "
            f"{model_ids} | {__version__} |\n")  # fmt: skip
    with ledger.open("a", encoding="utf-8") as f:
        f.write(line)


# ---- documents ------------------------------------------------------------------------------
def documents(root: Path, strata: tuple[str, ...]) -> list[tuple[str, str]]:
    out = []
    for p in sorted((root / "meta").glob("*.json")):
        m = json.loads(p.read_text(encoding="utf-8"))
        if (
            m.get("stratum") in strata
            and (root / "work" / p.stem / "texclaim_report.json").exists()
        ):
            out.append((p.stem, m["stratum"]))
    return out


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_config(folder: Path, cfg: dict) -> None:
    """The document's paper config: the configuration's [dependencies] settings only."""
    import tomllib  # noqa: F401 - the file must stay valid TOML

    lines = [CHECK_CONFIG_HEAD, "[dependencies]"]
    dep = dict(cfg.get("dependencies") or {})
    # The scorer measures the link checks themselves, so the product's measured-model gate
    # (a verified link stays suggested when its check model is not on the measured list) must
    # not hide them: the configuration's own check models count as trusted here.
    models = [cfg.get("model"), dep.get("verify_model"), *(dep.get("verify_models") or [])]
    trusted = list(dep.get("trusted_models") or [])
    dep["trusted_models"] = trusted + [m for m in models if m and m not in trusted]
    # The scorer measures what the checks would let cascade, so the product default that holds
    # every automatic link for a person (auto_cascade = confirmed) is turned off here.
    dep.setdefault("auto_cascade", "checked")
    for k, v in sorted(dep.items()):
        lines.append(f"{k} = {json.dumps(v)}")
    (folder / ".texclaim").mkdir(exist_ok=True)
    (folder / ".texclaim" / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- the cascade over a set of links -------------------------------------------------------------
def capped(nodes: set[str], links: list[tuple[str, str, str, str | None]], false: str) -> set[str]:
    from texclaim.deps import cascade as cc

    claims = [cc.ClaimIn(k, k, k, None) for k in sorted(nodes | {false})]
    units = {k: [cc.UnitIn("@self", cc.S)] for k in nodes | {false}}
    lk = [cc.LinkIn(d, p, k, g) for d, p, k, g in links if d != p]
    out = cc.compute(claims, units, {false: cc.C}, lk)
    return {k for k, s in out.items() if k != false and s.effective != cc.S}


def one_hop(pairs: list[tuple[str, str]], sources: set[str]) -> set[str]:
    return {d for d, p in pairs if p in sources}


# ---- one document in one run --------------------------------------------------------------
def score_doc(root: Path, doc: str, run_dir: Path, cfg: dict, cache: Path,
              recheck_sample: int, seed: int) -> tuple[dict, list[dict]]:  # fmt: skip
    from texclaim.check import make_verifier
    from texclaim.config import load_settings
    from texclaim.db.state_store import open_db
    from texclaim.deps import detect as dd
    from texclaim.deps import service as ls
    from texclaim.sources.global_cache import GlobalCache

    folder = run_dir / "docs" / doc
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(root / "work" / doc, folder,
                    ignore=shutil.ignore_patterns("logs", "*.lock"))  # fmt: skip
    write_config(folder, cfg)
    os.environ["TEXCLAIM_CACHE_DIR"] = str(cache)
    settings = load_settings(folder, cli={"model": cfg.get("model")})
    t0 = time.perf_counter()
    st = ls.detect(folder, settings, llm=bool(cfg.get("llm")))
    secs = time.perf_counter() - t0
    rep = json.loads((folder / "texclaim_report.json").read_text(encoding="utf-8"))
    full = json.loads((root / "work" / doc / "texclaim_report.json").read_text(encoding="utf-8"))
    idx = Index(load_claims(folder / ".texclaim" / "state.db"))

    # gold
    gold: dict[tuple[str, str], dict] = {}
    unreachable = 0
    for g in read_jsonl(root / "gold" / f"{doc}.jsonl"):
        d, p = idx.end(g["dependent"]), idx.end(g["premise"])
        unreachable += (d is None) + (p is None)
        if d is None or p is None or d.key == p.key:
            continue
        cur = gold.get((d.key, p.key))
        if cur is None or (g["required"] and not cur["required"]):
            gold[(d.key, p.key)] = g
    req = {k for k, g in gold.items() if g["required"]}

    # links found
    links = rep.get("links") or []
    casc = [x for x in links if x["status"] == "active" and x["kind"] in CAPPING]
    others = [x for x in links if x["kind"] in CAPPING and x["status"] in ("suggested", "rejected")
              and x.get("origin", "auto") == "auto"]  # fmt: skip
    rows = []
    for x in links:
        pair = (x["dependent"], x["premise"])
        g = gold.get(pair)
        rows.append({"doc": doc, "type": "link", "dependent": pair[0], "premise": pair[1],
                     "kind": x["kind"], "status": x["status"], "method": x.get("method"),
                     "group": x.get("group"),
                     "gold": None if g is None else ("required" if g["required"] else "acceptable"),
                     "gold_kind": None if g is None else g["kind"],
                     "reverse_in_gold": (pair[1], pair[0]) in gold})  # fmt: skip

    # hard negatives through the same checks
    neg_pairs, neg_lost = [], 0
    for n in read_jsonl(root / "negatives" / f"{doc}.jsonl"):
        d, p = idx.end(n["dependent"]), idx.end(n["premise"])
        if d is None or p is None or d.key == p.key:
            neg_lost += 1
            continue
        neg_pairs.append((d.key, p.key, n.get("type", "?")))
    neg_calls = 0
    neg_verified: set[tuple[str, str]] = set()
    if neg_pairs:
        conn = open_db(folder)
        gcache = GlobalCache(cache)
        try:
            sents = dd.sentences(conn)
            verifier = None
            if settings.model:
                try:
                    verifier = make_verifier(settings)
                except Exception:  # noqa: BLE001 - no verifier: only cached checks count
                    verifier = None
            nl = [dd.Link(d, p, "derives", "model", "suggested") for d, p, _t in neg_pairs]
            nl, vst = ls.verify_links(nl, sents, folder, settings, verifier=verifier, cache=gcache,
                                      allow_calls=verifier is not None, force=False)  # fmt: skip
            neg_calls = vst.calls if vst else 0
            neg_verified = {ln.pair for ln in nl if ln.status == "active"}
            if vst is None:  # checks off: specificity is not measured
                neg_pairs = []
        finally:
            gcache.close()
            conn.close()
    for d, p, t in neg_pairs:
        rows.append({"doc": doc, "type": "negative", "negative_type": t, "dependent": d,
                     "premise": p, "verified": (d, p) in neg_verified})  # fmt: skip

    # precision, recall, kinds, direction
    cpairs = [(x["dependent"], x["premise"]) for x in casc]
    strict = sum(1 for k in cpairs if k in req)
    lenient = sum(1 for k in cpairs if k in gold)
    found_req = len(req & set(cpairs))
    rep_links = [x for x in casc if x["kind"] == "repeats"]
    rep_ok = sum(1 for x in rep_links
                 if (gold.get((x["dependent"], x["premise"])) or {}).get("kind") == "repeats"
                 )  # fmt: skip
    confusion = Counter()
    for x in casc:
        g = gold.get((x["dependent"], x["premise"]))
        if g is not None:
            confusion[(g["kind"], x["kind"])] += 1
    direction = sum(1 for d, p in cpairs if (d, p) not in gold and (p, d) in gold)

    # over-propagation, missed caps and review recall
    clinks = [(x["dependent"], x["premise"], x["kind"], x.get("group")) for x in casc]
    glinks = [(d, p, g["kind"], g.get("group")) for (d, p), g in gold.items()]
    rlinks = [(d, p, g["kind"], g.get("group")) for (d, p), g in gold.items() if g["required"]]
    opairs = [(x["dependent"], x["premise"]) for x in others]
    nodes = {k for d, p, *_ in clinks + glinks for k in (d, p)}
    premises = sorted({p for _d, p in gold} | {p for _d, p in cpairs})
    o = {"premises": len(premises), "capped": 0, "wrong": 0, "need": 0, "missed": 0, "review": 0}
    capped_by: dict[str, set[str]] = {}
    allowed_by: dict[str, set[str]] = {}
    for p in premises:
        got = capped(nodes, clinks, p)
        ok = capped(nodes, glinks, p)
        need = capped(nodes, rlinks, p)
        may = one_hop(opairs, {p} | got)
        o["capped"] += len(got)
        o["wrong"] += len(got - ok)
        o["need"] += len(need)
        o["missed"] += len(need - got)
        o["review"] += len(need & (got | may))
        capped_by[p], allowed_by[p] = got, ok
    wrong_links = sum(1 for k in cpairs if k not in gold)

    # over-propagation after the automatic re-check (sampled False premises)
    rc = {"sampled": 0, "capped_before": 0, "wrong_before": 0, "capped_after": 0,
          "wrong_after": 0, "calls": 0}  # fmt: skip
    pool = sorted(p for p in premises if capped_by[p])
    if recheck_sample and pool and cfg.get("model"):
        rng = random.Random(f"{seed}:{doc}")
        for p in rng.sample(pool, min(recheck_sample, len(pool))):
            after, calls = recheck_after(folder, p, cfg, cache)
            if after is None:
                continue
            rc["sampled"] += 1
            rc["capped_before"] += len(capped_by[p])
            rc["wrong_before"] += len(capped_by[p] - allowed_by[p])
            rc["capped_after"] += len(after)
            rc["wrong_after"] += len(after - allowed_by[p])
            rc["calls"] += calls

    link_calls = st.get("model_calls") or 0
    res = {
        "statements": len(idx.claims), "gold": len(gold), "required": len(req),
        "unreachable_ends": unreachable, "cascading": len(casc), "strict": strict,
        "lenient": lenient, "found_required": found_req, "negatives": len(neg_pairs),
        "negatives_unreachable": neg_lost, "negatives_rejected": len(neg_pairs) - len(neg_verified),
        "repeats": len(rep_links), "repeats_ok": rep_ok, "direction_errors": direction,
        "confusion": {f"{a}>{b}": n for (a, b), n in confusion.items()},
        "overprop": o, "wrong_links": wrong_links, "recheck": rc,
        "link_calls": link_calls, "negative_calls": neg_calls, "cost": st.get("cost") or 0.0,
        "seconds": round(secs, 1), "check_calls": (full.get("run") or {}).get("llm_calls") or 0,
        "models": sorted(set((full.get("run") or {}).get("models") or [])),
    }  # fmt: skip
    return res, rows


def recheck_after(folder: Path, premise: str, cfg: dict, cache: Path) -> tuple[set | None, int]:
    """Statements capped through `premise` after it is marked False and the automatic re-check
    runs (a full `texclaim check --recheck cascaded` on a copy)."""
    from texclaim.verdicts import service as vs

    tmp = folder.parent / f"{folder.name}.recheck"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(folder, tmp, ignore=shutil.ignore_patterns("logs", "*.lock"))
    try:
        vs.set_verdict(tmp, premise, "false")
        before = json.loads((tmp / "texclaim_report.json").read_text(encoding="utf-8"))
        env = {**os.environ, "TEXCLAIM_CACHE_DIR": str(cache), "PYTHONPATH": str(REPO / "src")}
        cmd = [sys.executable, "-c", "from texclaim.cli import app; app()", "check", str(tmp),
               "--model", cfg["model"], "--internal", "--offline", "--fail-on", "none",
               "--recheck", "cascaded"]  # fmt: skip
        subprocess.run(cmd, capture_output=True, text=True, env=env)
        rep = json.loads((tmp / "texclaim_report.json").read_text(encoding="utf-8"))
        calls = (rep.get("run") or {}).get("llm_calls") or 0
        if (rep.get("run") or {}).get("run_id") == (before.get("run") or {}).get("run_id"):
            calls = 0
        out = {c["key"] for c in rep.get("claims", []) if c["key"] != premise
               and c.get("cap") and premise in (c.get("root") or [])}  # fmt: skip
        return out, calls
    except (OSError, ValueError, KeyError):
        return None, 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---- aggregation ---------------------------------------------------------------------------
def metrics(per: dict[str, dict]) -> dict:
    """Pooled metrics with document intervals for one run over the given documents."""

    def c(fn):
        return stats.cluster({d: fn(r) for d, r in per.items()})

    m = {
        "precision_strict": c(lambda r: (r["strict"], r["cascading"])),
        "precision_lenient": c(lambda r: (r["lenient"], r["cascading"])),
        "verified_recall": c(lambda r: (r["found_required"], r["required"])),
        "specificity": c(lambda r: (r["negatives_rejected"], r["negatives"])),
        "overprop_per_cap": c(lambda r: (r["overprop"]["wrong"], r["overprop"]["capped"])),
        "missed_cap_rate": c(lambda r: (r["overprop"]["missed"], r["overprop"]["need"])),
        "review_recall": c(lambda r: (r["overprop"]["review"], r["overprop"]["need"])),
        "repeats_precision": c(lambda r: (r["repeats_ok"], r["repeats"])),
        "direction_errors": c(lambda r: (r["direction_errors"], r["cascading"])),
        "overprop_after_recheck": c(lambda r: (r["recheck"]["wrong_after"],
                                               r["recheck"]["capped_after"])),
        "overprop_before_recheck_sample": c(lambda r: (r["recheck"]["wrong_before"],
                                                       r["recheck"]["capped_before"])),
        "link_call_share": c(lambda r: (r["link_calls"], r["link_calls"] + r["check_calls"])),
    }  # fmt: skip
    wrong_caps = sum(r["overprop"]["wrong"] for r in per.values())
    wrong_links = sum(r["wrong_links"] for r in per.values())
    m["wrong_caps_per_wrong_link"] = (wrong_caps / wrong_links) if wrong_links else None
    m["wrong_repeats"] = sum(r["repeats"] - r["repeats_ok"] for r in per.values())
    conf = Counter()
    for r in per.values():
        conf.update(r["confusion"])
    m["kind_confusion"] = dict(conf)
    m["totals"] = {k: sum(r[k] for r in per.values())
                   for k in ("statements", "gold", "required", "unreachable_ends", "cascading",
                             "negatives", "negatives_unreachable", "link_calls", "negative_calls",
                             "check_calls")}  # fmt: skip
    m["totals"]["recheck_calls"] = sum(r["recheck"]["calls"] for r in per.values())
    m["totals"]["recheck_sampled"] = sum(r["recheck"]["sampled"] for r in per.values())
    m["totals"]["cost_usd"] = round(sum(r["cost"] for r in per.values()), 4)
    m["totals"]["seconds"] = round(sum(r["seconds"] for r in per.values()), 1)
    m["per_document_mean"] = {
        "link_calls": m["totals"]["link_calls"] / max(1, len(per)),
        "seconds": m["totals"]["seconds"] / max(1, len(per)),
        "cost_usd": m["totals"]["cost_usd"] / max(1, len(per)),
    }
    m["documents"] = len(per)
    return m


ROWS = [
    ("precision_strict", "Precision of cascading links, strict (required gold)", True),
    ("precision_lenient", "Precision of cascading links, lenient (required + acceptable)", True),
    ("verified_recall", "Verified recall (required gold links that cascade)", True),
    ("specificity", "Specificity on hard negatives (not verified)", True),
    ("overprop_per_cap", "Over-propagation per cap (wrongly capped / capped)", False),
    ("missed_cap_rate", "Missed-cap rate", False),
    ("review_recall", "Review recall (capped or 'may rest on this')", True),
    ("repeats_precision", "`repeats` precision", True),
    ("direction_errors", "Direction errors (share of cascading links)", False),
    ("overprop_before_recheck_sample", "Over-propagation on the re-check sample, before", False),
    ("overprop_after_recheck", "Over-propagation on the re-check sample, after re-check", False),
    ("link_call_share", "Link checks' share of a run's model calls", False),
]


def _f(x, d=2) -> str:
    return "n/a" if x is None else f"{x:.{d}f}"


def table(runs: list[dict], title: str) -> str:
    """One aggregate table: every metric per run, and the worst run."""
    out = [f"### {title}", "", "| Metric | " + " | ".join(f"Run {i + 1}" for i in range(len(runs)))
           + " | Worst run | Wilson 95% (worst) | Per-document range (worst) | "
           "Leave-one-out min (worst) |",
           "| " + " | ".join(["---"] * (len(runs) + 5)) + " |"]  # fmt: skip
    for key, label, higher in ROWS:
        cells = [stats.fmt(r[key]) for r in runs]
        vals = [(r[key]["value"], i) for i, r in enumerate(runs) if r[key]["value"] is not None]
        if vals:
            _v, wi = (min if higher else max)(vals)
            w = runs[wi][key]
            wil = w.get("wilson95")
            rng = w.get("range")
            worst = [stats.fmt(w), f"[{_f(wil[0])}, {_f(wil[1])}]" if wil else "n/a",
                     f"{_f(rng[0])}-{_f(rng[1])}" if rng else "n/a",
                     _f(w.get("loo_min"))]  # fmt: skip
        else:
            worst = ["n/a"] * 4
        out.append(f"| {label} | " + " | ".join(cells + worst) + " |")
    out.append("")
    t = [r["totals"] for r in runs]
    out.append("| Count | " + " | ".join(f"Run {i + 1}" for i in range(len(runs))) + " |")
    out.append("| " + " | ".join(["---"] * (len(runs) + 1)) + " |")
    for k in ("statements", "gold", "required", "unreachable_ends", "cascading", "negatives",
              "negatives_unreachable", "link_calls", "negative_calls", "check_calls",
              "recheck_sampled", "recheck_calls", "cost_usd", "seconds"):  # fmt: skip
        out.append(f"| {k} | " + " | ".join(str(x[k]) for x in t) + " |")
    out.append("| wrong `repeats` links | " + " | ".join(str(r["wrong_repeats"]) for r in runs)
               + " |")  # fmt: skip
    out.append("| wrongly capped statements per wrong link | "
               + " | ".join(_f(r["wrong_caps_per_wrong_link"]) for r in runs) + " |")  # fmt: skip
    out.append("")
    conf = Counter()
    for r in runs:
        conf.update(r["kind_confusion"])
    if conf:
        out.append("Kind confusion over all runs (gold kind > found kind): " + ", ".join(
            f"{k} {n}" for k, n in sorted(conf.items())))  # fmt: skip
        out.append("")
    return "\n".join(out)


# ---- main ---------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("config", type=Path)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--burn", action="store_true", help="score a configuration already scored")
    ap.add_argument("--recheck-sample", type=int, default=10)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT, help=argparse.SUPPRESS)
    ap.add_argument("--manifest", type=Path, default=HERE / "MANIFEST.sha256",
                    help=argparse.SUPPRESS)  # fmt: skip
    ap.add_argument("--ledger", type=Path, default=HERE / "LEDGER.md", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    cfg = json.loads(a.config.read_text(encoding="utf-8"))
    chash = config_hash(cfg)
    if ledger_runs(a.ledger, chash) and not a.burn:
        print(f"configuration {chash[:16]} was already scored (see {a.ledger.name}); "
              "refusing a second run without --burn")  # fmt: skip
        return 2
    mhash = check_manifest(a.root, a.manifest)
    docs = documents(a.root, DECISION + DIAGNOSTIC)
    if not docs:
        print("no checked documents in the sealed folder")
        return 2
    base = a.root / "runs" / chash[:16]
    base.mkdir(parents=True, exist_ok=True)
    (base / "config.json").write_text(json.dumps(cfg, indent=1) + "\n", encoding="utf-8")
    per_run: list[dict[str, dict]] = []
    models: set[str] = {str(cfg.get("model"))}
    started = time.perf_counter()
    for r in range(a.runs):
        stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%S}"
        n = 0
        while (run_dir := base / f"r{r + 1}-{stamp}{f'-{n}' if n else ''}").exists():
            n += 1  # a repeat (--burn) run can start within the same second
        cache = run_dir / "cache"
        run_dir.mkdir(parents=True)
        per: dict[str, dict] = {}
        try:
            with (run_dir / "rows.jsonl").open("w", encoding="utf-8") as rows_f:
                for doc, _stratum in docs:
                    res, rows = score_doc(a.root, doc, run_dir, cfg, cache, a.recheck_sample,
                                          seed=r)  # fmt: skip
                    per[doc] = res
                    models.update(res["models"])
                    for row in rows:
                        rows_f.write(json.dumps(row) + "\n")
                    print(f"run {r + 1}: {len(per)}/{len(docs)} documents", flush=True)
        finally:
            shutil.rmtree(cache, ignore_errors=True)
            shutil.rmtree(run_dir / "docs", ignore_errors=True)
            os.environ.pop("TEXCLAIM_CACHE_DIR", None)
        (run_dir / "per_document.json").write_text(json.dumps(per, indent=1) + "\n",
                                                   encoding="utf-8")  # fmt: skip
        per_run.append(per)
    strata = dict(docs)
    out = [f"## {cfg.get('name', 'configuration')} (`{chash[:16]}`), {a.runs} fresh run(s), "
           f"{datetime.now(UTC):%Y-%m-%d}", ""]  # fmt: skip
    for label, sel in (("Decision set (natural + real)", DECISION),
                       ("Natural", ("natural",)), ("Real", ("real",)),
                       ("Stress (diagnostic, not in the decision)", DIAGNOSTIC)):  # fmt: skip
        runs = [metrics({d: v for d, v in p.items() if strata[d] in sel}) for p in per_run]
        if runs and runs[0]["documents"]:
            out.append(table(runs, f"{label}: {runs[0]['documents']} documents"))
    out.append(f"Time: {time.perf_counter() - started:.0f} s; models: {', '.join(sorted(models))}")
    text = "\n".join(out)
    (base / "summary.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    append_ledger(a.ledger, cfg, chash, mhash, a.runs, bool(a.burn and ledger_runs(a.ledger,
                                                                                  chash)),
                  ", ".join(sorted(models)))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
