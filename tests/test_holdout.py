"""The held-out link set's tools (evals/holdout), tested on the development papers only: quote
anchors, the hard-negative rule, the statistics, and score.py end to end with a fake model
that answers link checks from the development gold. Never touches ~/texclaim-holdout."""

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

HOLD = Path(__file__).resolve().parents[1] / "evals" / "holdout"
sys.path.insert(0, str(HOLD))

import anchors  # noqa: E402
import devset  # noqa: E402
import stats  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"holdout_{name}", HOLD / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load("build")
score = _load("score")
PAPERS = ["gnn_en", "rl_en", "vision_es", "eficiencia_es"]


@pytest.fixture(scope="module")
def dev_states(tmp_path_factory):
    """Demo-checked copies of the development papers (no model calls)."""
    base = tmp_path_factory.mktemp("dev")
    return {p: build.demo_state(p, base) for p in PAPERS}


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_tokens_drop_markup_and_citations():
    t = anchors.tokens(r"On Cora, PropMix reaches 84.1\% accuracy \cite{kipf2017semi}~[@x].")
    assert t == ["on", "cora", "propmix", "reaches", "84.1%", "accuracy"]
    assert anchors.tokens("GCN & 81.6 & 70.4 \\\\") == anchors.tokens("GCN | 81.6 | 70.4")


def test_dev_gold_anchors_map_to_the_line_gold(dev_states):
    for paper, folder in dev_states.items():
        db = folder / ".texclaim" / "state.db"
        idx = anchors.Index(anchors.load_claims(db))
        gold_all, _req = build.dev_gold(paper, db)
        rows = read_jsonl(HOLD / "dev" / f"{paper}.jsonl")
        got = set()
        for r in rows:
            d, p = idx.end(r["dependent"]), idx.end(r["premise"])
            assert d is not None and p is not None, (paper, r)
            got.add((d.key, p.key))
        assert got == gold_all, paper


def test_fuzzy_quotes_and_unreachable(dev_states):
    idx = anchors.Index(anchors.load_claims(dev_states["gnn_en"] / ".texclaim" / "state.db"))
    exact = idx.find("On Cora, PropMix reaches 84.1% accuracy, compared with 81.6% for our GCN")
    typo = idx.find("On Cora, PropMix reaches 84.1% acuracy compared with 81.6% for the GCN")
    assert exact is not None and typo is not None and exact.key == typo.key
    assert idx.find("Nothing like this sentence appears anywhere in the whole paper") is None


def test_negatives_rule_avoids_gold_chains(dev_states):
    db = dev_states["gnn_en"] / ".texclaim" / "state.db"
    idx = anchors.Index(anchors.load_claims(db))
    gold_all, req = build.dev_gold("gnn_en", db)
    negs = build.negatives(idx, gold_all, req, [], "gnn_en")
    assert len(negs) >= build.NEG_MIN
    chains = build.closure(gold_all)
    types = set()
    for n in negs:
        d, p = idx.end(n["dependent"]), idx.end(n["premise"])
        assert d is not None and p is not None
        assert (d.key, p.key) not in chains
        types.add(n["type"])
    assert {"reversed", "same_number", "transitive"} <= types


def test_cluster_bootstrap_and_agreement():
    c = stats.cluster({"a": (9, 10), "b": (18, 20), "c": (1, 10)}, draws=2000)
    assert c["value"] == pytest.approx(28 / 40)
    lo, hi = c["boot95"]
    assert lo < c["value"] < hi
    assert c["range"] == (0.1, 0.9) and c["loo_min"] == pytest.approx(10 / 20)
    assert stats.psa({1, 2, 3}, {2, 3, 4}) == pytest.approx(2 / 3)
    assert stats.kappa([("a", "a"), ("b", "b")]) == 1.0


# ---- score.py end to end on a development "sealed" folder ----
class GoldChecker:
    """A fake model for link checks: it answers from the development gold, by sentence text."""

    model = "fake/gold"

    def __init__(self, gold_texts: set[tuple[str, str]], delay: float = 0.0):
        import threading

        self.gold = gold_texts
        self.calls = 0
        self.delay = delay
        self._lock = threading.Lock()

    async def ask(self, messages, max_tokens=2000):
        import asyncio

        with self._lock:
            self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        user = messages[-1]["content"]
        lines = user.splitlines()
        out, n, a = [], 0, ""
        for i, ln in enumerate(lines):
            if ln.startswith("ITEM "):
                n = int(ln[5:])
            elif ln.startswith("Statement A "):
                a = lines[i + 1].strip()
            elif ln.startswith("Statement B "):
                b = lines[i + 1].strip()
                rel, kind = "none", None
                if (a, b) in self.gold:
                    rel, kind = "A_rests_on_B", "derives"
                elif (b, a) in self.gold:
                    rel, kind = "B_rests_on_A", "derives"
                out.append({"item": n, "relation": rel, "kind": kind, "reason": "gold",
                            "confidence": "high"})  # fmt: skip
        return json.dumps({"items": out}), 0.0


@pytest.fixture
def sealed(tmp_path, dev_states):
    """A sealed-like folder built from the development papers and their gold (devset.py)."""
    root, manifest = devset.make(tmp_path, dev_states)
    return root, manifest, devset.gold_texts(dev_states)


def run_score(tmp_path, root, manifest, cfg, *extra):
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg))
    return score.main([str(path), "--root", str(root), "--manifest", str(manifest),
                       "--ledger", str(tmp_path / "LEDGER.md"), "--recheck-sample", "0",
                       "--bank", str(tmp_path / "bank.db"), *extra])  # fmt: skip


def test_score_end_to_end_on_dev_papers(tmp_path, sealed, monkeypatch, capsys, dev_states):
    root, manifest, texts = sealed
    fake = GoldChecker(texts)
    import texclaim.check

    monkeypatch.setattr(texclaim.check, "make_verifier", lambda s: fake)
    cfg = {"name": "test", "model": "fake/gold",
           "dependencies": {"detect": "free", "verify": "model", "verify_checks": 2}}  # fmt: skip
    assert run_score(tmp_path, root, manifest, cfg, "--full", "--runs", "2") == 0
    out = capsys.readouterr().out
    assert fake.calls > 0
    assert "Decision set (natural + real): 3 documents" in out
    assert "Stress (diagnostic, not in the decision): 1 documents" in out
    m = re.search(r"\| Precision of cascading links, lenient[^|]*\| (\S+)", out)
    assert m and float(m.group(1)) == 1.0  # the fake verifies only gold links
    m = re.search(r"\| Specificity on hard negatives[^|]*\| (\S+)", out)
    assert m and float(m.group(1)) == 1.0
    # per-link rows stay in the sealed folder; the cache folders are gone
    runs = list((root / "runs").glob("*/r*"))
    assert len(runs) == 2 and all((r / "rows.jsonl").exists() for r in runs)
    assert not any((r / "cache").exists() or (r / "docs").exists() for r in runs)
    # no sentence text in the output
    words = []
    for folder in dev_states.values():
        idx = anchors.Index(anchors.load_claims(folder / ".texclaim" / "state.db"))
        words += [c.text.split() for c in idx.claims]
    low = out.lower()
    for w in words:
        for i in range(0, max(1, len(w) - 4)):
            chunk = " ".join(w[i : i + 5]).lower()
            if len(w) >= 5:
                assert chunk not in low, chunk
    # the ledger has the run, and a second run of the same configuration is refused
    ledger = (tmp_path / "LEDGER.md").read_text()
    assert ledger.count(f"`{score.config_hash(cfg)[:16]}`") == 1
    assert score.ledger_rows(tmp_path / "LEDGER.md")[-1]["mode"] == "full"
    assert run_score(tmp_path, root, manifest, cfg, "--full") == 2
    assert "refusing a second run" in capsys.readouterr().out
    # a burned re-score: answers come from the bank (run 1 = repeat r0), no call
    before = fake.calls
    assert run_score(tmp_path, root, manifest, cfg, "--full", "--runs", "1", "--burn") == 0
    assert fake.calls == before
    rows = score.ledger_rows(tmp_path / "LEDGER.md")
    assert len(rows) == 2 and all(r["complete"] for r in rows)
    assert "| yes | " in (tmp_path / "LEDGER.md").read_text().splitlines()[-1]


def test_score_refuses_a_changed_sealed_file(tmp_path, sealed):
    root, manifest, _texts = sealed
    g = root / "gold" / "gnn_en.jsonl"
    g.write_text(g.read_text() + "\n")
    with pytest.raises(SystemExit):
        run_score(tmp_path, root, manifest, {"name": "x", "model": "demo"})


def test_recheck_after_counts_capped_statements(tmp_path, dev_states, monkeypatch):
    import shutil

    from texclaim.deps import service as ls

    folder = tmp_path / "doc"
    shutil.copytree(dev_states["gnn_en"], folder)
    idx = anchors.Index(anchors.load_claims(folder / ".texclaim" / "state.db"))
    dep = idx.find("PropMix improves accuracy by more than four points over GCN on every")
    prem = idx.find("On Cora, PropMix reaches 84.1% accuracy, compared with 81.6% for our GCN")
    ls.edit(folder, "add", dep.key, prem.key, kind="derives")
    monkeypatch.setenv("TEXCLAIM_CACHE_DIR", str(tmp_path / "cache"))
    after, calls = score.recheck_after(folder, prem.key, {"model": "demo"}, tmp_path / "cache")
    assert after is not None and calls >= 0
    assert not (tmp_path / "doc.recheck").exists()


# ---- the frozen L4 configurations (PLAN_LINKS L3) ----
CONFIGS = HOLD / "configs"


def test_frozen_l4_configs_match_their_hashes_and_load(tmp_path):
    from texclaim.config import load_settings
    from texclaim.deps import detect as dd
    from texclaim.deps import service as ls

    files = sorted(CONFIGS.glob("*.json"))
    assert [f.stem for f in files] == ["alt_a_one_check", "alt_b_second_model",
                                       "fallback_c_strict", "primary"]  # fmt: skip
    recorded = {}
    for ln in (CONFIGS / "L4.sha256").read_text().splitlines():
        if ln.strip() and not ln.startswith("#"):
            fh, chash, name = ln.split()
            recorded[name] = (fh, chash)
    loaded = {}
    for f in files:
        cfg = json.loads(f.read_text())
        fh, chash = recorded[f.name]
        assert score.sha256(f) == fh, f.name
        assert score.config_hash(cfg) == chash, f"{f.name}: the configuration changed"
        folder = tmp_path / f.stem
        folder.mkdir()
        score.write_config(folder, cfg)
        s = load_settings(folder, cli={"model": cfg["model"]})
        dep = s.dependencies
        assert dep.detect == "auto" and dep.verify == "model" and dep.verify_batch == 8
        # every check model counts as trusted in the scored run (commit 8c9ca2a)
        assert ls.measured(s)
        assert all(dd.trusted(m, "auto", dep.trusted_models) for _f, m in ls.check_models(s))
        loaded[f.stem] = dep
    assert loaded["primary"].verify_checks == 2 and loaded["primary"].verify_tiebreak
    assert loaded["alt_a_one_check"].verify_checks == 1
    assert "cli:claude" in loaded["alt_b_second_model"].verify_models
    c = loaded["fallback_c_strict"]
    assert c.verify_checks == 3 and not c.verify_tiebreak and c.verify_models[1] == "cli:claude"


def test_score_runs_the_primary_shape_on_dev_papers(tmp_path, sealed, monkeypatch, capsys):
    root, manifest, texts = sealed
    fake = GoldChecker(texts)
    import texclaim.check

    monkeypatch.setattr(texclaim.check, "make_verifier", lambda s: fake)
    cfg = json.loads((CONFIGS / "primary.json").read_text())
    cfg = {**cfg, "name": "primary-shape", "model": "fake/gold"}
    assert run_score(tmp_path, root, manifest, cfg, "--full", "--runs", "1") == 0
    out = capsys.readouterr().out
    m = re.search(r"\| Precision of cascading links, lenient[^|]*\| (\S+)", out)
    assert m and float(m.group(1)) == 1.0


# ---- the fast tier and the answer bank (PLAN_LINKS "Fast tier") ----
def _fast(tmp_path, root, manifest, cfg, *extra):
    return run_score(tmp_path, root, manifest, cfg, "--fast", "--concurrency", "4", *extra)


PRIMARY_SHAPE = {"name": "p", "model": "fake/gold",
                 "dependencies": {"detect": "free", "verify": "model", "verify_checks": 2,
                                  "verify_batch": 8, "verify_tiebreak": True}}  # fmt: skip


def test_fast_tier_scores_the_sample_and_a_warm_rescore_makes_no_call(
    tmp_path, sealed, monkeypatch, capsys, dev_states
):
    root, manifest, texts = sealed
    fake = GoldChecker(texts)
    import texclaim.check

    monkeypatch.setattr(texclaim.check, "make_verifier", lambda s: fake)
    assert _fast(tmp_path, root, manifest, PRIMARY_SHAPE, "--runs", "2") == 0
    out = capsys.readouterr().out
    cold = fake.calls
    assert cold > 0 and "fast tier" in out and "INCOMPLETE" not in out
    assert "Decision set (natural + real): 3 documents" in out
    m = re.search(r"\| Checks verify required gold links[^|]*\| (\S+)", out)
    assert m and float(m.group(1)) == 1.0
    m = re.search(r"\| Specificity on hard negatives[^|]*\| (\S+) \[", out)
    assert m and float(m.group(1)) == 1.0
    row = score.ledger_rows(tmp_path / "LEDGER.md")[-1]
    assert row["mode"] == "fast" and row["complete"] and row["sample"] != "all"
    # same configuration and sample: refused; with --burn it is scored from the bank
    assert _fast(tmp_path, root, manifest, PRIMARY_SHAPE, "--runs", "2") == 2
    assert "refusing a second run" in capsys.readouterr().out
    assert _fast(tmp_path, root, manifest, PRIMARY_SHAPE, "--runs", "2", "--burn") == 0
    assert fake.calls == cold
    assert "0 asked" in capsys.readouterr().out
    # a third repeat index is new: only it is asked
    assert _fast(tmp_path, root, manifest, PRIMARY_SHAPE, "--runs", "3", "--burn") == 0
    assert 0 < fake.calls - cold <= cold
    # per-item rows stay in the sealed folder, no sentence text in the output
    assert list((root / "runs").glob("*/fast-*/rows.jsonl"))
    low = out.lower()
    for folder in dev_states.values():
        idx = anchors.Index(anchors.load_claims(folder / ".texclaim" / "state.db"))
        for c in idx.claims:
            w = c.text.split()
            for i in range(0, max(0, len(w) - 4)):
                assert " ".join(w[i : i + 5]).lower() not in low


def test_a_subset_configuration_is_scored_from_the_bank(tmp_path, sealed, monkeypatch, capsys):
    root, manifest, texts = sealed
    fake = GoldChecker(texts)
    import texclaim.check

    monkeypatch.setattr(texclaim.check, "make_verifier", lambda s: fake)
    assert _fast(tmp_path, root, manifest, PRIMARY_SHAPE, "--runs", "2") == 0
    cold = fake.calls
    one = {"name": "a", "model": "fake/gold",
           "dependencies": {"detect": "free", "verify": "model", "verify_checks": 1,
                            "verify_batch": 8, "verify_tiebreak": False}}  # fmt: skip
    assert _fast(tmp_path, root, manifest, one, "--runs", "2") == 0  # one check = the first of two
    assert fake.calls == cold
    # a different batch size changes requests, not item answers: still no call
    two_b4 = {
        **PRIMARY_SHAPE,
        "name": "b4",
        "dependencies": {**PRIMARY_SHAPE["dependencies"], "verify_batch": 4},
    }
    assert _fast(tmp_path, root, manifest, two_b4, "--runs", "2") == 0
    assert fake.calls == cold
    # a third framing on every item asks only that framing
    three = {**PRIMARY_SHAPE, "name": "c",
             "dependencies": {**PRIMARY_SHAPE["dependencies"], "verify_checks": 3,
                              "verify_tiebreak": False}}  # fmt: skip
    assert _fast(tmp_path, root, manifest, three, "--runs", "2") == 0
    added = fake.calls - cold
    assert 0 < added < cold


def test_the_deadline_stops_calls_and_marks_the_run_incomplete(
    tmp_path, sealed, monkeypatch, capsys
):
    root, manifest, texts = sealed
    fake = GoldChecker(texts)
    import texclaim.check

    monkeypatch.setattr(texclaim.check, "make_verifier", lambda s: fake)
    # stop time already past: no call starts
    code = _fast(tmp_path, root, manifest, PRIMARY_SHAPE, "--deadline", "1", "--margin", "5")
    out = capsys.readouterr().out
    assert code == 3 and fake.calls == 0 and "INCOMPLETE" in out
    assert "| Sampled items answered" in out
    row = score.ledger_rows(tmp_path / "LEDGER.md")[-1]
    assert row["mode"] == "fast" and not row["complete"]
    # an incomplete scoring may be continued without --burn; it fills the bank
    assert _fast(tmp_path, root, manifest, PRIMARY_SHAPE) == 0
    assert fake.calls > 0
    # slow calls: those not started before the stop time are refused
    slow = GoldChecker(texts, delay=1.5)
    monkeypatch.setattr(texclaim.check, "make_verifier", lambda s: slow)
    cfg = {**PRIMARY_SHAPE, "name": "slow", "model": "fake/slow"}
    code = run_score(tmp_path, root, manifest, cfg, "--fast", "--concurrency", "1",
                     "--deadline", "3", "--margin", "0")  # fmt: skip
    assert code == 3 and 0 < slow.calls < 6


def test_the_fast_sample_is_fixed_and_independent_of_answers(tmp_path, sealed):
    root, _manifest, _texts = sealed
    cfg = PRIMARY_SHAPE
    docs = score.documents(root, score.DECISION + score.DIAGNOSTIC)

    def draw(work, sizes=score.FAST_SIZES):
        return [score.prepare_fast(root, d, s, work, cfg, sizes) for d, s in docs]

    a, b = draw(tmp_path / "w1"), draw(tmp_path / "w2")
    assert [x.pools for x in a] == [x.pools for x in b]
    assert score.sample_hash(a, score.FAST_SIZES) == score.sample_hash(b, score.FAST_SIZES)
    natural = [x for x in a if x.stratum == "natural"]
    assert natural and all(
        len(x.pools["required"]) == score.FAST_SIZES["natural"]["required"] for x in natural
    )
    assert all(not any(x.pools.values()) for x in a if x.stratum == "stress")
    # the pools come from gold, negatives and the free detectors only: no model, no bank
    for x in a:
        assert not set(x.pools["negative"]) & set(x.gold)
        assert not set(x.pools["wrong"]) & set(x.gold)
    # another size gives another sample (and hash); the order rule keeps the first items
    small = {**score.FAST_SIZES, "natural": {**score.FAST_SIZES["natural"], "required": 1}}
    c = draw(tmp_path / "w3", small)
    assert score.sample_hash(c, small) != score.sample_hash(a, score.FAST_SIZES)
    for x, y in zip(a, c, strict=True):
        assert y.pools["required"] == x.pools["required"][: len(y.pools["required"])]


def test_sizes_are_refused_outside_dev(tmp_path, sealed):
    root, manifest, _t = sealed
    with pytest.raises(SystemExit):
        run_score(tmp_path, root, manifest, PRIMARY_SHAPE, "--sizes", "required=1")
