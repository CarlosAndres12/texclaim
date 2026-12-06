"""Phase 25 end to end: the cascade in reports, context re-checks, free undo, kinds, edited
premises, selective `@self` keys, the CLI and watch mode."""

import json
import sqlite3
import threading

import pytest
from typer.testing import CliRunner

from fixtures.make_pdfs import paper_pdf
from texclaim import watch as w
from texclaim.check import CheckOptions, run_check
from texclaim.cli import app
from texclaim.config import CascadeSettings, Settings
from texclaim.deps import service as ls
from texclaim.deps.explain import explain, preview
from texclaim.reporting.json_report import fail_matches
from texclaim.reporting.write import write_reports
from texclaim.verdicts import service as vs
from texclaim.verifier.fake import FakeVerifier

TEX = r"""\documentclass{article}
\begin{document}
\begin{abstract}
Our model reaches 85\% accuracy on the test set, five points above the baseline.
\end{abstract}
\section{Introduction}
Transformers reach 28.4 BLEU on translation \cite{a}.
\section{Results}
Our model reaches 85\% accuracy on the test set, five points above the baseline.
Training our model takes 2.1 hours compared with 4.0 hours for the baseline model.
Therefore our model is the better choice for practitioners with modest hardware.
\section{Conclusions}
Our model trains faster than the baseline model on this hardware.
\bibliography{refs}
\end{document}
"""
BIB = "@article{a, title={Attention is all you need}, author={Vaswani, Ashish}, year={2017}}\n"
BODY = "This study reports careful measurements of widgets under many conditions. " * 6
L_TRAIN, L_THEREFORE, L_CONC = "L10", "L11", "L13"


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
    return p


def settings(recheck="ask"):
    return Settings(offline=True, model="fake/model", cascade=CascadeSettings(recheck=recheck))


def check(paper, verifier, s=None, **kw):
    s = s or settings()
    out = run_check(paper, s, verifier, CheckOptions(cache_dir=paper.parent / "gc", **kw))
    if not kw.get("dry_run"):
        write_reports(paper, s, out, cache_dir=paper.parent / "gc")
    return out


def report(paper):
    return json.loads((paper / "texclaim_report.json").read_text())


def claim(rep, label):
    line = int(label[1:])
    return next(c for c in rep["claims"] if c["line"] == line)


def stable(rep):
    """The report without what describes the runs (id, times, calls, cost, the comparison with
    the previous run) and without links to local cache files (they depend on the cache folder
    the test passes)."""
    rep = json.loads(json.dumps(rep))
    for k in ("run", "generated_at", "changes"):
        rep.pop(k, None)
    for u in rep.get("units", []):
        u.pop("verified_this_run", None)
        for q in u.get("quotes") or []:
            q.pop("link", None)
    for src in rep.get("sources", []):
        src.pop("link", None)
    return rep


@pytest.fixture
def linked(paper):
    """L13 (conclusions) derives from L10 (results), a link the person added."""
    check(paper, Fake())
    ls.edit(paper, "add", L_CONC, L_TRAIN, kind="derives")
    v = Fake()
    check(paper, v)  # a premise's text is part of the dependent's key: checked once more
    assert v.calls == 1
    return paper


# ---- reports -------------------------------------------------------------------------------------
def test_false_premise_caps_the_dependent_and_writes_a_finding(linked):
    plain = report(linked)
    assert claim(plain, L_CONC)["effective_verdict"] == "SUPPORTED"
    vs.set_verdict(linked, L_TRAIN, "false")
    rep = report(linked)
    c = claim(rep, L_CONC)
    assert c["effective_verdict"] == "NOT_FOUND" and c["verdict_source"] == "cascade"
    assert c["chain_text"] == ["L13 ← L10 (False, set by you)"]
    assert [b["premise"] for b in c["because"]] == [claim(rep, L_TRAIN)["key"]]
    assert c["recheck"] and c["recheck_person"]
    found = [f for f in rep["findings"] if f["kind"] == "cascade"]
    assert [f["code"] for f in found] == ["premise_failed"]
    assert fail_matches(rep, ["cascade"]) and fail_matches(rep, ["premise_failed"])
    assert not fail_matches(rep, ["premise_weak"])
    assert rep["run"]["run_id"] == plain["run"]["run_id"]  # rebuilt without a run
    assert rep["run"]["llm_calls"] == plain["run"]["llm_calls"]
    md = (linked / "texclaim_report.md").read_text()
    assert "L13 ← L10" in md


def test_recheck_with_context_and_free_undo(linked):
    before = stable(report(linked))
    vs.set_verdict(linked, L_TRAIN, "false")
    v = Fake()
    out = check(linked, v)
    assert v.calls == 0  # ask: only offered
    assert any("--recheck cascaded" in n for n in out.notices)
    v = Fake()
    check(linked, v, recheck="cascaded")
    assert v.calls == 1
    req = v.requests[0]
    assert req.unit.bib_key == "@self" and "PREMISE STATUS" in req.messages[-1]["content"]
    c = claim(report(linked), L_CONC)
    assert c["effective_verdict"] == "SUPPORTED" and c["verdict_source"] == "model"
    assert c["context_hash"] and not c["recheck"]
    rows = (
        sqlite3.connect(linked / ".texclaim/state.db")
        .execute("SELECT COUNT(*) FROM verification_results WHERE context_hash != ''")
        .fetchone()
    )
    assert rows[0] == 1
    # free undo: clearing the verdict gives back the plain report, with no model call
    vs.set_verdict(linked, L_TRAIN, "clear")
    assert stable(report(linked)) == before
    v = Fake()
    check(linked, v)
    assert v.calls == 0 and stable(report(linked)) == before
    # setting it again reuses the stored context result: no new offer, no call
    vs.set_verdict(linked, L_TRAIN, "false")
    assert claim(report(linked), L_CONC)["effective_verdict"] == "SUPPORTED"
    v = Fake()
    check(linked, v, recheck="cascaded")
    assert v.calls == 0


def test_dismissing_a_finding_changes_no_cascade(linked):
    """Worked example 9: a dismissal is triage, never an input (R19)."""
    from texclaim.verifier.fake import default_output

    def responder(req):
        out = default_output(req)
        if req.unit.text_norm.startswith("Training our"):
            out = out.model_copy(update={"verdict": "CONTRADICTED", "what_is_wrong": "4.1 h"})
        return out

    check(linked, Fake(responder), force=True)
    rep = report(linked)
    assert claim(rep, L_CONC)["verdict_source"] == "cascade"
    unit = next(f for f in rep["findings"] if f["kind"] == "unit" and f["line"] == 10)
    r = CliRunner().invoke(app, ["review", unit["id"], "dismissed", str(linked), "--note", "known"])
    assert r.exit_code == 0, r.output
    vs.set_verdict(linked, L_CONC, "clear")  # rebuild the report
    after = report(linked)
    assert claim(after, L_CONC)["effective_verdict"] == claim(rep, L_CONC)["effective_verdict"]
    assert claim(after, L_CONC)["verdict_source"] == "cascade"
    assert claim(after, L_CONC)["recheck"]


def test_auto_rechecks_person_caused_offers(linked):
    vs.set_verdict(linked, L_TRAIN, "false")
    v = Fake()
    check(linked, v, s=settings("auto"))
    assert v.calls == 1
    v = Fake()
    check(linked, v, s=settings("never"))
    assert v.calls == 0


def test_explain_and_preview(linked):
    p = preview(linked, L_TRAIN, "false")
    assert p["count"] == 1 and p["affected"][0]["label"] == L_CONC
    assert p["affected"][0]["after"] == "NOT_FOUND"
    assert claim(report(linked), L_CONC)["effective_verdict"] == "SUPPORTED"  # nothing written
    assert not json.loads((linked / ".texclaim/verdicts.json").read_text()).get("verdicts")
    vs.set_verdict(linked, L_TRAIN, "false")
    x = explain(linked, L_CONC)
    assert x["source"] == "cascade" and x["chain_text"] == ["L13 ← L10 (False, set by you)"]
    r = CliRunner().invoke(app, ["cascade", "explain", L_CONC, str(linked)])
    assert r.exit_code == 0 and "L13 ← L10" in r.output
    r = CliRunner().invoke(app, ["cascade", "preview", L_TRAIN, "clear", str(linked)])
    assert r.exit_code == 0 and "will affect 1 claim" in r.output
    r = CliRunner().invoke(app, ["cascade", "preview", L_TRAIN, "maybe", str(linked)])
    assert r.exit_code == 2


def test_kinds(linked):
    vs.set_kind(linked, L_TRAIN, "opinion")
    rep = report(linked)
    c = claim(rep, L_CONC)
    assert c["effective_verdict"] == "SUPPORTED"
    assert "rests_on_opinion" in [n["code"] for n in c["notes"]]
    assert claim(rep, L_TRAIN)["kind"] == "opinion"
    v = Fake()
    check(linked, v)
    assert v.calls == 0  # an opinion is not checked as a fact
    r = CliRunner().invoke(app, ["kind", L_TRAIN, "result", str(linked)])
    assert r.exit_code == 0
    v = Fake()
    check(linked, v)
    assert v.calls == 1 and "result" in v.requests[0].messages[-1]["content"].lower()
    r = CliRunner().invoke(app, ["kind", L_TRAIN, "rumour", str(linked)])
    assert r.exit_code == 2


def test_edited_premise_rechecks_its_dependents(linked):
    (linked / "main.tex").write_text(TEX.replace("2.1 hours", "2.3 hours"))
    v = Fake()
    out = check(linked, v)
    texts = {r.unit.text_norm[:20] for r in v.requests if r.unit.bib_key == "@self"}
    assert any(t.startswith("Our model trains") for t in texts)
    assert any("edited statement" in n for n in out.notices)


def test_introduction_typo_rechecks_only_what_uses_it(paper):
    check(paper, Fake())
    (paper / "main.tex").write_text(TEX.replace("on translation", "on  translation."
                                                .replace(".", "")).replace("Transformers reach",
                                                "Transformer models reach"))  # fmt: skip
    v = Fake()
    check(paper, v)
    checked = {r.unit.text_norm[:20] for r in v.requests}
    assert not any(t.startswith("Training our") for t in checked)


def test_one_time_rekey_then_zero_calls(paper):
    from texclaim.db.state_store import open_db
    from texclaim.planner import load_units

    check(paper, Fake())
    conn = open_db(paper)
    units = [u for u in load_units(conn, settings(), paper=paper) if u.legacy_key]
    assert units
    for u in units:  # results as an earlier texclaim stored them
        conn.execute("UPDATE verification_results SET unit_key=? WHERE unit_key=?",
                     (u.legacy_key, u.unit_key))  # fmt: skip
    conn.commit()
    conn.close()
    dry = check(paper, None, dry_run=True)
    assert any(f"{len(units)} internal check(s) from an earlier texclaim" in n
               for n in dry.notices)  # fmt: skip
    v = Fake()
    check(paper, v)
    assert {r.unit.unit_key for r in v.requests} == {u.unit_key for u in units}
    v = Fake()
    assert check(paper, v).queue == [] and v.calls == 0


# ---- watch ---------------------------------------------------------------------------------------
def test_watch_snapshot_and_debounce(paper):
    snap = w.snapshot(paper)
    assert "main.tex" in snap and "refs.bib" in snap and "papers/a.pdf" in snap
    assert not any(k.startswith(".texclaim") for k in snap)
    t = [0.0]

    def sleep(dt):
        t[0] += dt
        if t[0] == 2.0:
            (paper / "main.tex").write_text(TEX + "%")

    got = w.wait_for_change(paper, snap, debounce=5, poll=1, sleep=sleep, clock=lambda: t[0])
    assert got is not None and got[1] == ["main.tex"] and t[0] >= 7.0
    stop = threading.Event()
    stop.set()
    assert w.wait_for_change(paper, snap, stop=stop, sleep=lambda dt: None) is None
    b = w.Budget(0.01)
    b.add(0.004)
    assert not b.exhausted and b.remaining() == pytest.approx(0.006)
    b.add(0.006)
    assert b.exhausted


def test_check_rejects_watch_with_dry_run(paper):
    r = CliRunner().invoke(app, ["check", str(paper), "--watch", "--dry-run"])
    assert r.exit_code == 2


# ---- API and MCP ---------------------------------------------------------------------------------
def test_api_preview_explain_recheck_kinds_stale_watch(linked, tmp_path):
    import time

    from fastapi.testclient import TestClient

    from texclaim.web.app import create_app
    from texclaim.web.projects import ProjectStore

    with TestClient(create_app(ProjectStore(tmp_path / "data")), base_url="http://127.0.0.1") as c:
        pid = c.post("/api/projects/local", json={"path": str(linked)}).json()["id"]
        base = f"/api/projects/{pid}"
        c.put(f"{base}/settings", json={"model": "demo", "offline": True, "cascade_recheck": "ask"})
        r = c.post(f"{base}/cascade/preview", json={"claim": L_TRAIN, "label": "false"}).json()
        assert r["count"] == 1 and r["affected"][0]["label"] == L_CONC
        r = c.put(f"{base}/verdicts", json={"claim": L_TRAIN, "label": "false"}).json()
        assert r["cascade"]["count"] == 1 and r["cascade"]["person"] == 1 and not r["started"]
        assert r["cascade"]["billing"] == "demo"
        x = c.get(f"{base}/cascade/explain", params={"claim": L_CONC}).json()
        assert x["chain_text"] == ["L13 ← L10 (False, set by you)"]
        assert c.get(f"{base}/cascade/recheck").json()["count"] == 1
        assert c.post(f"{base}/runs", json={"recheck": "everything"}).status_code == 422
        assert c.post(f"{base}/runs", json={"recheck": "cascaded"}).status_code == 200
        end = time.time() + 30
        while c.get(f"{base}/runs/current").json()["state"] == "running":
            assert time.time() < end
            time.sleep(0.1)
        assert c.get(f"{base}/cascade/recheck").json()["count"] == 0
        r = c.put(f"{base}/kinds", json={"claim": L_TRAIN, "kind": "assumption"}).json()
        assert r["record"]["kind"] == "assumption"
        assert c.put(f"{base}/kinds", json={"claim": L_TRAIN, "kind": "rumour"}).status_code == 422
        assert c.get(f"{base}/stale").json()["claims_changed"] == 0
        (linked / "main.tex").write_text(TEX.replace("this hardware", "modest hardware"))
        st = c.get(f"{base}/stale").json()
        assert st["files_changed"] == ["main.tex"] and st["claims_changed"] == 1
        vs.set_verdict(linked, L_TRAIN, "clear")
        assert "1 claims changed" in (linked / "texclaim_report.md").read_text()
        assert c.get(f"{base}/watch").json() == {
            "state": "off", "enabled": False, "available": True
        }  # fmt: skip
        assert c.put(f"{base}/settings", json={"watch": True}).json()["watch"] is True
        assert c.get(f"{base}/watch").json()["state"] == "watching"
        c.put(f"{base}/settings", json={"watch": False})
        assert c.get(f"{base}/watch").json()["state"] == "off"


def test_mcp_claim_status(linked):
    from texclaim.graph.mcp_server import GraphTools

    vs.set_verdict(linked, L_TRAIN, "false")
    out = GraphTools(linked).claim_status(L_CONC)
    assert out["verdict_source"] == "cascade" and out["chain_text"]
    assert out["effective_verdict"] == "NOT_FOUND" and out["recheck"]


def test_recheck_is_automatic_by_default():
    assert Settings().cascade.recheck == "auto"
