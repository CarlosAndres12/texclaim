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

    def __init__(self, gold_texts: set[tuple[str, str]]):
        self.gold = gold_texts
        self.calls = 0

    async def ask(self, messages, max_tokens=2000):
        self.calls += 1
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
    """A sealed-like folder built from the development papers and their gold."""
    import shutil
    import sqlite3

    from texclaim.deps import detect as dd

    root = tmp_path / "sealed"
    texts: set[tuple[str, str]] = set()
    for paper, folder in dev_states.items():
        shutil.copytree(folder, root / "work" / paper)
        (root / "work" / paper / ".texclaim" / "config.toml").write_text(build.CHECK_CONFIG)
        (root / "meta").mkdir(parents=True, exist_ok=True)
        stratum = "stress" if paper == "eficiencia_es" else "natural"
        (root / "meta" / f"{paper}.json").write_text(json.dumps({"stratum": stratum}))
        (root / "gold").mkdir(exist_ok=True)
        shutil.copy(HOLD / "dev" / f"{paper}.jsonl", root / "gold" / f"{paper}.jsonl")
        db = folder / ".texclaim" / "state.db"
        idx = anchors.Index(anchors.load_claims(db))
        gold_all, req = build.dev_gold(paper, db)
        negs = build.negatives(idx, gold_all, req, [], paper)
        (root / "negatives").mkdir(exist_ok=True)
        with (root / "negatives" / f"{paper}.jsonl").open("w") as f:
            for n in negs:
                f.write(json.dumps(n) + "\n")
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        try:
            sents = {s.key: s.text for s in dd.sentences(conn)}
        finally:
            conn.close()
        texts |= {(sents[d], sents[p]) for d, p in gold_all}
    manifest = tmp_path / "MANIFEST.sha256"
    lines = [f"{score.sha256(p)}  sealed/{p.relative_to(root).as_posix()}"
             for p in sorted(root.rglob("*")) if p.is_file()]  # fmt: skip
    manifest.write_text("\n".join(lines) + "\n")
    return root, manifest, texts


def run_score(tmp_path, root, manifest, cfg, *extra):
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg))
    return score.main([str(path), "--root", str(root), "--manifest", str(manifest),
                       "--ledger", str(tmp_path / "LEDGER.md"), "--recheck-sample", "0",
                       *extra])  # fmt: skip


def test_score_end_to_end_on_dev_papers(tmp_path, sealed, monkeypatch, capsys, dev_states):
    root, manifest, texts = sealed
    fake = GoldChecker(texts)
    import texclaim.check

    monkeypatch.setattr(texclaim.check, "make_verifier", lambda s: fake)
    cfg = {"name": "test", "model": "fake/gold",
           "dependencies": {"detect": "free", "verify": "model", "verify_checks": 2}}  # fmt: skip
    assert run_score(tmp_path, root, manifest, cfg, "--runs", "2") == 0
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
    assert run_score(tmp_path, root, manifest, cfg) == 2
    assert "refusing a second run" in capsys.readouterr().out
    assert run_score(tmp_path, root, manifest, cfg, "--runs", "1", "--burn") == 0
    assert (tmp_path / "LEDGER.md").read_text().count("| yes |") == 1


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
    assert run_score(tmp_path, root, manifest, cfg, "--runs", "1") == 0
    out = capsys.readouterr().out
    m = re.search(r"\| Precision of cascading links, lenient[^|]*\| (\S+)", out)
    assert m and float(m.group(1)) == 1.0
