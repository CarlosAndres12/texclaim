import asyncio
import json

import pytest
from metrics import evaluate, release_bar, wilson
from perturb import (
    change_numbers,
    drop_qualifier,
    flip_comparative,
    perturb_items,
    widen_scope,
)
from run import load_gold, main, run_items, summarize
from scifact import load_scifact

from texclaim.config import Settings
from texclaim.models import VerifierOutput
from texclaim.verifier.fake import FakeVerifier, default_output

SRC = (
    "We evaluate on ImageNet. Our method reaches 84.2% accuracy without pretraining. "
    "Training uses 8 GPUs for two days and a cosine learning rate schedule with warmup. "
    "The model outperforms the baseline on average, and it may transfer to other datasets."
)


def item(i, label, claim="The method reaches 84.2% accuracy [@k].", key="k", src=SRC):
    return {
        "id": i,
        "claim": claim,
        "key": key,
        "source_id": key,
        "source_text": src,
        "label": label,
    }


def test_wilson_known_values():
    lo, hi = wilson(8, 10)
    assert (round(lo, 3), round(hi, 3)) == (0.49, 0.943)
    assert wilson(0, 0) == (0.0, 1.0)
    lo, hi = wilson(0, 10)
    assert lo == 0.0 and 0.25 < hi < 0.30
    lo, hi = wilson(10, 10)
    assert hi == 1.0 and 0.72 < lo < 0.73


def test_metrics_precision_recall_confusion():
    pairs = (
        [("SUPPORTED", "SUPPORTED")] * 8
        + [("SUPPORTED", "CONTRADICTED")] * 2
        + [("CONTRADICTED", "CONTRADICTED")] * 6
        + [("CONTRADICTED", "SUPPORTED")] * 2
        + [("NOT_FOUND", "UNCHECKABLE")]
    )
    m = evaluate(pairs)
    c = m["per_verdict"]["CONTRADICTED"]
    assert (c["precision"]["k"], c["precision"]["n"]) == (6, 8)
    assert (c["recall"]["k"], c["recall"]["n"]) == (6, 8)
    assert c["precision"]["value"] == 0.75
    assert m["confusion"]["SUPPORTED"] == {"SUPPORTED": 8, "CONTRADICTED": 2}
    assert m["false_alarm_rate"]["value"] == 0.2 and m["n"] == len(pairs)
    assert m["per_verdict"]["NOT_FOUND"]["precision"]["value"] is None  # never predicted
    bar = release_bar(m)
    assert not bar["pass"] and not bar["checks"]["contradicted_precision"]["pass"]
    good = release_bar(
        evaluate([("SUPPORTED", "SUPPORTED")] * 10 + [("CONTRADICTED", "CONTRADICTED")] * 5)
    )
    assert good["pass"]


def test_perturbations():
    assert change_numbers("It reaches 84.2% on 3 datasets.") != "It reaches 84.2% on 3 datasets."
    assert "84.2" not in change_numbers("It reaches 84.2% accuracy.")
    assert flip_comparative("A outperforms B.") == "A underperforms B."
    assert drop_qualifier("It only works approximately.") == "It works approximately."
    assert widen_scope("Some models fail.") == "all models fail."
    assert change_numbers("no digits here") is None and flip_comparative("neutral") is None


def test_perturb_items_labels_and_swap():
    base = [
        item("a", "SUPPORTED", "A outperforms B by 3.2% on average [@x].", "x"),
        item("b", "SUPPORTED", "Some models only work at night [@y].", "y", src="Night text."),
        item("c", "CONTRADICTED"),
    ]
    out = perturb_items(base)
    by = {o["id"]: o for o in out}
    assert (
        by["a+number"]["label"] == "CONTRADICTED" and by["a+comparative"]["label"] == "CONTRADICTED"
    )
    assert by["a+qualifier"]["label"] == "PARTIALLY_SUPPORTED"
    assert by["b+scope"]["label"] == "PARTIALLY_SUPPORTED"
    assert by["a+swap"]["label"] == "NOT_FOUND" and by["a+swap"]["source_text"] == "Night text."
    assert not any(o["origin_id"] == "c" for o in out)  # only SUPPORTED units are perturbed


def test_load_gold_skips_example_and_comments(tmp_path):
    (tmp_path / "example.jsonl").write_text(json.dumps(item("e", "SUPPORTED")) + "\n")
    (tmp_path / "mine.jsonl").write_text(
        "# comment\n"
        + json.dumps(
            {"id": "m", "claim": "c", "key": "k", "label": "SUPPORTED", "source_text": "t"}
        )
        + "\n"
    )
    got = load_gold(tmp_path)
    assert [g["id"] for g in got] == ["m"] and got[0]["source_id"] == "k"


def test_run_items_scores_a_scripted_model(tmp_path):
    def responder(req):
        o = default_output(req)
        if "outperforms" in req.unit.text_norm:
            return VerifierOutput(**{**o.model_dump(), "verdict": "CONTRADICTED",
                                     "what_is_wrong": "x", "what_source_says": "y"})  # fmt: skip
        return o

    items = [
        item("s1", "SUPPORTED"),
        item("c1", "CONTRADICTED", "The model outperforms the baseline by 9% [@k]."),
        item("s2", "SUPPORTED", "Training uses 8 GPUs [@k]."),
    ]
    rows = asyncio.run(run_items(items, FakeVerifier(responder), Settings(), tmp_path))
    assert [r["pred"] for r in rows] == ["SUPPORTED", "CONTRADICTED", "SUPPORTED"]
    s = summarize(rows)
    assert s["metrics"]["per_verdict"]["CONTRADICTED"]["precision"]["value"] == 1.0
    assert s["release_bar"]["pass"] and s["cost_per_unit_usd"] == pytest.approx(0.001)


def test_provider_errors_are_counted_not_fatal(tmp_path):
    rows = asyncio.run(
        run_items([item("e1", "SUPPORTED")], FakeVerifier(fail_keys={"k"}), Settings(), tmp_path)
    )
    assert rows[0]["pred"] == "ERROR" and summarize(rows)["errors"] == 1


def test_main_writes_results_file(tmp_path, capsys):
    gold = tmp_path / "gold"
    gold.mkdir()
    lines = [item(f"u{i}", "SUPPORTED", f"Training uses 8 GPUs, claim {i} [@k].") for i in range(3)]
    (gold / "g.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
    out = tmp_path / "results"
    code = main(["--model", "fake/model", "--gold", str(gold), "--out", str(out), "--fake",
                 "--perturb"])  # fmt: skip
    assert code == 0
    (path,) = out.glob("*-fake_model.json")
    res = json.loads(path.read_text())
    assert res["model"] == "fake/model" and res["n_items"] >= 3
    assert "per_verdict" in res["metrics"] and "release_bar" in res and res["rows"]
    assert "release bar:" in capsys.readouterr().out
    assert main(["--model", "m", "--gold", str(tmp_path / "empty"), "--fake"]) == 2


def test_scifact_loader(tmp_path):
    (tmp_path / "corpus.jsonl").write_text(
        "\n".join(
            json.dumps({"doc_id": i, "title": "t", "abstract": [f"Abstract {i}."]})
            for i in (1, 2, 3)
        )  # fmt: skip
    )
    claims = [
        {
            "id": 10,
            "claim": "A",
            "evidence": {"1": [{"sentences": [0], "label": "SUPPORT"}]},
            "cited_doc_ids": [1],
        },
        {
            "id": 11,
            "claim": "B",
            "evidence": {"2": [{"sentences": [0], "label": "CONTRADICT"}]},
            "cited_doc_ids": [2],
        },
        {"id": 12, "claim": "C", "evidence": {}, "cited_doc_ids": [3]},
    ]
    (tmp_path / "claims_dev.jsonl").write_text("\n".join(json.dumps(c) for c in claims))
    got = load_scifact(tmp_path)
    assert [g["label"] for g in got] == ["SUPPORTED", "CONTRADICTED", "UNCHECKABLE"]
    assert all(g["scope"] == "abstract" for g in got) and got[0]["source_text"] == "Abstract 1."
    rows = asyncio.run(run_items(got, FakeVerifier(), Settings(), tmp_path))
    assert all(r["pred"] == "SUPPORTED" for r in rows)  # fake always supports; plumbing only


# ---- end-to-end evaluation on the example papers ------------------------------------------------
def test_papers_gold_plants_apply_to_the_examples(tmp_path):
    import shutil
    from pathlib import Path

    from papers import PAPERS, load_gold, plant

    gold = load_gold()
    assert {g["paper"] for g in gold} == set(PAPERS)
    root = Path(__file__).resolve().parent.parent / "examples"
    for name in PAPERS:
        shutil.copytree(root / name, tmp_path / name)
        items = [g for g in gold if g["paper"] == name]
        assert plant(tmp_path / name, items) == sum(1 for g in items if g.get("perturb"))
    for g in gold:
        assert g["flag"] in (True, False, None) and g["expect"]


def test_papers_scoring():
    from papers import score, summarize

    items = [
        {"paper": "p", "line": 1, "key": "a", "expect": ["SUPPORTED"], "flag": False,
         "perturb": {"from": "1", "to": "2"}},
        {"paper": "p", "line": 2, "key": "b", "expect": ["CONTRADICTED"], "flag": True},
        {"paper": "p", "line": 3, "key": "c", "expect": ["SUPPORTED"], "flag": None},
        {"paper": "p", "line": 4, "key": "d", "expect": ["CONTRADICTED"], "flag": True},
    ]  # fmt: skip
    rep = {"units": [
        {"line": 1, "bib_key": "a", "verdict": "NOT_FOUND"},
        {"line": 2, "bib_key": "b", "verdict": "CONTRADICTED"},
        {"line": 3, "bib_key": "c", "verdict": "PARTIALLY_SUPPORTED"},
    ]}  # fmt: skip
    rows = score(rep, items, perturbed=False)
    s = summarize(rows)
    assert s["findings_precision"]["k"] == 1 and s["findings_precision"]["n"] == 2  # c ignored
    assert s["findings_recall"]["n"] == 2 and s["findings_recall"]["k"] == 1  # d not checked
    assert s["false_alarm_rate"]["value"] == 1.0 and s["not_checked"] == 1
    planted = score(rep, items, perturbed=True)
    assert len(planted) == 1 and planted[0]["correct"] is False and planted[0]["flagged"]


def test_synthetic_gold_matches_the_manuscripts(tmp_path):
    """Every labelled (line, key) in evals/papers/*/gold.jsonl is a unit texclaim checks, every
    planted error applies, and every label is well formed."""
    import shutil
    import subprocess
    import sys

    from papers import papers

    sets = papers("synthetic")
    assert sets, "evals/papers/ has no manuscripts"
    verdicts = {"SUPPORTED", "PARTIALLY_SUPPORTED", "CONTRADICTED", "NOT_FOUND", "UNCHECKABLE"}
    for name, src in sets.items():
        from papers import load_gold, plant

        items = load_gold(src / "gold.jsonl")
        assert items and all(g["paper"] == name for g in items)
        for g in items:
            assert g["flag"] in (True, False, None) and set(g["expect"]) <= verdicts, g
            assert g["flag"] is not False or g["expect"][0] in ("SUPPORTED", "UNCHECKABLE"), g
        assert len({(g["line"], g["key"]) for g in items}) == len(items), f"{name}: duplicates"
        copy = tmp_path / name
        shutil.copytree(src, copy, ignore=shutil.ignore_patterns("gold.jsonl"))
        out = subprocess.run(
            [sys.executable, "-c", "from texclaim.cli import app; app()", "check", str(copy),
             "--dry-run", "--offline", "--model", "demo"],
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        units = set()
        for line in out.splitlines():
            head, _, rest = line.partition(" [")
            if ":" in head and "]" in rest:
                keys = rest.split("] ", 1)[1].split(": ", 1)[0]  # figure keys hold ":"
                units |= {(int(head.rsplit(":", 1)[1]), k.strip()) for k in keys.split(",")}
        missing = [(g["line"], g["key"]) for g in items if (g["line"], g["key"]) not in units]
        assert not missing, f"{name}: labelled but not checked: {missing}"
        planted = tmp_path / f"{name}+planted"
        shutil.copytree(copy, planted)
        assert plant(planted, items) == sum(1 for g in items if g.get("perturb"))


def test_main_file_ignores_reports_and_resume_keeps_state(tmp_path):
    from papers import _fresh_copy, _main_file

    src = tmp_path / "src"
    src.mkdir()
    (src / "vision_es.md").write_text("x\n", encoding="utf-8")
    (src / "texclaim_report.md").write_text("report\n", encoding="utf-8")  # sorts first
    assert _main_file(src).name == "vision_es.md"
    dst = tmp_path / "dst"
    _fresh_copy(src, dst)
    assert not (dst / "texclaim_report.md").exists()
    (dst / ".texclaim").mkdir()
    (dst / ".texclaim" / "state.db").write_text("finished checks", encoding="utf-8")
    _fresh_copy(src, dst)  # a second run with --keep resumes from the saved state
    assert (dst / ".texclaim" / "state.db").read_text(encoding="utf-8") == "finished checks"
