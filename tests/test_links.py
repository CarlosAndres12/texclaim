"""Phase 24: dependency links (detection, human edits, re-anchoring, reports, CLI, API, MCP)."""

import json

import pytest
from typer.testing import CliRunner

from fixtures.make_pdfs import paper_pdf
from texclaim.check import CheckOptions, run_check
from texclaim.cli import app
from texclaim.config import DependencySettings, Settings
from texclaim.db.state_store import open_db
from texclaim.deps import detect as dd
from texclaim.deps import llm as dl
from texclaim.deps import service as ls
from texclaim.internal import build_self_doc
from texclaim.models import Quote, VerifierOutput
from texclaim.parser import parse_manuscript
from texclaim.reporting.write import write_reports
from texclaim.sources.global_cache import GlobalCache
from texclaim.verdicts import store
from texclaim.verifier.fake import FakeVerifier, default_output

TEX = r"""\documentclass{article}
\begin{document}
\begin{abstract}
Our model reaches 85\% accuracy on the test set, five points above the baseline.
\end{abstract}
\section{Introduction}
Transformers reach 28.4 BLEU on translation, a better choice for modest hardware \cite{a}.
\section{Results}
Our model reaches 85\% accuracy on the test set, five points above the baseline.
Training our model takes 2.1 hours compared with 4.0 hours for the baseline model.
Therefore our model is the better choice for practitioners with modest hardware.

\begin{table}[h]
\caption{Accuracy and training time of both models.}
\label{tab:r}
\begin{tabular}{lcc}
Ours & 85.0 & 2.1 \\
Baseline & 80.0 & 4.0 \\
\end{tabular}
\end{table}

\section{Conclusions}
As Table~\ref{tab:r} shows, our model trains faster than the baseline model.
Our model always halves the training time on every dataset we tried.
\bibliography{refs}
\end{document}
"""
BIB = "@article{a, title={Attention is all you need}, author={Vaswani, Ashish}, year={2017}}\n"
BODY = "This study reports careful measurements of widgets under many conditions. " * 6
TRAIN = "Training our model takes 2.1 hours compared with 4.0 hours for the baseline model."
BLEU = "Transformers reach 28.4 BLEU on translation, a better choice for modest hardware."

# statement prefix -> (verdict, the sentence the model quotes)
PLAN = {
    "Our model always halves": ("PARTIALLY_SUPPORTED", TRAIN),
    "Therefore our model": ("NOT_FOUND", BLEU),
}


@pytest.fixture(autouse=True)
def _checked_links_cascade(monkeypatch):
    """These tests cover what the checks let cascade (`dependencies.auto_cascade = checked`);
    the default holds every automatic link for a person (test_auto_cascade_default_holds)."""
    from texclaim.deps import service

    real = service.hold_automatic
    monkeypatch.setattr(service, "hold_automatic", lambda links, mode: real(links, "checked"))


def responder(req):
    if req.unit.bib_key != "@self":
        return default_output(req)
    text = req.unit.text_norm
    for prefix, (verdict, quote) in PLAN.items():
        block = next((b for b in req.evidence.blocks if quote[:40] in b.text), None)
        if text.startswith(prefix) and block is not None:
            at = block.text.index(quote[:40])
            return VerifierOutput(
                citation_function="SUPPORTS_CLAIM", claim_scope="the sentence",
                quotes=[Quote(block_id=block.id, text=block.text[at : at + len(quote) - 1])],
                analysis="x", verdict=verdict, reason_code="NONE",
                what_is_wrong="it says more" if verdict != "SUPPORTED" else None,
                what_source_says="other things", suggested_fix=None, confidence="high",
            )  # fmt: skip
    return VerifierOutput(
        citation_function="SUPPORTS_CLAIM", claim_scope="x", quotes=[], analysis="x",
        verdict="UNCHECKABLE", reason_code="OTHER", what_is_wrong=None, what_source_says=None,
        suggested_fix=None, confidence="low",
    )  # fmt: skip


class Fake(FakeVerifier):
    model = "fake/model"

    def __init__(self, links_answer: str | None = None):
        super().__init__(responder)
        self.links_answer = links_answer
        self.asked = 0

    async def ask(self, messages, max_tokens=2000):
        self.asked += 1
        return self.links_answer, 0.0


@pytest.fixture
def paper(tmp_path):
    p = tmp_path / "paper"
    (p / "papers").mkdir(parents=True)
    (p / "main.tex").write_text(TEX)
    (p / "refs.bib").write_text(BIB)
    (p / "papers/a.pdf").write_bytes(paper_pdf("Attention is all you need", "Ashish Vaswani",
                                               [BODY, BODY]))  # fmt: skip
    return p


def settings(**dep):
    return Settings(offline=True, model="fake/model", dependencies=DependencySettings(**dep))


def check(paper, verifier, s=None):
    s = s or settings()
    out = run_check(paper, s, verifier, CheckOptions(cache_dir=paper.parent / "gc"))
    write_reports(paper, s, out, cache_dir=paper.parent / "gc")
    return out


def report(paper):
    return json.loads((paper / "texclaim_report.json").read_text())


def line(rep, key):
    return next(c["line"] for c in rep["claims"] if c["key"] == key)


def pairs(rep, status=None):
    """{(dependent line, premise line): link}"""
    return {
        (line(rep, x["dependent"]), line(rep, x["premise"])): x for x in rep["links"]
        if status is None or x["status"] == status
    }  # fmt: skip


# ---- pure helpers ----------------------------------------------------------------------------
def S(key, text, order, role="", kind="sentence", origin="internal", section="Results"):
    return dd.Sent(key, text, text, "main.tex", order + 1, order, role, kind, origin, section)


def test_numbers_and_table_rows():
    assert dd.numbers("from 11,2 % to 9.8 GB in 3 hours") == {
        ("11.2", "%"), ("9.8", "GB"), ("3", "h")}  # fmt: skip
    a = S("K-a", "The average return is 87 for ReplayMix and 74 for SAC.", 1)
    row = S("K-r", "SAC | 74 | 60 | 61", 2, kind="table_row", origin="uncited")
    other = S("K-o", "PPO | 74 | 10", 3, kind="table_row", origin="uncited")
    assert dd.shared_numbers(a, row) == ["74"]  # the sentence names the row
    assert dd.shared_numbers(a, other) == []  # one bare integer without the row's name
    b = S("K-b", "It takes 2.1 h, and 87 is high.", 4)
    assert dd.shared_numbers(a, b) == [] and dd.shared_numbers(b, S("K-c", "2.1 hours.", 5)) == [
        "2.1h"]  # fmt: skip


def test_direction_rules():
    abstract = S("K-1", "Ours is fast.", 0, role="abstract", section="")
    body = S("K-2", "Ours is fast indeed.", 5)
    concl = S("K-3", "Ours is fast in the end.", 9, role="conclusion", section="Conclusions")
    row = S("K-4", "Ours | 1", 7, kind="table_row", origin="uncited")
    assert dd.orient(body, abstract) == (abstract, body)
    assert dd.orient(body, concl) == (concl, body)
    assert dd.orient(row, body) == (body, row)
    early = S("K-5", "As we show below, ours is fast.", 2)
    late = S("K-6", "Ours runs in 2 s.", 6)
    plain = S("K-7", "Ours runs quickly.", 3)
    assert dd.orient(early, late) == (early, late)  # forward marker
    assert dd.orient(plain, late) == (late, plain)  # later rests on earlier


def test_duplicates_keep_protected_words():
    a = S("K-1", "Our model always halves the training time on every dataset.", 0,
          role="abstract", section="")  # fmt: skip
    b = S("K-2", "Our model always halves the training time on every dataset!", 5)
    c = S("K-3", "Our model usually halves the training time on every dataset.", 9,
          role="conclusion", section="Conclusions")  # fmt: skip
    links = dd.duplicate_links([a, b, c])
    assert [(x.dependent, x.premise, x.kind, x.status) for x in links] == [
        ("K-1", "K-2", "repeats", "active")]  # fmt: skip


def test_self_spans_map_sentences(paper):
    parsed = parse_manuscript(paper, internal=True)
    spans: list = []
    doc = build_self_doc(parsed, spans)
    assert doc.text_sha256 == build_self_doc(parsed).text_sha256  # same text, same unit keys
    full = doc.full_text
    seen = {full[a:b] for c, a, b in spans}
    assert TRAIN in seen and BLEU in seen


def test_trusted_models():
    assert dd.trusted("cli:codex/gpt-6-luna") and not dd.trusted("llamacpp/qwen3.5-2b")
    assert not dd.trusted("someone/new") and dd.trusted("someone/new", extra=["someone/new"])
    assert dd.trusted("demo", "active") and not dd.trusted("cli:claude", "suggested")


# ---- detection in a check ----------------------------------------------------------------------
def test_links_detected_in_a_check(paper):
    """What the detectors find, without the blind checks (`verify = off`, the phase 24 rule)."""
    v = Fake()
    check(paper, v, settings(verify="off"))
    rep = report(paper)
    links = pairs(rep)
    # abstract repeats the Results sentence word for word: active
    assert links[(4, 9)]["kind"] == "repeats" and links[(4, 9)]["status"] == "active"
    # evidence links from an untrusted model are suggested; NOT_FOUND quotes are basis links
    assert links[(24, 10)]["kind"] == "derives" and links[(24, 10)]["method"] == "evidence"
    assert links[(24, 10)]["status"] == "suggested"
    assert links[(11, 7)]["kind"] == "basis"
    # cues: "Therefore" -> the previous sentence; a table reference -> the table
    assert links[(11, 10)]["method"] == "cue" and links[(11, 10)]["status"] == "suggested"
    assert (23, 14) in links  # "As Table 1 shows" -> the caption (no shared number)
    # a sentence naming a table row and sharing a number with it
    assert any(d == 10 and p in (16, 17, 18) for d, p in links)
    assert rep["run"]["counts"]["links"]["active"] >= 1
    c = next(c for c in rep["claims"] if c["line"] == 24)
    assert c["premises"] and not c["dependents"]
    md = (paper / "texclaim_report.md").read_text()
    assert "## Dependencies" in md and "relies on" in md
    # nothing changed: the re-run makes no model call and finds the same links
    v2 = Fake()
    out = check(paper, v2, settings(verify="off"))
    assert v2.calls == 0 and out.queue == []
    assert pairs(report(paper)).keys() == links.keys()


def test_trusted_model_makes_evidence_links_active(paper):
    check(paper, Fake(), settings(trusted_models=["fake/model"], verify="off"))
    assert pairs(report(paper))[(24, 10)]["status"] == "active"
    check(paper, Fake(), settings(evidence_links="suggested", trusted_models=["fake/model"],
                                  verify="off"))  # fmt: skip
    assert pairs(report(paper))[(24, 10)]["status"] == "suggested"


def test_detect_off_keeps_human_links(paper):
    check(paper, Fake())
    rep = report(paper)
    k26 = next(c["key"] for c in rep["claims"] if c["line"] == 24)
    k10 = next(c["key"] for c in rep["claims"] if c["line"] == 10)
    ls.edit(paper, "add", "L24", "L9", kind="derives")
    check(paper, Fake(), settings(detect="off"))
    rep = report(paper)
    assert [(line(rep, x["dependent"]), line(rep, x["premise"])) for x in rep["links"]] == [
        (24, 9)]  # fmt: skip
    assert k26 and k10


# ---- human edits -------------------------------------------------------------------------------
def test_confirm_reject_add_clear_and_rejects_persist(paper):
    check(paper, Fake())
    r = ls.edit(paper, "confirm", "L24", "L10", kind="restates")
    assert r["link"]["status"] == "active" and r["link"]["kind"] == "restates"
    assert r["link"]["origin"] == "human" and r["previous"] is None
    r = ls.edit(paper, "reject", "L11", "L10", note="not what 'therefore' refers to")
    assert r["link"]["status"] == "rejected"
    r = ls.edit(paper, "add", "L23", "L10", kind="derives", group="speed")
    assert r["link"]["group"] == "speed" and r["link"]["method"] == "human"
    saved = json.loads((paper / ".texclaim/verdicts.json").read_text())
    assert len(saved["links"]) == 3 and saved["verdicts"] == {}
    # verdicts and links share the file without clobbering each other
    from texclaim.verdicts import service as vs

    vs.set_verdict(paper, "L10", "false")
    saved = json.loads((paper / ".texclaim/verdicts.json").read_text())
    assert len(saved["links"]) == 3 and len(saved["verdicts"]) == 1
    # a new check (and `links detect`) never brings a rejected pair back
    check(paper, Fake())
    ls.detect(paper, settings())
    got = pairs(report(paper))
    assert got[(11, 10)]["status"] == "rejected" and got[(24, 10)]["kind"] == "restates"
    assert got[(23, 10)]["status"] == "active"
    # clear forgets the edit: back to the detected suggestion
    ls.edit(paper, "clear", "L11", "L10")
    assert pairs(report(paper))[(11, 10)]["status"] == "suggested"
    log = (paper / ".texclaim/verdicts.log.jsonl").read_text()
    assert "link-reject" in log and "link-clear" in log


def test_edit_validation_and_cycles(paper):
    check(paper, Fake())
    with pytest.raises(ls.LinkError):
        ls.edit(paper, "add", "L24", "L24")
    with pytest.raises(ls.LinkError):
        ls.edit(paper, "add", "L24", "L10", kind="implies")
    with pytest.raises(ls.LinkError):
        ls.edit(paper, "add", "L24", "L10", kind="restates", group="g")
    with pytest.raises(ls.LinkError):
        ls.edit(paper, "confirm", "L24", "L4")  # nothing to confirm without a kind
    ls.edit(paper, "add", "L10", "L24", kind="derives")
    r = ls.edit(paper, "confirm", "L24", "L10")
    assert r["warning"] and "cycle" in r["warning"]


def test_link_endpoints_reanchor(paper):
    check(paper, Fake())
    ls.edit(paper, "add", "L24", "L10", kind="derives")
    ls.edit(paper, "reject", "L11", "L10")
    # a cosmetic edit of the premise: both records follow it
    tex = (paper / "main.tex").read_text()
    (paper / "main.tex").write_text(tex.replace("for the baseline model.", "for a baseline model."))
    check(paper, Fake())
    rep = report(paper)
    got = pairs(rep)
    assert got[(24, 10)]["origin"] == "human" and got[(24, 10)]["carried"]
    assert got[(11, 10)]["status"] == "rejected"
    # confirming writes it under the new keys
    ls.edit(paper, "confirm", "L24", "L10")
    saved = json.loads((paper / ".texclaim/verdicts.json").read_text())["links"]
    new10 = next(c["key"] for c in report(paper)["claims"] if c["line"] == 10)
    assert any(r["premise"] == new10 and r["status"] == "active" for r in saved.values())
    # a real change (a number): the premise is gone, the dependent gets premise_removed
    tex = (paper / "main.tex").read_text()
    (paper / "main.tex").write_text(tex.replace("takes 2.1 hours", "takes 3.5 hours"))
    check(paper, Fake())
    rep = report(paper)
    c26 = next(c for c in rep["claims"] if c["line"] == 24)
    assert "premise_removed" in c26["link_notes"]
    assert any(o["status"] == "active" and o["premise_placed"] is None for o in rep["link_orphans"])
    assert "premise you linked was removed" in (paper / "texclaim_report.md").read_text()


# ---- model links -------------------------------------------------------------------------------
def test_model_links_are_cached_and_suggested(paper):
    check(paper, Fake())
    conn = open_db(paper)
    sents = dd.sentences(conn)
    conn.close()
    deps = dl.dependents(sents)
    first = deps[0]
    answer = json.dumps({"links": [{"s": 1, "c": 1, "kind": "repeats", "group": None},
                                   {"s": 1, "c": 99, "kind": "derives"},
                                   {"s": 1, "c": 2, "kind": "nonsense"}]})  # fmt: skip
    v = Fake(answer)
    cache = GlobalCache(paper.parent / "gc")
    try:
        links, calls, _ = dl.model_links(sents, [], v, cache, model="fake/model")
        assert calls == v.asked > 0 and links
        assert all(x.status == "suggested" and x.method == "model" for x in links)
        assert any(x.dependent == first.key for x in links)
        assert all(x.dependent != x.premise for x in links)
        # a repeat whose numbers differ is downgraded to a restatement
        for x in links:
            d = next(s for s in sents if s.key == x.dependent)
            p = next(s for s in sents if s.key == x.premise)
            if x.kind == "repeats":
                assert dd.protected(dd.tokens(d.text)) == dd.protected(dd.tokens(p.text))
        v2 = Fake(answer)
        again, calls2, _ = dl.model_links(sents, [], v2, cache, model="fake/model")
        assert calls2 == 0 and v2.asked == 0 and [x.pair for x in again] == [x.pair for x in links]
    finally:
        cache.close()


def test_model_links_in_a_check(paper):
    v = Fake(json.dumps({"links": [{"s": 1, "c": 1, "kind": "derives", "group": "A"}]}))
    out = check(paper, v, settings(detect="llm", verify="off"))
    assert v.asked >= 1 and any("dependency links" in n for n in out.notices)
    assert any(x["method"] == "model" or "model" in x["detail"].get("methods", [])
               for x in report(paper)["links"])  # fmt: skip
    v2 = Fake("{}")
    check(paper, v2, settings(detect="llm", verify="off"))
    assert v2.asked == 0 and v2.calls == 0


def test_parse_rejects_foreign_candidates():
    a = S("K-1", "A is fast.", 0)
    b = S("K-2", "B is slow.", 1)
    c = S("K-3", "C is big.", 2)
    batch = [(a, [b]), (c, [b])]
    raw = '{"links": [{"s": 1, "c": 2, "kind": "derives"}, {"s": 2, "c": 2, "kind": "derives"}]}'
    got = dl.parse(raw, batch)
    assert got == [{"dependent": "C is big.", "premise": "B is slow.", "kind": "derives",
                    "group": None}]  # fmt: skip
    assert dl.parse("no json", batch) is None


# ---- interfaces --------------------------------------------------------------------------------
def test_cli_links(paper):
    check(paper, Fake())
    run = CliRunner()
    r = run.invoke(app, ["links", "list", str(paper)])
    assert r.exit_code == 0 and "suggested" in r.output and "<-" in r.output
    r = run.invoke(app, ["links", "confirm", "L24", "L10", str(paper), "--kind", "restates"])
    assert r.exit_code == 0, r.output
    r = run.invoke(app, ["links", "reject", "L11", "L10", str(paper)])
    assert r.exit_code == 0 and "reject" in r.output
    r = run.invoke(app, ["links", "add", "L23", "L9", str(paper), "--kind", "derives"])
    assert r.exit_code == 0, r.output
    r = run.invoke(app, ["links", "list", str(paper), "--status", "rejected", "--json"])
    items = json.loads(r.output)
    assert len(items) == 1 and items[0]["status"] == "rejected"
    r = run.invoke(app, ["links", "list", str(paper), "--claim", "L24", "--json"])
    assert all("K-" in x["dependent"] for x in json.loads(r.output))
    r = run.invoke(app, ["links", "add", "L4", "L999", str(paper)])
    assert r.exit_code == 2 and "no claim" in r.output
    r = run.invoke(app, ["links", "add", "L24", "L10", str(paper), "--kind", "bogus"])
    assert r.exit_code == 2
    r = run.invoke(app, ["links", "detect", str(paper)])
    assert r.exit_code == 0 and "active" in r.output
    assert store.load_links(paper)  # kept by detect
    r = run.invoke(app, ["clean", str(paper)])
    assert (paper / ".texclaim/verdicts.json").exists()


def test_mcp_claim_dependencies(paper):
    from texclaim.graph.mcp_server import GraphTools

    check(paper, Fake())
    out = GraphTools(paper).claim_dependencies("L24")
    assert out["relies_on"] and out["relies_on"][0]["line"] == 10
    back = GraphTools(paper).claim_dependencies("main.tex:10")
    assert any(x["line"] == 24 for x in back["used_by"])
    with pytest.raises(ValueError):
        GraphTools(paper).claim_dependencies("nonsense")


def test_graph_keeps_linked_claims(paper):
    from texclaim.graph.build import GRAPH_VERSION, build_graph_for, load_graph

    check(paper, Fake())
    g = build_graph_for(paper)
    keys = {n.get("key") for n in g["nodes"] if n["kind"] == "claim"}
    rep = report(paper)
    for x in rep["links"]:
        assert x["dependent"] in keys and x["premise"] in keys
    assert load_graph(paper)["version"] == GRAPH_VERSION


def test_auto_cascade_default_holds(monkeypatch):
    """By default (auto_cascade = confirmed) no automatic link cascades: an active one stays
    suggested and is marked held; `checked` keeps it active."""
    monkeypatch.undo()  # the real hold, not this module's checked-mode stand-in
    from texclaim.config import DependencySettings
    from texclaim.deps import detect as dd
    from texclaim.deps import service

    assert DependencySettings().auto_cascade == "confirmed"
    links = [dd.Link("A", "B", "derives", "evidence", "active")]
    assert service.hold_automatic(links, "confirmed") == 1
    assert links[0].status == "suggested" and links[0].detail["held"] is True
    links = [dd.Link("A", "B", "derives", "evidence", "active")]
    assert service.hold_automatic(links, "checked") == 0 and links[0].status == "active"
