"""Phase 23: claim keys and inventory, human verdicts, re-anchoring, report rebuilds."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fixtures.make_pdfs import paper_pdf
from texclaim.check import CheckOptions, run_check
from texclaim.cli import app
from texclaim.config import InternalSettings, Settings
from texclaim.db.state_store import open_db
from texclaim.init_project import GITIGNORE, ensure_gitignore
from texclaim.parser import parse_manuscript
from texclaim.planner import load_units
from texclaim.reporting.json_report import fail_matches
from texclaim.reporting.markdown import esc
from texclaim.reporting.write import convert_report, write_reports
from texclaim.verdicts import anchor, service, store
from texclaim.verdicts.keys import assign_keys, base_key, key_text
from texclaim.verdicts.view import own_verdict
from texclaim.verifier.fake import FakeVerifier, default_output

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
TEX = r"""\documentclass{article}
\begin{document}
\begin{abstract}
We show that our model improves accuracy by 12 points over the baseline.
\end{abstract}
\section{Introduction}
Transformers reach 28.4 BLEU on translation \cite{a}. Residual networks are very deep \cite{b}.
\section{Results}
Our model reaches 85\% accuracy while the baseline reaches 80\% on the test set.
Training our model takes 2.1 hours compared with 4.0 hours for the baseline model.
\section{Conclusions}
Our model improves accuracy by 12 points, which is a large gain overall.
\bibliography{refs}
\end{document}
"""
BIB = """@article{a, title={Attention is all you need}, author={Vaswani, Ashish}, year={2017}}
@article{b, title={Deep residual learning}, author={He, Kaiming}, year={2016}}
"""
BODY = "This study reports careful measurements of widgets under many conditions. " * 6


class Fake(FakeVerifier):
    model = "fake/model"


@pytest.fixture
def paper(tmp_path):
    p = tmp_path / "paper"
    (p / "papers").mkdir(parents=True)
    (p / "main.tex").write_text(TEX)
    (p / "refs.bib").write_text(BIB)
    (p / "papers/a.pdf").write_bytes(paper_pdf("Attention is all you need", "Ashish Vaswani",
                                               [BODY, BODY]))  # fmt: skip
    (p / "papers/b.pdf").write_bytes(paper_pdf("Deep residual learning", "Kaiming He",
                                               [BODY, BODY]))  # fmt: skip
    return p


def check(paper, verifier, *, settings=None, **kw):
    settings = settings or Settings(offline=True, model="fake/model")
    opts = CheckOptions(cache_dir=paper.parent / "gc", concurrency=2, **kw)
    out = run_check(paper, settings, verifier, opts)
    write_reports(paper, settings, out, cache_dir=paper.parent / "gc")
    return out


def report(paper):
    return json.loads((paper / "texclaim_report.json").read_text())


def claim(rep, start):
    return next(c for c in rep["claims"] if c["text"].startswith(start))


# ---- keys and inventory --------------------------------------------------------------------------
def test_key_ignores_citations_and_numbers_copies():
    assert key_text("Nets are deep [@a; @b].") == "Nets are deep."
    assert base_key("Nets are deep [@a].") == base_key("Nets are deep.")
    assert base_key("Nets are deep.") != base_key("Nets are shallow.")

    class C:
        def __init__(self, t):
            self.text_norm = t

    cs = [C("Same words here."), C("Other."), C("Same words here [@x].")]
    assign_keys(cs)
    assert cs[2].claim_key == cs[0].claim_key + "#2" and cs[0].ordinal == 1


def test_inventory_without_internal_checks_adds_no_units(paper):
    s = Settings(offline=True, model="fake/model", internal=InternalSettings(enabled=False))
    v = Fake()
    check(paper, v, settings=s)
    conn = open_db(paper)
    rows = conn.execute("SELECT origin, COUNT(*) n FROM claims GROUP BY origin").fetchall()
    origins = {r["origin"]: r["n"] for r in rows}
    units = load_units(conn, s)
    conn.close()
    assert origins["cited"] == 2 and origins["uncited"] >= 3
    assert {u.bib_key for u in units} == {"a", "b"} and v.calls == 2
    rep = report(paper)
    assert rep["run"]["counts"]["claims"] == 2 and len(rep["claims"]) == origins["uncited"] + 2
    # a verdict on an uncited statement works without any check of it
    r = CliRunner().invoke(app, ["verdict", "L9", "false", str(paper), "--note", "it is 83%"])
    assert r.exit_code == 0, r.output
    c = claim(report(paper), "Our model reaches 85%")
    assert c["effective_verdict"] == "CONTRADICTED" and c["own_verdict"] is None
    assert any(f["kind"] == "human" for f in report(paper)["findings"])


def test_inventory_keeps_unit_keys_of_cited_claims(paper):
    """Extracting uncited sentences changes nothing for cited ones (no re-keying)."""
    cited_only = [c for c in parse_manuscript(paper, internal=False).claims]
    with_inventory = [c for c in parse_manuscript(paper, internal=True).claims
                      if c.origin == "cited"]  # fmt: skip
    fields = ("claim_hash", "text_norm", "context_norm", "prev_norm", "para_norm", "line_start")
    assert [[getattr(c, f) for f in fields] for c in cited_only] == [
        [getattr(c, f) for f in fields] for c in with_inventory
    ]


def _as_v3(paper):
    """Make the state look like texclaim before phase 23 wrote it (schema 4, no keys, report 1)."""
    conn = sqlite3.connect(paper / ".texclaim/state.db")
    conn.executescript(
        "DROP VIEW current_results; DROP INDEX results_by_context; DROP TABLE unit_context;"
        " ALTER TABLE verification_results DROP COLUMN context_hash;"
        " ALTER TABLE verification_results DROP COLUMN table_json; DROP TABLE source_tables;"
        " CREATE VIEW current_results AS SELECT r.* FROM verification_results r WHERE"
        " r.result_id = (SELECT MAX(result_id) FROM verification_results"
        " WHERE unit_key = r.unit_key);"
        " DROP INDEX claims_by_key; ALTER TABLE claims DROP COLUMN claim_key;"
        " ALTER TABLE claims DROP COLUMN ordinal; ALTER TABLE claims DROP COLUMN attribution;"
        " ALTER TABLE claims DROP COLUMN document;"
        " DROP TABLE self_spans; DROP TABLE claim_links;"
        " DROP TABLE figures; PRAGMA user_version = 4;"
    )
    conn.close()
    rep = report(paper)
    rep["schema_version"] = 1
    for k in ("claims", "reanchor"):
        rep.pop(k)
    (paper / "texclaim_report.json").write_text(json.dumps(rep))


def test_v3_project_reruns_with_zero_calls(paper):
    v = Fake()
    check(paper, v)
    assert v.calls >= 4
    before = {u["id"] for u in report(paper)["units"]}
    _as_v3(paper)
    v2 = Fake()
    out = check(paper, v2)
    assert v2.calls == 0 and out.queue == []
    rep = report(paper)
    assert rep["schema_version"] == 2 and {u["id"] for u in rep["units"]} == before
    assert all(c["key"].startswith("K-") for c in rep["claims"])


@pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")
@pytest.mark.parametrize("example", ["latex", "markdown", "word"])
def test_examples_rerun_with_zero_calls(tmp_path, example):
    p = tmp_path / example
    shutil.copytree(EXAMPLES / example, p)
    v = Fake()
    check(p, v)
    assert v.calls > 0
    v2 = Fake()
    assert check(p, v2).queue == [] and v2.calls == 0


# ---- own verdict ---------------------------------------------------------------------------------
def test_own_verdict_rule_r4():
    S, P, N, C, U = ("SUPPORTED", "PARTIALLY_SUPPORTED", "NOT_FOUND", "CONTRADICTED",
                     "UNCHECKABLE")  # fmt: skip
    assert own_verdict([]) == (None, None)
    assert own_verdict([U, U]) == (U, None)
    assert own_verdict([C, S]) == (P, "SOURCES_DISAGREE")
    assert own_verdict([C, N, U]) == (C, None)
    assert own_verdict([N, P]) == (P, None)
    assert own_verdict([N, S, P]) == (S, None)
    assert own_verdict([N, U]) == (N, None)


# ---- scopes, findings, skip-model ----------------------------------------------------------------
def _cited_contradicted(req):
    o = default_output(req)
    if req.unit.bib_key == "a":
        return {**o.model_dump(), "verdict": "CONTRADICTED", "what_is_wrong": "27.3, not 28.4"}
    return o


def test_claim_scope_keeps_cited_findings_and_adds_human(paper):
    check(paper, Fake(_cited_contradicted))
    rep = report(paper)
    f = next(f for f in rep["findings"] if f.get("bib_key") == "a")
    r = CliRunner().invoke(app, ["verdict", "L7", "true", str(paper)])
    assert r.exit_code == 2 and "matches 2 claims" in r.output and "K-" in r.output
    c = claim(rep, "Transformers reach")
    r = CliRunner().invoke(app, ["verdict", c["key"], "true", str(paper), "--note", "checked"])
    assert r.exit_code == 0, r.output
    rep = report(paper)
    # the cited unit keeps its model verdict and its finding: a true statement can still cite a
    # source that does not say it
    u = next(u for u in rep["units"] if u["id"] == f["id"])
    assert u["verdict"] == u["effective_verdict"] == "CONTRADICTED"
    assert u["verdict_source"] == "model" and f["id"] in [x["id"] for x in rep["findings"]]
    c = claim(rep, "Transformers reach")
    assert c["effective_verdict"] == "SUPPORTED" and c["own_verdict"] == "CONTRADICTED"
    h = next(x for x in rep["findings"] if x["kind"] == "human")
    assert h["claim_key"] == c["key"] and fail_matches(rep, ["human"]) == [h["id"]]
    assert h["id"] not in fail_matches(rep, ["contradicted"])
    assert "Your verdict: True — checked" in (paper / "texclaim_report.md").read_text()


def test_source_scope_is_the_unit_verdict_and_skips_the_model(paper):
    check(paper, Fake(_cited_contradicted))
    c = claim(report(paper), "Transformers reach")
    r = CliRunner().invoke(app, ["verdict", c["key"], "true", str(paper), "--source", "a",
                                 "--evidence", "attention.pdf#8"])  # fmt: skip
    assert r.exit_code == 0, r.output
    rep = report(paper)
    u = next(u for u in rep["units"] if u["bib_key"] == "a")
    assert u["verdict"] == "CONTRADICTED" and u["effective_verdict"] == "SUPPORTED"
    assert u["human_verdict"]["evidence"] == {"doc": "attention.pdf", "page": "8"}
    assert u["id"] not in [f["id"] for f in rep["findings"]]
    assert fail_matches(rep, ["contradicted"]) == []
    # --force re-checks everything except what a person decided
    v = Fake(_cited_contradicted)
    check(paper, v, force=True)
    assert v.calls > 0 and "a" not in {q.unit.bib_key for q in v.requests}
    u = next(u for u in report(paper)["units"] if u["bib_key"] == "a")
    assert u["effective_verdict"] == "SUPPORTED"
    # clearing gives the unit back to the model
    CliRunner().invoke(app, ["verdict", c["key"], "clear", str(paper), "--source", "a"])
    v = Fake(_cited_contradicted)
    check(paper, v, force=True)
    assert "a" in {q.unit.bib_key for q in v.requests}


def test_claim_scope_replaces_self_units(paper):
    check(paper, Fake())
    rep = report(paper)
    c = claim(rep, "Our model improves accuracy by 12 points")
    unit = next(u for u in rep["units"] if u["id"] in c["units"])
    assert unit["bib_key"] == "@self" and unit["effective_verdict"] == "SUPPORTED"
    CliRunner().invoke(app, ["verdict", c["key"], "false", str(paper)])
    rep = report(paper)
    unit = next(u for u in rep["units"] if u["id"] == unit["id"])
    assert unit["effective_verdict"] == "CONTRADICTED" and unit["verdict_source"] == "human"
    assert unit["id"] in fail_matches(rep, ["contradicted"])
    v = Fake()
    check(paper, v, force=True)
    assert "@self" not in {
        q.unit.bib_key for q in v.requests if q.unit.text_norm.startswith("Our model improves")
    }


def test_review_is_not_a_verdict(paper):
    check(paper, Fake(_cited_contradicted))
    f = next(f for f in report(paper)["findings"] if f.get("bib_key") == "a")
    CliRunner().invoke(app, ["review", f["id"], "dismissed", str(paper), "--note", "fine"])
    CliRunner().invoke(app, ["verdict", "L9", "partly", str(paper)])
    rep = report(paper)
    u = next(u for u in rep["units"] if u["id"] == f["id"])
    assert u["effective_verdict"] == "CONTRADICTED" and u["suppressed"]
    assert claim(rep, "Transformers reach")["human"] is None


def test_verdicts_survive_clean_and_can_be_committed(paper):
    check(paper, Fake())
    gi = paper / ".texclaim/.gitignore"
    gi.write_text("*\n!.gitignore\n!config.toml\n!suppressions.toml\n")  # written by v3
    CliRunner().invoke(app, ["verdict", "L9", "false", str(paper)])
    assert "!verdicts.json" in gi.read_text().splitlines()
    assert CliRunner().invoke(app, ["clean", str(paper)]).exit_code == 0
    assert store.load(paper) and not (paper / ".texclaim/state.db").exists()
    v = Fake()
    check(paper, v)
    assert claim(report(paper), "Our model reaches 85%")["effective_verdict"] == "CONTRADICTED"
    gi.write_text("# mine\n*\n")
    ensure_gitignore(paper)  # a hand-written .gitignore is left alone
    assert gi.read_text() == "# mine\n*\n" and "!verdicts.json" in GITIGNORE


def test_log_and_reviewer(paper, monkeypatch):
    check(paper, Fake())
    monkeypatch.setenv("TEXCLAIM_REVIEWER", "Ana")
    monkeypatch.setattr(store, "LOG_MAX_BYTES", 600)
    for label in ("false", "true", "partly", "clear", "not-applicable"):
        assert CliRunner().invoke(app, ["verdict", "L9", label, str(paper)]).exit_code == 0
    log = (paper / ".texclaim/verdicts.log.jsonl").read_text().splitlines()
    assert 0 < len(log) < 5 and json.loads(log[-1])["to"] == "not-applicable"
    rec = next(iter(store.load(paper).values()))
    assert rec["by"] == "Ana" and rec["reason"] == "NOT_APPLICABLE"
    assert CliRunner().invoke(app, ["verdict", "L9", "maybe", str(paper)]).exit_code == 2


def test_rebuild_needs_no_model(paper, monkeypatch):
    check(paper, Fake())
    import texclaim.check

    def boom(*a, **k):
        raise AssertionError("no verifier may be created for a verdict")

    monkeypatch.setattr(texclaim.check, "make_verifier", boom)
    run_before = report(paper)["run"]
    assert CliRunner().invoke(app, ["verdict", "main.tex:10", "false", str(paper)]).exit_code == 0
    rep = report(paper)
    assert rep["run"]["run_id"] == run_before["run_id"]
    assert rep["run"]["llm_calls"] == run_before["llm_calls"]
    assert "## Your verdicts" in (paper / "texclaim_report.md").read_text()
    out = CliRunner().invoke(app, ["claims", str(paper), "--mine"])
    assert out.exit_code == 0 and "Training our model" in out.output


# ---- re-anchoring --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "old,new",
    [
        ("Our model always beats the baseline.", "Our model usually beats the baseline."),
        ("Model A is faster than model B on GPUs.", "Model A is slower than model B on GPUs."),
        ("Accuracy increased and then decreased.", "Accuracy decreased and then increased."),
        ("Training takes 2.1 h on one GPU.", "Training takes 2.1 min on one GPU."),
        ("Training takes 2.1 h on one GPU.", "Training takes 3.1 h on one GPU."),
        (
            "El modelo mejora la precisión en todos los casos.",
            "El modelo no mejora la precisión en todos los casos.",
        ),
        ("Funciona con el ajuste fino.", "Funciona sin el ajuste fino."),
        ("Results hold for Adam.", "Results hold for SGD."),
        ("The method may work on graphs.", "The method must work on graphs."),
    ],
)
def test_meaning_changes_are_not_cosmetic(old, new):
    assert not anchor.is_cosmetic(old, new)


@pytest.mark.parametrize(
    "old,new",
    [
        ("Our model reaches 91.2% accuracy.", "Our model reaches 91.2 % accuracy!"),
        ("La precisión es 11,2 puntos mayor.", "La precisión es 11.2 puntos mayor."),
        (
            "Our modle reaches high accuracy on the benchmark.",
            "Our model reaches high accuracy on the benchmark.",
        ),
        ("The model reaches high accuracy.", "A model reaches high accuracy."),
        ("Results are good [@a].", "Results are good."),
    ],
)
def test_cosmetic_edits(old, new):
    assert anchor.is_cosmetic(old, new)


def _cands(*texts, file="main.tex", keys=("a",)):
    return [anchor.Candidate(f"K-{i}", t, file, i + 1, i, bib_keys=list(keys))
            for i, t in enumerate(texts)]  # fmt: skip


def _rec(text, key="K-old", **kw):
    return {"claim": key, "scope": "claim", "verdict": "CONTRADICTED", "label": "false",
            "text": text, "file": "main.tex", **kw}  # fmt: skip


def test_reanchor_carries_cosmetic_and_suggests_the_rest():
    claims = _cands("Our model reaches 91.2 % accuracy on the news benchmark!",
                    "Training is usually twice as fast as the baseline.",
                    "Something unrelated about the data set and its licence.")  # fmt: skip
    recs = {
        "K-x": _rec("Our model reaches 91.2% accuracy on the news benchmark.", "K-x"),
        "K-y": _rec("Training is always twice as fast as the baseline.", "K-y"),
        "K-z": _rec("A sentence that was deleted entirely from the text.", "K-z"),
    }
    placed, staying = anchor.reanchor(recs, claims)
    got = {p.target: (p.status, p.candidate, p.reason, p.default_action) for p in placed}
    assert got["K-x"] == ("carried", "K-0", "cosmetic", "confirm")
    assert got["K-y"] == ("suggested", "K-1", "changed", "delete")
    assert got["K-z"][0] == "orphaned" and staying == set()


def test_reanchor_source_scope_needs_the_key_still_cited():
    claims = _cands("Nets are very deep in practice.", keys=("b",))
    rec = {**_rec("Nets are very deep in practice!", "K-x"), "scope": "source", "source": "a"}
    (p,), _ = anchor.reanchor({"K-x|a": rec}, claims)
    assert p.status == "suggested" and p.reason == "not_cited"


def test_reanchor_split_and_merge_are_only_suggested():
    claims = _cands("Our model is fast.", "It is also accurate on every benchmark we tried.")
    rec = _rec("Our model is fast and it is also accurate on every benchmark we tried.")
    (p,), _ = anchor.reanchor({"K-old": rec}, claims)
    assert p.status == "suggested" and p.reason == "split"
    claims = _cands("Our model is fast, and accurate on every benchmark we tried.")
    recs = {
        "K-1x": _rec("Our model is fast, and accurate on every benchmark we tried!", "K-1x"),
        "K-2x": _rec("Our model is fast, and accurate on every benchmark we tried?", "K-2x"),
    }
    placed, _ = anchor.reanchor(recs, claims)
    assert {(p.status, p.reason) for p in placed} == {("suggested", "merge")}


def test_reanchor_ties_and_margin():
    old = "Results are robust to the random seed."
    claims = _cands(
        "Results are robust to the random seeds.", "Results are robust to a random seed."
    )
    (p,), _ = anchor.reanchor({"K-old": _rec(old)}, claims)
    assert p.status == "suggested" and p.reason == "similar"  # no unique best (margin < 5)
    # identical copies: neighbours break the tie, then reading order
    claims = _cands("Results are robust to the random seed!", "Middle.",
                    "Results are robust to the random seed!")  # fmt: skip
    claims[2].prev = "Middle."
    (p,), _ = anchor.reanchor({"K-old": _rec(old, prev="Middle.")}, claims)
    assert p.status == "carried" and p.candidate == "K-2"
    (p,), _ = anchor.reanchor({"K-old": _rec(old)}, claims)
    assert p.status == "carried" and p.candidate == "K-0"


def test_deleted_neighbour_and_copies():
    a, b, c = "First sentence of the paper here.", "We repeat this exact claim.", "Last one."
    # a verdict on the second copy: the first copy is deleted, so the ordinals shift
    claims = [anchor.Candidate("K-b", b, "m.tex", 5, 0, "Middle bit here.", c)]
    rec = _rec(b, "K-b#2", prev="Middle bit here.", next=c, copies=2)
    (p,), staying = anchor.reanchor({"K-b#2": rec}, claims)
    assert p.status == "carried" and p.candidate == "K-b" and p.reason == "moved"
    # the first copy keeps its verdict when another copy (with other neighbours) disappears
    claims = [anchor.Candidate("K-b", b, "m.tex", 2, 0, a, c)]
    rec = _rec(b, "K-b", prev=a, next="Middle bit here.", copies=2)
    placed, staying = anchor.reanchor({"K-b": rec}, claims)
    assert placed == [] and staying == {"K-b"}
    # a single sentence whose neighbour was deleted stays where it is
    rec = _rec(b, "K-b", prev="Deleted neighbour.", next=c)
    placed, staying = anchor.reanchor({"K-b": rec}, claims)
    assert placed == [] and staying == {"K-b"}


def test_reanchor_end_to_end_confirm_attach_delete(paper):
    check(paper, Fake())
    r1 = CliRunner().invoke(app, ["verdict", "L10", "false", str(paper)])
    r2 = CliRunner().invoke(app, ["verdict", "L9", "true", str(paper)])
    assert r1.exit_code == r2.exit_code == 0
    tex = paper / "main.tex"
    tex.write_text(tex.read_text()
                   .replace("2.1 hours compared", "2.1 hours, compared")
                   .replace("reaches 85\\%", "reaches 95\\%"))  # fmt: skip
    check(paper, Fake())
    rep = report(paper)
    moved = {p["old_text"][:12]: p for p in rep["reanchor"]}
    carried, changed = moved["Training our"], moved["Our model re"]
    assert carried["status"] == "carried" and changed["status"] == "suggested"
    assert changed["default_action"] == "delete"
    # the carried verdict counts for the claim, the model still checked the new text
    c = claim(rep, "Training our model takes 2.1 hours, compared")
    assert c["effective_verdict"] == "CONTRADICTED" and c["human"]["carried"]
    assert c["own_verdict"] == "SUPPORTED"
    assert service.resolve(paper, carried["target"], "confirm")["new_target"] == c["key"]
    assert service.resolve(paper, changed["target"], "delete")["new_target"] is None
    rep = report(paper)
    assert rep["reanchor"] == [] and claim(rep, "Training our")["human"]["carried"] is None
    assert set(store.load(paper)) == {c["key"]}
    other = claim(rep, "Our model improves accuracy by 12 points, which")
    r = CliRunner().invoke(app, ["reanchor", c["key"], "attach", str(paper), "--to", "L11"])
    assert r.exit_code == 2  # nothing waiting to be placed
    store.apply_change(paper, [("K-gone", _rec("Gone text entirely here now.", "K-gone"))])
    r = CliRunner().invoke(app, ["reanchor", "K-gone", "attach", str(paper), "--to",
                                 other["key"]])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert claim(report(paper), "Our model improves accuracy by 12 points, which")["human"]


# ---- export escaping -----------------------------------------------------------------------------
def test_markdown_escaping():
    bad = "<script>alert(1)</script> [x](javascript:alert(2)) <javascript:x> \\<b> [y]: js:z"
    out = esc(bad)
    import re

    assert not re.search(r"(?<!\\)<[a-z/]", out) and not re.search(r"(?<!\\)\][(:]", out)
    assert "\\\\\\<b>" in out  # a backslash in the text cannot undo the escape
    assert esc("p < 0.05 and a > b") == "p < 0.05 and a > b"


@pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")
def test_html_export_carries_no_script(paper):
    def evil(req):
        o = default_output(req)
        return {**o.model_dump(), "verdict": "CONTRADICTED",
                "what_is_wrong": "<script>alert(1)</script><img src=x onerror=alert(2)>",
                "suggested_fix": "[click](javascript:alert(3))"}  # fmt: skip

    check(paper, Fake(evil))
    CliRunner().invoke(app, ["verdict", "L9", "false", str(paper),
                             "--note", "<svg onload=alert(4)>"])  # fmt: skip
    html = convert_report(paper / "texclaim_report.md", "html").read_text()
    low = html.lower()
    assert "<script>alert" not in low and "<img src=x" not in low and "<svg" not in low
    assert 'href="javascript' not in low
