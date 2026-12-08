"""Score one frozen link-check configuration on the sealed held-out set (PLAN_LINKS.md §4-§6).

    python evals/holdout/score.py CONFIG.json                 # fast tier (default): <= 5 min
    python evals/holdout/score.py CONFIG.json --full [--runs 3] [--burn]
    python evals/holdout/score.py CONFIG.json --dev           # the development papers instead

CONFIG is a JSON file naming the configuration and its settings, for example

    {"name": "primary", "model": "cli:codex/gpt-6-luna",
     "dependencies": {"detect": "free", "verify": "model", "verify_checks": 2, "verify_batch": 8},
     "llm": false}

`dependencies` overrides texclaim's `[dependencies]` settings; `llm: true` also asks the model
for links (`links detect --llm`). The configuration hash is the SHA-256 of the canonical JSON and
the link-check prompt version.

**Answer bank.** Every model answer is stored in `<sealed>/bank/answers.db` (written and read only
by this script) under the item's check key (model, framing, prompt version, the exact rendered
pair) and the repeat index r (run 1 = r0, run 2 = r1, ...). A run first looks every answer up
and asks the model only for missing ones, so re-scoring an unchanged configuration makes no
call, a configuration that is a subset of another (one check = the first check of two) is
scored from the bank, and adding a tie-break asks only the tie-break items. Run-to-run variation
comes from the repeat indices, each filled once.

**Fast tier** (default; `--fast`): a fixed stratified sample of each decision document (natural
and real; `FAST_SIZES`): required gold links, acceptable gold links, hard negatives and wrong
candidates of the free detectors, chosen by a seeded hash of the two statements' texts (never by
looking at answers). The sample's checks run with the configuration's framings, models, batch
and tie-break, `--runs` repeat indices in parallel, `--concurrency` calls in flight. A hard
deadline (`--deadline`, default 300 s) stops new calls `--margin` seconds before it and ends
calls still running at it; the run is then reported incomplete with what was scored. It
reports the checks' acceptance on each pool, specificity, an estimated precision over the free
detectors' candidates and direction errors, with document-bootstrap and Wilson intervals, so
the precision a sample gives is visible. It does not run model links, the cascade metrics or
the re-check (the full tier does).

**Full tier** (`--full`): today's complete measurement, for rare, deliberate runs (the L4/L5
decision). For each run and each document (natural, real and stress strata): copy its checked
work folder, run the configuration's link detection and blind checks (answers from the bank at
the run's repeat index, the rest asked), send its sealed hard negatives to the same checks, and
map the gold quote anchors to the statements (unmatched ends are counted as unreachable).

**Ledger.** Every scoring is appended to `evals/holdout/LEDGER.md` (date, configuration hash,
mode, sample hash, manifest hash, runs, git commit, model, CLI version, bank hits and misses,
complete). A second complete scoring of the same configuration (full) or configuration and
sample (fast) is refused unless `--burn` is given (and then recorded); an incomplete scoring
may be continued (the answers it got are kept, so nothing is re-drawn). Per-link rows are
written only inside the sealed folder (`runs/<hash>/`). The terminal gets aggregate tables
only: no sentence text, no per-link row. `--dev` scores the development papers instead
(`devset.py`; its own folder, ledger and bank under `evals/holdout/results-dev/`, no refusal).

Full-tier metrics (decision strata natural + real; stress reported apart, as diagnostics), pooled
over documents with a document-level (cluster) bootstrap of 10,000 draws, the Wilson interval on
the pooled counts, the per-document range and the leave-one-document-out minimum:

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
  cascaded` on a copy, with the premise marked False; its answers banked too);
- model calls, cost and time per document, and the link checks' share of a run's model calls
  (the full check's calls are read from the work folder's report).
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(HERE))

import stats  # noqa: E402
from anchors import Index, load_claims  # noqa: E402

from texclaim.verifier import bank as answer_bank  # noqa: E402

DEFAULT_ROOT = Path(os.environ.get("TEXCLAIM_HOLDOUT") or Path.home() / "texclaim-holdout")
DEV_OUT = HERE / "results-dev"  # --dev: the development papers' sealed-like folder (not committed)
CAPPING = ("derives", "restates", "repeats")
DECISION = ("natural", "real")
DIAGNOSTIC = ("stress",)
CHECK_CONFIG_HEAD = "# written by evals/holdout/score.py for one configuration\n"
BANK_ENV = (answer_bank.ENV_PATH, answer_bank.ENV_REPEAT, answer_bank.ENV_SESSION,
            answer_bank.ENV_STOP, answer_bank.ENV_DEADLINE)  # fmt: skip

# ---- the fast tier's sample (PLAN_LINKS "Fast tier"): fixed in code, never chosen by answers --
FAST_RULE_VERSION = 1
POOLS = ("required", "acceptable", "negative", "wrong")
# Items per decision document and pool. Sized so that a cold run (empty bank) of the primary
# (2 checks + tie-break, 8 items per request, 3 repeat indices) fits 300 s at the measured
# cli:codex throughput (DECISIONS.md, "Fast tier size"); stress documents are diagnostics.
FAST_SIZES = {
    "natural": {"required": 4, "acceptable": 2, "negative": 4, "wrong": 2},
    "real": {"required": 4, "acceptable": 2, "negative": 4, "wrong": 2},
    "stress": {"required": 0, "acceptable": 0, "negative": 0, "wrong": 0},
}
FAST_DEADLINE = 300.0  # seconds of wall time for a fast run
CALL_MARGIN = 30.0  # no new call this close to the deadline: the measured p90 of one call is 26 s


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


LEDGER_HEAD = """# Ledger of the held-out link set

Appended by `evals/holdout/score.py` itself, one line per scoring of a configuration. A second
scoring of the same configuration hash is refused unless `--burn` is given (and then recorded).

| Date (UTC) | Configuration | Hash | Manifest | Runs | Burn | Commit | Model | CLI |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
"""

LEDGER_BANK_HEAD = """
## Scorings with the answer bank

Appended by `evals/holdout/score.py` (answer bank and fast tier, PLAN_LINKS "Fast tier"). Mode
`fast` scores the fixed sample whose hash is in Sample; `full` scores every document and link.
Bank: answers found in the bank / answers asked of the model. Complete `no`: the deadline or a
failed call left answers missing; a later scoring of the same configuration and sample
continues it. A second complete scoring of the same configuration (full) or configuration and
sample (fast) is refused unless `--burn`.

| Date (UTC) | Configuration | Hash | Mode | Sample | Manifest | Runs | Burn | Commit | Model \
| CLI | Bank hits | Bank misses | Complete |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
""".replace(" \\\n", " ")


def ledger_rows(ledger: Path) -> list[dict]:
    """Every scoring in the ledger: hash, mode, sample and whether it was complete. Rows of the
    first table (before the answer bank) are complete full scorings."""
    if not ledger.exists():
        return []
    out = []
    for ln in ledger.read_text(encoding="utf-8").splitlines():
        if not ln.startswith("|") or ln.startswith("| ---") or ln.startswith("| Date"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 14:
            out.append({"hash": cells[2].strip("`"), "mode": cells[3],
                        "sample": cells[4].strip("`"), "complete": cells[13] == "yes"})  # fmt: skip
        elif len(cells) >= 3:
            out.append({"hash": cells[2].strip("`"), "mode": "full", "sample": "all",
                        "complete": True})  # fmt: skip
    return out


def ledger_runs(ledger: Path, chash: str, mode: str | None = None, sample: str | None = None,
                complete: bool = False) -> int:  # fmt: skip
    """Scorings of this configuration; of this mode and sample, and complete ones only, when
    given."""
    return sum(1 for r in ledger_rows(ledger)
               if r["hash"] == chash[:16] and (mode is None or r["mode"] == mode)
               and (sample is None or r["sample"] == sample[:16])
               and (r["complete"] or not complete))  # fmt: skip


def append_ledger(ledger: Path, cfg: dict, chash: str, mhash: str, runs: int, burn: bool,
                  model_ids: str, mode: str = "full", sample: str = "all", hits: int = 0,
                  misses: int = 0, complete: bool = True) -> None:  # fmt: skip
    """One line per scoring. The first scoring with the answer bank adds its table (with Mode,
    Sample, bank hits and misses, Complete) after the original one, which stays as it is."""
    text = ledger.read_text(encoding="utf-8") if ledger.exists() else ""
    if not text:
        text = LEDGER_HEAD
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(text, encoding="utf-8")
    try:
        commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                                capture_output=True, text=True).stdout.strip()  # fmt: skip
    except OSError:
        commit = "?"
    from texclaim import __version__

    head = "" if "| Mode | Sample |" in text else LEDGER_BANK_HEAD
    line = (f"| {datetime.now(UTC):%Y-%m-%d %H:%M} | {cfg.get('name', '?')} | `{chash[:16]}` | "
            f"{mode} | `{sample[:16]}` | `{mhash[:16]}` | {runs} | {'yes' if burn else 'no'} | "
            f"{commit or '?'} | {model_ids} | {__version__} | {hits} | {misses} | "
            f"{'yes' if complete else 'no'} |\n")  # fmt: skip
    with ledger.open("a", encoding="utf-8") as f:
        f.write(("\n" if head and not text.endswith("\n") else "") + head + line)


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


def write_config(folder: Path, cfg: dict, concurrency: int | None = None) -> None:
    """The document's paper config: the configuration's [dependencies] settings, and the calls
    in flight (`[budget] concurrency`, which is not part of the configuration or its hash)."""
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
    if concurrency:
        lines += ["", "[budget]", f"concurrency = {int(concurrency)}"]
    (folder / ".texclaim").mkdir(exist_ok=True)
    (folder / ".texclaim" / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def copy_doc(root: Path, doc: str, dst: Path) -> Path:
    folder = dst / doc
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(root / "work" / doc, folder,
                    ignore=shutil.ignore_patterns("logs", "*.lock"))  # fmt: skip
    return folder


def map_gold(root: Path, doc: str, idx: Index) -> tuple[dict, int]:
    """{(dependent key, premise key): gold row} (a required row wins) and unreachable ends."""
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
    return gold, unreachable


def map_negatives(root: Path, doc: str, idx: Index) -> tuple[list[tuple[str, str, str]], int]:
    pairs, lost = [], 0
    for n in read_jsonl(root / "negatives" / f"{doc}.jsonl"):
        d, p = idx.end(n["dependent"]), idx.end(n["premise"])
        if d is None or p is None or d.key == p.key:
            lost += 1
            continue
        pairs.append((d.key, p.key, n.get("type", "?")))
    return pairs, lost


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


# ---- full tier: one document in one run ---------------------------------------------------------
def score_doc(root: Path, doc: str, run_dir: Path, cfg: dict, cache: Path,
              recheck_sample: int, seed: int, *, links_cache=None, recheck_env=None,
              stop=None, concurrency: int | None = None) -> tuple[dict, list[dict]]:  # fmt: skip
    """`links_cache`: where link checks and model links are looked up and stored (the answer
    bank at this run's repeat index); None: the run's cache folder only."""
    from texclaim.check import make_verifier
    from texclaim.config import load_settings
    from texclaim.db.state_store import open_db
    from texclaim.deps import detect as dd
    from texclaim.deps import service as ls
    from texclaim.sources.global_cache import GlobalCache

    folder = copy_doc(root, doc, run_dir / "docs")
    write_config(folder, cfg, concurrency)
    os.environ["TEXCLAIM_CACHE_DIR"] = str(cache)
    settings = load_settings(folder, cli={"model": cfg.get("model")})
    t0 = time.perf_counter()
    st = ls.detect(folder, settings, llm=bool(cfg.get("llm")), cache=links_cache, stop=stop)
    secs = time.perf_counter() - t0
    rep = json.loads((folder / "texclaim_report.json").read_text(encoding="utf-8"))
    full = json.loads((root / "work" / doc / "texclaim_report.json").read_text(encoding="utf-8"))
    idx = Index(load_claims(folder / ".texclaim" / "state.db"))

    gold, unreachable = map_gold(root, doc, idx)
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
    neg_pairs, neg_lost = map_negatives(root, doc, idx)
    neg_calls = 0
    neg_verified: set[tuple[str, str]] = set()
    neg_stopped = False
    if neg_pairs:
        conn = open_db(folder)
        gcache = links_cache if links_cache is not None else GlobalCache(cache)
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
                                      allow_calls=verifier is not None, force=False,
                                      stop=stop)  # fmt: skip
            neg_calls = vst.calls if vst else 0
            neg_stopped = bool(vst and vst.stopped)
            neg_verified = {ln.pair for ln in nl if ln.status == "active"}
            if vst is None:  # checks off: specificity is not measured
                neg_pairs = []
        finally:
            if gcache is not links_cache:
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
            after, calls = recheck_after(folder, p, cfg, cache, recheck_env)
            if after is None:
                continue
            rc["sampled"] += 1
            rc["capped_before"] += len(capped_by[p])
            rc["wrong_before"] += len(capped_by[p] - allowed_by[p])
            rc["capped_after"] += len(after)
            rc["wrong_after"] += len(after - allowed_by[p])
            rc["calls"] += calls

    link_calls = st.get("model_calls") or 0
    stopped = bool((st.get("verify") or {}).get("stopped")) or neg_stopped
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
        "stopped": stopped,
    }  # fmt: skip
    return res, rows


def recheck_after(folder: Path, premise: str, cfg: dict, cache: Path,
                  env_extra: dict | None = None) -> tuple[set | None, int]:  # fmt: skip
    """Statements capped through `premise` after it is marked False and the automatic re-check
    runs (a full `texclaim check --recheck cascaded` on a copy). `env_extra`: the answer bank of
    the run (its requests are banked at the run's repeat index)."""
    from texclaim.verdicts import service as vs

    tmp = folder.parent / f"{folder.name}.recheck"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(folder, tmp, ignore=shutil.ignore_patterns("logs", "*.lock"))
    try:
        vs.set_verdict(tmp, premise, "false")
        before = json.loads((tmp / "texclaim_report.json").read_text(encoding="utf-8"))
        env = {**os.environ, "TEXCLAIM_CACHE_DIR": str(cache), "PYTHONPATH": str(REPO / "src"),
               **(env_extra or {})}  # fmt: skip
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


# ---- full tier: aggregation -------------------------------------------------------------------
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


def metric_rows(runs: list[dict], rows: list[tuple[str, str, bool]]) -> list[str]:
    """One table row per metric: every run, the worst run, its Wilson interval, per-document
    range and leave-one-document-out minimum."""
    out = []
    for key, label, higher in rows:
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
    return out


def table_head(title: str, n: int) -> list[str]:
    return [f"### {title}", "", "| Metric | " + " | ".join(f"Run {i + 1}" for i in range(n))
            + " | Worst run | Wilson 95% (worst) | Per-document range (worst) | "
            "Leave-one-out min (worst) |",
            "| " + " | ".join(["---"] * (n + 5)) + " |"]  # fmt: skip


def table(runs: list[dict], title: str) -> str:
    """One aggregate table: every metric per run, and the worst run."""
    out = table_head(title, len(runs)) + metric_rows(runs, ROWS)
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


# ---- fast tier: the sample --------------------------------------------------------------------
class FastDoc:
    """One document of the fast tier: its statements, gold, the sampled pairs per pool, and how
    many free-detector candidates are gold links (`detected_gold`) or not (`detected_wrong`).
    (A plain class: this file is also loaded without being a registered module.)"""

    def __init__(self, doc: str, stratum: str, sents: list, gold: dict,
                 pools: dict[str, list[tuple[str, str]]], detected_gold: int,
                 detected_wrong: int, settings) -> None:  # fmt: skip
        self.doc, self.stratum, self.sents, self.gold, self.pools = doc, stratum, sents, gold, pools
        self.detected_gold, self.detected_wrong, self.settings = (detected_gold, detected_wrong,
                                                                  settings)  # fmt: skip


def pick(pool: list[tuple[str, str]], k: int, doc: str, name: str,
         texts: dict[str, str]) -> list[tuple[str, str]]:  # fmt: skip
    """The first `k` pairs of a pool in the order of a seeded hash of their two texts: fixed by
    the rule version, the document and the pool, independent of any answer."""

    def h(pr: tuple[str, str]) -> str:
        s = f"{FAST_RULE_VERSION}\x00{doc}\x00{name}\x00{texts[pr[0]]}\x00{texts[pr[1]]}"
        return hashlib.sha256(s.encode()).hexdigest()

    return sorted(set(pool), key=h)[: max(0, k)]


def prepare_fast(root: Path, doc: str, stratum: str, work: Path, cfg: dict,
                 sizes: dict[str, dict[str, int]]) -> FastDoc:  # fmt: skip
    """Copy the document, read its statements, map gold and negatives, run the free detectors
    (no model) and draw the sample of each pool."""
    from texclaim.config import load_settings
    from texclaim.db.state_store import open_db
    from texclaim.deps import detect as dd
    from texclaim.deps import verify as dverify

    folder = copy_doc(root, doc, work)
    write_config(folder, cfg)
    settings = load_settings(folder, cli={"model": cfg.get("model")})
    dep = settings.dependencies
    conn = open_db(folder)
    try:
        sents = dd.sentences(conn)
        found = dd.detect(conn, folder, evidence_setting=dep.evidence_links,
                          extra_trusted=dep.trusted_models)  # fmt: skip
    finally:
        conn.close()
    idx = Index(load_claims(folder / ".texclaim" / "state.db"))
    gold, _unreachable = map_gold(root, doc, idx)
    negs, _lost = map_negatives(root, doc, idx)
    texts = {s.key: s.text for s in sents}
    cands = {ln.pair for ln in dverify.candidates(found, set())}
    neg_pairs = {(d, p) for d, p, _t in negs if (d, p) not in gold}
    pools_all = {
        "required": [k for k, g in gold.items() if g["required"]],
        "acceptable": [k for k, g in gold.items() if not g["required"]],
        "negative": sorted(neg_pairs),
        "wrong": sorted(c for c in cands if c not in gold and c not in neg_pairs),
    }
    k = sizes.get(stratum) or {}
    pools = {}
    for name in POOLS:
        ok = [pr for pr in pools_all[name] if pr[0] in texts and pr[1] in texts]
        pools[name] = pick(ok, k.get(name, 0), doc, name, texts)
    return FastDoc(doc, stratum, sents, gold, pools,
                   detected_gold=sum(1 for c in cands if c in gold),
                   detected_wrong=sum(1 for c in cands if c not in gold),
                   settings=settings)  # fmt: skip


def sample_hash(docs: list[FastDoc], sizes: dict) -> str:
    """The sample's definition: rule version, sizes and the chosen pairs (by text hashes)."""
    texts = {}
    for d in docs:
        texts[d.doc] = {s.key: s.text for s in d.sents}
    chosen = sorted(
        (d.doc, name, hashlib.sha256(texts[d.doc][a].encode()).hexdigest(),
         hashlib.sha256(texts[d.doc][b].encode()).hexdigest())
        for d in docs for name in POOLS for a, b in d.pools[name]
    )  # fmt: skip
    body = json.dumps([FAST_RULE_VERSION, sizes, chosen], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


# ---- fast tier: one repeat ---------------------------------------------------------------------
SEP = "\x1f"


def fast_run(docs: list[FastDoc], bank: answer_bank.AnswerBank, rep: int,
             sem: threading.Semaphore, deadline: answer_bank.Deadline, concurrency: int,
             session: str) -> tuple[dict, list[dict], dict]:  # fmt: skip
    """The sampled pairs of every document through the configuration's checks, answered from
    the bank at repeat index `rep` and asked otherwise. Returns (per document counts, rows,
    run info)."""
    from texclaim.deps import service as ls
    from texclaim.deps import verify as dverify

    t0 = time.perf_counter()
    settings = docs[0].settings
    dep = settings.dependencies
    model = ls.verify_model(settings)
    plan = dverify.check_plan(dep.verify_checks, model, dep.verify_models)
    tb = dverify.tiebreak_check(dep.verify_checks, model, dep.verify_models, dep.verify_tiebreak)
    raw = ls._verifiers(plan + ([tb] if tb else []), None, settings, build=True)
    throttles = {m: answer_bank.Throttle(v, sem, deadline, bank, session)
                 for m, v in raw.items() if v is not None}  # fmt: skip
    verifiers = {m: throttles.get(m) for m in raw}
    # one combined list of statements: keys and files carry the document (neither is shown to
    # the model, so the check keys are those of each document alone)
    sents, where, pairs = [], {}, []
    for d in docs:
        sents += [dataclasses.replace(s, key=f"{d.doc}{SEP}{s.key}", file=f"{d.doc}/{s.file}")
                  for s in d.sents]  # fmt: skip
        for name in POOLS:
            for a, b in d.pools[name]:
                pr = (f"{d.doc}{SEP}{a}", f"{d.doc}{SEP}{b}")
                where[pr] = (d, name, a, b)
                pairs.append(pr)
    lc = answer_bank.BankLinks(bank, rep, None, session)
    results, vstats = dverify.run_checks(pairs, sents, plan, verifiers, lc,
                                         batch=dep.verify_batch, concurrency=concurrency,
                                         stop=deadline, tiebreak=tb)  # fmt: skip
    texts = {s.key: s.text for s in sents}
    per: dict[str, dict] = {d.doc: {"pools": {n: Counter() for n in POOLS},
                                    "detected_gold": d.detected_gold,
                                    "detected_wrong": d.detected_wrong} for d in docs}  # fmt: skip
    rows = []
    for pr in pairs:
        d, name, a, b = where[pr]
        checks = results.get(pr) or [None]
        asked_tb = pr in results.tiebreaks
        tbans = results.tiebreaks.get(pr)
        if any(c is None for c in checks) or (asked_tb and tbans is None):
            outcome, kind = "incomplete", None
        else:
            outcome, kind = dverify.consensus(checks, texts[pr[0]], texts[pr[1]],
                                              tiebreak=tbans if asked_tb else None)  # fmt: skip
        g = d.gold.get((a, b))
        c = per[d.doc]["pools"][name]
        c["n"] += 1
        if outcome != "incomplete":
            c["answered"] += 1
            c["verified"] += outcome == "verified"
            c["reversed"] += outcome == "reversed"
            c["wrong_repeats"] += (outcome == "verified" and kind == "repeats"
                                   and (g is None or g.get("kind") != "repeats"))  # fmt: skip
        rows.append({"doc": d.doc, "pool": name, "dependent": a, "premise": b, "rep": rep,
                     "outcome": outcome, "kind": kind,
                     "gold_kind": None if g is None else g.get("kind"),
                     "directions": [None if x is None else x["direction"] for x in checks],
                     "tiebreak": None if not asked_tb or tbans is None
                     else tbans["direction"]})  # fmt: skip
    times = [t for th in throttles.values() for t in th.times]
    info = {"rep": rep, "items": len(pairs), "calls": len(times),
            "refused": sum(th.refused for th in throttles.values()), "hits": lc.hits,
            "misses": lc.misses, "stopped": bool(vstats.stopped), "times": times,
            "seconds": round(time.perf_counter() - t0, 1),
            "models": sorted({m for _f, m in plan + ([tb] if tb else []) if m})}  # fmt: skip
    return per, rows, info


def fast_metrics(per: dict[str, dict]) -> dict:
    """Pooled metrics of one repeat over the given documents, with document intervals."""

    def pool(name: str, fn):
        return stats.cluster({d: fn(r["pools"][name]) for d, r in per.items()})

    def gold_dir(r):
        a, b = r["pools"]["required"], r["pools"]["acceptable"]
        return (a["reversed"] + b["reversed"], a["answered"] + b["answered"])

    m = {
        "accept_required": pool("required", lambda c: (c["verified"], c["answered"])),
        "accept_acceptable": pool("acceptable", lambda c: (c["verified"], c["answered"])),
        "specificity": pool("negative", lambda c: (c["answered"] - c["verified"], c["answered"])),
        "reject_wrong": pool("wrong", lambda c: (c["answered"] - c["verified"], c["answered"])),
        "direction_gold": stats.cluster({d: gold_dir(r) for d, r in per.items()}),
        "answered": stats.cluster(
            {
                d: (
                    sum(c["answered"] for c in r["pools"].values()),
                    sum(c["n"] for c in r["pools"].values()),
                )
                for d, r in per.items()
            }
        ),  # fmt: skip
    }

    def counts(r):
        a, b, w = r["pools"]["required"], r["pools"]["acceptable"], r["pools"]["wrong"]
        return (
            r["detected_gold"],
            r["detected_wrong"],
            a["verified"] + b["verified"],
            a["answered"] + b["answered"],
            w["verified"],
            w["answered"],
        )

    m["est_precision"] = stats.stratified_precision({d: counts(r) for d, r in per.items()})
    m["pools"] = {n: {k: sum(r["pools"][n][k] for r in per.values())
                      for k in ("n", "answered", "verified", "reversed", "wrong_repeats")}
                  for n in POOLS}  # fmt: skip
    m["wrong_repeats"] = sum(v["wrong_repeats"] for v in m["pools"].values())
    m["documents"] = len(per)
    return m


FAST_ROWS = [
    ("accept_required", "Checks verify required gold links (check recall)", True),
    ("accept_acceptable", "Checks verify acceptable gold links", True),
    ("specificity", "Specificity on hard negatives (not verified)", True),
    ("reject_wrong", "Wrong free-detector candidates not verified", True),
    ("est_precision", "Estimated precision over free-detector candidates", True),
    ("direction_gold", "Gold links the checks reverse (direction errors)", False),
    ("answered", "Sampled items answered (not cut by the deadline)", True),
]


def fast_table(runs: list[dict], infos: list[dict], title: str) -> str:
    out = table_head(title, len(runs)) + metric_rows(runs, FAST_ROWS) + [""]
    out.append("| Count | " + " | ".join(f"Run {i + 1}" for i in range(len(runs))) + " |")
    out.append("| " + " | ".join(["---"] * (len(runs) + 1)) + " |")
    for name in POOLS:
        out.append(
            f"| sampled {name} (answered) | "
            + " | ".join(f"{r['pools'][name]['n']} ({r['pools'][name]['answered']})" for r in runs)
            + " |"
        )
    out.append("| wrong `repeats` verified | " + " | ".join(str(r["wrong_repeats"]) for r in runs)
               + " |")  # fmt: skip
    if infos:
        for k in ("calls", "refused", "hits", "misses", "seconds"):
            out.append(f"| {k} | " + " | ".join(str(i[k]) for i in infos) + " |")
    out.append("")
    return "\n".join(out)


# ---- main ---------------------------------------------------------------------------------------
def _stamp() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%S}"


def _sizes(spec: str | None) -> dict:
    if not spec:
        return FAST_SIZES
    k = {}
    for part in spec.split(","):
        name, _, n = part.partition("=")
        if name.strip() not in POOLS:
            raise SystemExit(f"--sizes: unknown pool {name!r}; use {', '.join(POOLS)}")
        k[name.strip()] = int(n)
    return {s: ({**{p: 0 for p in POOLS}, **k} if s in DECISION else dict(v))
            for s, v in FAST_SIZES.items()}  # fmt: skip


def run_fast(a, cfg: dict, chash: str, mhash: str, root: Path, deadline, refuse: bool) -> int:
    started = time.perf_counter()
    sizes = _sizes(a.sizes)
    docs = documents(root, DECISION + DIAGNOSTIC)
    if not docs:
        print("no checked documents in the sealed folder")
        return 2
    base = root / "runs" / chash[:16]
    work = base / f"fast-work-{_stamp()}-{uuid.uuid4().hex[:6]}"
    try:
        prepared = [prepare_fast(root, d, s, work, cfg, sizes) for d, s in docs
                    if sum((sizes.get(s) or {}).values()) > 0]  # fmt: skip
        shash = sample_hash(prepared, sizes)
        burn = bool(ledger_runs(a.ledger, chash, "fast", shash, complete=True))
        if refuse and burn and not a.burn:
            print(f"configuration {chash[:16]} was already scored on fast sample {shash[:16]} "
                  f"(see {a.ledger.name}); refusing a second run without --burn")  # fmt: skip
            return 2
        bank = answer_bank.AnswerBank(a.bank)
        session = uuid.uuid4().hex
        conc = a.concurrency or answer_bank.default_concurrency(cfg.get("model"))
        sem = threading.Semaphore(conc)
        with ThreadPoolExecutor(max_workers=max(1, a.runs)) as ex:
            futs = [ex.submit(fast_run, prepared, bank, r, sem, deadline, conc, session)
                    for r in range(a.runs)]  # fmt: skip
            outs = [f.result() for f in futs]
        bank.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    out_dir = base / f"fast-{shash[:16]}-{_stamp()}"
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "rows.jsonl").open("w", encoding="utf-8") as f:
        for _per, rows, _info in outs:
            for row in rows:
                f.write(json.dumps(row) + "\n")
    infos = [o[2] for o in outs]
    strata = dict(docs)
    complete = all(o[2]["items"] == sum(c["answered"] for r in o[0].values()
                                        for c in r["pools"].values()) for o in outs)  # fmt: skip
    times = [t for i in infos for t in i["times"]]
    ct = answer_bank.call_times(times)
    hits, misses = sum(i["hits"] for i in infos), sum(i["misses"] for i in infos)
    models = sorted({m for i in infos for m in i["models"]})
    out = [f"## {cfg.get('name', 'configuration')} (`{chash[:16]}`), fast tier, sample "
           f"`{shash[:16]}`, {a.runs} repeat(s), {datetime.now(UTC):%Y-%m-%d}"
           + ("" if complete else " — INCOMPLETE (deadline or failed calls)"), ""]  # fmt: skip
    for label, sel in (("Decision set (natural + real)", DECISION),
                       ("Natural", ("natural",)), ("Real", ("real",))):  # fmt: skip
        runs = [fast_metrics({d: v for d, v in o[0].items() if strata[d] in sel}) for o in outs]
        if runs and runs[0]["documents"]:
            out.append(fast_table(runs, infos if sel == DECISION else [],
                                  f"{label}: {runs[0]['documents']} documents"))  # fmt: skip
    secs = time.perf_counter() - started
    out.append(f"Time: {secs:.0f} s; model calls: {len(times)} "
               f"(p50 {ct['call_seconds_p50']} s, p90 {ct['call_seconds_p90']} s per call, "
               f"{a.concurrency or answer_bank.default_concurrency(cfg.get('model'))} in flight); "
               f"bank: {hits} found, {misses} asked; models: {', '.join(models)}; "
               f"{'complete' if complete else 'incomplete'}")  # fmt: skip
    text = "\n".join(out)
    (out_dir / "summary.md").write_text(text + "\n", encoding="utf-8")
    (out_dir / "info.json").write_text(json.dumps({
        "sample": shash, "sizes": sizes, "complete": complete, "seconds": round(secs, 1),
        "calls": len(times), **ct, "hits": hits, "misses": misses,
        "runs": [{k: v for k, v in i.items() if k != "times"} for i in infos],
    }, indent=1) + "\n", encoding="utf-8")  # fmt: skip
    print(text)
    append_ledger(a.ledger, cfg, chash, mhash, a.runs, bool(a.burn and burn), ", ".join(models),
                  mode="fast", sample=shash, hits=hits, misses=misses,
                  complete=complete)  # fmt: skip
    return 0 if complete else 3


def run_full(a, cfg: dict, chash: str, mhash: str, root: Path, deadline, burn: bool) -> int:
    docs = documents(root, DECISION + DIAGNOSTIC)
    if not docs:
        print("no checked documents in the sealed folder")
        return 2
    base = root / "runs" / chash[:16]
    base.mkdir(parents=True, exist_ok=True)
    (base / "config.json").write_text(json.dumps(cfg, indent=1) + "\n", encoding="utf-8")
    bank = answer_bank.AnswerBank(a.bank)
    session = uuid.uuid4().hex
    conc = a.concurrency or answer_bank.default_concurrency(cfg.get("model"))
    per_run: list[dict[str, dict]] = []
    models: set[str] = {str(cfg.get("model"))}
    started = time.perf_counter()
    hits = misses = 0
    stopped = False
    for r in range(a.runs):
        stamp = _stamp()
        n = 0
        while (run_dir := base / f"r{r + 1}-{stamp}{f'-{n}' if n else ''}").exists():
            n += 1  # a repeat (--burn) run can start within the same second
        cache = run_dir / "cache"
        run_dir.mkdir(parents=True)
        per: dict[str, dict] = {}
        from texclaim.sources.global_cache import GlobalCache

        lc = answer_bank.BankLinks(bank, r, GlobalCache(cache), session)
        env = {answer_bank.ENV_PATH: str(a.bank), answer_bank.ENV_REPEAT: str(r),
               answer_bank.ENV_SESSION: f"{session}-recheck"}  # fmt: skip
        try:
            with (run_dir / "rows.jsonl").open("w", encoding="utf-8") as rows_f:
                for doc, _stratum in docs:
                    res, rows = score_doc(root, doc, run_dir, cfg, cache, a.recheck_sample,
                                          seed=r, links_cache=lc, recheck_env=env,
                                          stop=deadline, concurrency=conc)  # fmt: skip
                    per[doc] = res
                    stopped = stopped or res["stopped"] or deadline.is_set()
                    models.update(res["models"])
                    for row in rows:
                        rows_f.write(json.dumps(row) + "\n")
                    print(f"run {r + 1}: {len(per)}/{len(docs)} documents", flush=True)
        finally:
            hits, misses = hits + lc.hits, misses + lc.misses
            lc.close()
            shutil.rmtree(cache, ignore_errors=True)
            shutil.rmtree(run_dir / "docs", ignore_errors=True)
            os.environ.pop("TEXCLAIM_CACHE_DIR", None)
        (run_dir / "per_document.json").write_text(json.dumps(per, indent=1) + "\n",
                                                   encoding="utf-8")  # fmt: skip
        per_run.append(per)
    use = bank.usage(f"{session}-recheck")
    bank.close()
    strata = dict(docs)
    out = [f"## {cfg.get('name', 'configuration')} (`{chash[:16]}`), full tier, {a.runs} run(s), "
           f"{datetime.now(UTC):%Y-%m-%d}"
           + ("" if not stopped else " — INCOMPLETE (deadline)"), ""]  # fmt: skip
    for label, sel in (("Decision set (natural + real)", DECISION),
                       ("Natural", ("natural",)), ("Real", ("real",)),
                       ("Stress (diagnostic, not in the decision)", DIAGNOSTIC)):  # fmt: skip
        runs = [metrics({d: v for d, v in p.items() if strata[d] in sel}) for p in per_run]
        if runs and runs[0]["documents"]:
            out.append(table(runs, f"{label}: {runs[0]['documents']} documents"))
    out.append(f"Time: {time.perf_counter() - started:.0f} s; models: {', '.join(sorted(models))}; "
               f"bank: {hits} link answers found, {misses} asked; re-check requests: "
               f"{use['hits']} found, {use['misses']} asked")  # fmt: skip
    text = "\n".join(out)
    (base / "summary.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    append_ledger(a.ledger, cfg, chash, mhash, a.runs, bool(a.burn and burn),
                  ", ".join(sorted(models)), mode="full", sample="all", hits=hits + use["hits"],
                  misses=misses + use["misses"], complete=not stopped)  # fmt: skip
    return 0 if not stopped else 3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("config", type=Path)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--fast", dest="full", action="store_false", default=False,
                      help="the fixed sample within the deadline (default)")  # fmt: skip
    mode.add_argument("--full", dest="full", action="store_true",
                      help="every document and link (rare, deliberate runs)")  # fmt: skip
    ap.add_argument("--runs", type=int, default=3, help="repeat indices r0.. (default 3)")
    ap.add_argument("--burn", action="store_true", help="score a configuration already scored")
    ap.add_argument("--recheck-sample", type=int, default=10, help="full tier only")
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
    ap.add_argument(
        "--dev",
        action="store_true",
        help="score the development papers (evals/holdout/results-dev/)",
    )
    ap.add_argument(
        "--sizes", default=None, help="--dev only: items per document, e.g. required=3,negative=3"
    )
    ap.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--manifest", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--ledger", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--bank", type=Path, default=None, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    t0 = time.time()
    cfg = json.loads(a.config.read_text(encoding="utf-8"))
    chash = config_hash(cfg)
    if a.sizes and not a.dev:
        ap.error("--sizes changes the sample; it is only for --dev (the held-out sample is fixed)")
    if a.dev:
        import devset

        root, manifest = devset.ensure(DEV_OUT) if a.root is None else (a.root, a.manifest)
        a.root, a.manifest = root, manifest
        a.ledger = a.ledger or DEV_OUT / "LEDGER.md"
    a.root = a.root or DEFAULT_ROOT
    a.manifest = a.manifest or HERE / "MANIFEST.sha256"
    a.ledger = a.ledger or HERE / "LEDGER.md"
    a.bank = a.bank or a.root / "bank" / "answers.db"
    refuse = not a.dev  # the development set is not sealed: re-scoring it is the point
    secs = a.deadline if a.deadline is not None else (0.0 if a.full else FAST_DEADLINE)
    deadline = answer_bank.Deadline(secs, a.margin, start=t0)
    # no answer bank or deadline from the caller's environment: this script's own only (the
    # sealed set's answers never go to a bank outside the sealed folder)
    saved = {k: os.environ.pop(k) for k in BANK_ENV if k in os.environ}
    os.environ.update(deadline.env())
    try:
        if a.full:
            burn = bool(ledger_runs(a.ledger, chash, "full", complete=True))
            if refuse and burn and not a.burn:
                print(f"configuration {chash[:16]} was already scored (see {a.ledger.name}); "
                      "refusing a second run without --burn")  # fmt: skip
                return 2
            mhash = check_manifest(a.root, a.manifest)
            return run_full(a, cfg, chash, mhash, a.root, deadline, burn)
        mhash = check_manifest(a.root, a.manifest)
        return run_fast(a, cfg, chash, mhash, a.root, deadline, refuse)
    finally:
        for k in BANK_ENV:
            os.environ.pop(k, None)
        os.environ.update(saved)


if __name__ == "__main__":
    raise SystemExit(main())
