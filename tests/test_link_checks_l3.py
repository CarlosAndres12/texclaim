"""PLAN_LINKS L3: the tie-break check, the "claims more than its premise" answer (a note only),
one model per check, model links by default (`detect = auto`) cached per statement and within the
budget, and the announcements in `--dry-run`. The models are fakes."""

import json

import pytest
from typer.testing import CliRunner

from test_link_checks import (
    HALVES,
    REPEAT,
    THEREFORE,
    Checker,
    at,
    framing_of,
    items_of,
    paper,  # noqa: F401 - fixture
)
from test_link_checks import check as _check
from test_link_checks import settings as _settings
from test_links import Fake, report
from texclaim.check import CheckOptions, run_check
from texclaim.cli import app
from texclaim.config import DependencySettings, Settings
from texclaim.db.state_store import open_db
from texclaim.deps import detect as dd
from texclaim.deps import llm as dl
from texclaim.deps import service as ls
from texclaim.deps import verify as dv
from texclaim.sources.global_cache import GlobalCache
from texclaim.verdicts import service as vs


@pytest.fixture(autouse=True)
def _checked_links_cascade(monkeypatch):
    """These tests cover what the checks let cascade (`dependencies.auto_cascade = checked`);
    the default holds every automatic link for a person (test_auto_cascade_default_holds)."""
    from texclaim.deps import service

    real = service.hold_automatic
    monkeypatch.setattr(service, "hold_automatic", lambda links, mode: real(links, "checked"))


def C(direction, kind=None):
    return {"direction": direction, "kind": kind, "reason": "", "confidence": "high"}


def settings(**dep):
    return _settings(**dep)


def check(paper, verifier, s=None):  # noqa: F811
    return _check(paper, verifier, s or settings())


class More(Checker):
    """A Checker whose rule kind "more" answers "A rests on B but claims more than B says"."""

    async def ask(self, messages, max_tokens=2000):
        framing = framing_of(messages[0]["content"])
        if framing is None:
            return await super().ask(messages, max_tokens)
        self.asked += 1
        user = messages[1]["content"]
        self.prompts.append((framing, user))
        out = []
        for n, a, b in items_of(user):
            rel, kind = "none", None
            for (dp, pp), k in self.rules.items():
                k = k(framing) if callable(k) else k
                if not k:
                    continue
                if a.startswith(dp) and b.startswith(pp):
                    rel, kind = ("A_claims_more_than_B", None) if k == "more" else (
                        "A_rests_on_B", k)  # fmt: skip
                elif b.startswith(dp) and a.startswith(pp):
                    rel, kind = ("B_claims_more_than_A", None) if k == "more" else (
                        "B_rests_on_A", k)  # fmt: skip
            out.append({"item": n, "relation": rel, "kind": kind, "reason": f"{framing}: {rel}",
                        "confidence": "high"})  # fmt: skip
        return json.dumps({"items": out}), self.cost


# ---- pure rules ----
def test_tiebreak_rule():
    f, r, n = "forward", "reverse", "none"
    assert dv.needs_tiebreak([C(f, "derives"), C(n)]) and dv.needs_tiebreak([C(n), C(f, "derives")])
    assert not dv.needs_tiebreak([C(f, "derives"), C(r, "derives")])
    assert not dv.needs_tiebreak([C(f, "derives"), C(n), C(n)])  # three checks: no tie-break
    assert not dv.needs_tiebreak([C(f, "derives"), None])
    # 2 of 3 forward, none reverse: verified with the weakest forward kind
    got = dv.consensus([C(f, "restates"), C(n)], tiebreak=C(f, "derives"))
    assert got == ("verified", "derives")
    assert dv.consensus([C(f, "repeats"), C(n)], tiebreak=C(f, "repeats")) == (
        "verified",
        "repeats",
    )
    assert dv.consensus([C(f, "derives"), C(n)], tiebreak=C(n)) == ("split", None)
    assert dv.consensus([C(f, "derives"), C(n)], tiebreak=C(r, "derives")) == ("split", None)
    assert dv.consensus([C(f, "derives"), C(n)], tiebreak=None) == ("split", None)
    # the tie-break never overrides a reverse answer or a full agreement
    assert dv.consensus([C(f, "derives"), C(r, "derives")], tiebreak=C(f, "derives"))[0] == "split"
    assert dv.consensus([C(n), C(n)], tiebreak=C(f, "derives")) == ("rejected", None)
    # plans: the tie-break needs two checks; its model is verify_models[2]
    assert dv.tiebreak_check(2, "m", []) == ("reviewer", "m")
    assert dv.tiebreak_check(2, "m", ["a", "b", "c"]) == ("reviewer", "c")
    assert dv.tiebreak_check(2, "m", ["a", "b", ""]) == ("reviewer", "m")
    assert dv.tiebreak_check(3, "m", []) is None and dv.tiebreak_check(1, "m", []) is None
    assert dv.tiebreak_check(2, "m", [], on=False) is None


def test_claims_more_answer_is_a_derives_note():
    raw = json.dumps({"items": [
        {"item": 1, "relation": "A_claims_more_than_B", "kind": "restates", "reason": "r"},
        {"item": 2, "relation": "B_claims_more_than_A", "kind": None},
    ]})  # fmt: skip
    got = dv.parse(raw, 2)
    assert got[1]["kind"] == "derives" and got[2]["kind"] == "derives"
    a = dv.relative(got[1], dep_first=True)
    assert a["direction"] == "forward" and a["overstates"] is True
    b = dv.relative(got[2], dep_first=True)
    assert b["direction"] == "reverse" and b["overstates"] is True
    assert "overstates" not in dv.relative({**got[1], "relation": "A_rests_on_B"}, True)
    # version 3 asks for it, and for the source of one of several values
    assert dv.VERIFY_PROMPT_VERSION == 3
    for text in dv.FRAMINGS.values():
        assert "A_claims_more_than_B" in text and "reports several values" in text


# ---- in a check ----
def test_tiebreak_in_a_check_verifies_two_of_three(paper):  # noqa: F811
    rules = {REPEAT: "repeats", HALVES: "derives",
             THEREFORE: lambda f: "derives" if f in ("rests", "reviewer") else None}  # fmt: skip
    v = Checker(rules)
    check(paper, v)
    th = at(report(paper), 11, 10)
    assert th["status"] == "active" and th["checks"]["outcome"] == "verified"
    assert th["checks"]["tiebreak"] is True and th["kind"] == "derives"
    items = th["checks"]["items"]
    assert len(items) == 3 and items[2]["tiebreak"] and items[2]["framing"] == "reviewer"
    # only the split link got a third check
    tb = [u for f, u in v.prompts if f == "reviewer"]
    asked = [(a[:16], b[:16]) for u in tb for _n, a, b in items_of(u)]
    assert len(asked) == 1
    md = (paper / "texclaim_report.md").read_text()
    assert "2 of 3 independent checks agree" in md
    r = CliRunner().invoke(app, ["links", "list", str(paper), "--claim", "L11"])
    assert "2 of 3 model checks agree" in r.output and "tie-break" in r.output
    # a re-run makes no call: the tie-break answer is cached too
    v2 = Checker(rules)
    out = check(paper, v2)
    assert v2.asked == 0 and out.queue_result.llm_calls == 0
    # the tie-break off: the same link stays a split suggestion, with no new call
    v3 = Checker(rules)
    check(paper, v3, settings(verify_tiebreak=False))
    assert v3.asked == 0 and at(report(paper), 11, 10)["status"] == "suggested"


def test_tiebreak_model_is_gated_and_chosen_per_check(paper):  # noqa: F811
    rules = {REPEAT: "repeats", HALVES: "derives",
             THEREFORE: lambda f: "derives" if f in ("rests", "reviewer") else None}  # fmt: skip
    made: dict[str, Checker] = {}

    def make(s, api_key=None):
        made[s.model] = Checker(rules)
        made[s.model].model = s.model
        return made[s.model]

    import texclaim.check

    orig = texclaim.check.make_verifier
    texclaim.check.make_verifier = make
    try:
        # the tie-break on another model that is not measured: the link it decides waits
        s = settings(verify_models=["", "", "fake/strong"])
        check(paper, Checker(rules), s)
        assert "fake/strong" in made and made["fake/strong"].asked >= 1
        th = at(report(paper), 11, 10)
        assert th["checks"]["outcome"] == "verified" and th["status"] == "suggested"
        assert th["checks"]["unmeasured"] is True
        assert th["checks"]["items"][2]["model"] == "fake/strong"
        assert not ls.measured(s)
        assert ls.measured(settings(verify_models=["", "", "fake/strong"],
                                    trusted_models=["fake/model", "fake/strong"]))  # fmt: skip
        assert ls.measured(settings(verify_models=["", "", "fake/strong"],
                                    verify_tiebreak=False))  # fmt: skip
    finally:
        texclaim.check.make_verifier = orig


def test_overstated_premise_is_a_note_only(paper):  # noqa: F811
    rules = {REPEAT: "repeats", HALVES: "more", THEREFORE: lambda f: None}
    check(paper, More(rules))
    rep = report(paper)
    h = at(rep, 24, 10)
    assert h["status"] == "active" and h["kind"] == "derives"
    assert h["checks"]["overstates_premise"] is True
    assert all(c["overstates"] for c in h["checks"]["items"])
    c24 = next(c for c in rep["claims"] if c["line"] == 24)
    assert "overstates_premise" in c24["link_notes"]
    assert c24["overstates_premises"] == [h["premise"]]
    units = [u for u in rep["units"] if u.get("claim_key") == c24["key"]]
    assert units and all(u["link_notes"][0]["code"] == "overstates_premise" for u in units)
    # no finding, no cap and no claim note come from it
    assert not any(f.get("claim_key") == c24["key"] and f["kind"] == "cascade"
                   for f in rep["findings"])  # fmt: skip
    assert c24["verdict_source"] != "cascade"
    assert not any(n["code"] == "overstates_premise" for n in c24.get("notes") or [])
    assert "claims more than this statement shows" in (paper / "texclaim_report.md").read_text()
    # it is not part of the unit keys: a re-run with other answers asks nothing new
    v2 = More({REPEAT: "repeats", HALVES: "derives", THEREFORE: lambda f: None})
    out = check(paper, v2)
    assert out.queue == [] and v2.asked == 0


# ---- one model per check: API, CLI ----
def test_check_models_from_api_and_cli(paper, monkeypatch, tmp_path):  # noqa: F811
    from fastapi.testclient import TestClient

    from texclaim.web.app import create_app
    from texclaim.web.projects import ProjectStore, WebSettings

    check(paper, Checker(), settings(verify="off"))
    seen: list[str] = []

    def make(s, api_key=None):
        seen.append(s.model)
        v = Checker()
        v.model = s.model
        return v

    monkeypatch.setattr("texclaim.check.make_verifier", make)
    ws = WebSettings(links_verify_models=["cli:codex/gpt-6-luna", None, "cli:claude"],
                     links_verify_tiebreak=False)  # fmt: skip
    o = ws.overrides()
    assert o["dependencies.verify_models"] == ["cli:codex/gpt-6-luna", "", "cli:claude"]
    assert o["dependencies.verify_tiebreak"] is False
    assert "dependencies.verify_models" not in WebSettings(links_verify_models=[None]).overrides()
    with TestClient(create_app(ProjectStore(tmp_path / "data")), base_url="http://127.0.0.1") as c:
        pid = c.post("/api/projects/local", json={"path": str(paper)}).json()["id"]
        r = c.put(f"/api/projects/{pid}/settings",
                  json={"model": "fake/model", "links_verify_models": [" fake/a ", "", "fake/c"],
                        "links_verify_tiebreak": True})  # fmt: skip
        assert r.status_code == 200, r.text
        assert r.json()["links_verify_models"] == ["fake/a", None, "fake/c"]
        r = c.put(f"/api/projects/{pid}/settings", json={"links_verify_models": ["a"] * 4})
        assert r.status_code == 400
        assert c.get("/api/config").json()["defaults"]["links_verify_tiebreak"] is True
        est = c.get(f"/api/projects/{pid}/links/estimate").json()
        assert est["models"] == ["fake/a", "fake/c", "fake/model"] and est["tiebreak"] is True
        r = c.post(f"/api/projects/{pid}/links/verify",
                   json={"models": ["fake/x", "fake/y"], "tiebreak": False})  # fmt: skip
        assert r.status_code == 200, r.text
        assert r.json()["verify"]["models"] == ["fake/x", "fake/y"]
        assert r.json()["verify"]["tiebreak"] is False
        assert c.post(f"/api/projects/{pid}/links/verify",
                      json={"models": "fake/x"}).status_code == 422  # fmt: skip
    assert "fake/x" in seen and "fake/y" in seen
    r = CliRunner().invoke(app, ["links", "verify", str(paper), "--model", "fake/model",
                                 "--models", "fake/p,,fake/q", "--tiebreak"])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "2 per link + tie-break" in r.output and "fake/p" in r.output
    r = CliRunner().invoke(app, ["links", "verify", str(paper), "--model", "fake/model",
                                 "--models", "a,b,c,d"])  # fmt: skip
    assert r.exit_code == 2


# ---- model links by default (detect = auto) ----
def test_detect_auto_runs_model_links_only_for_measured_remote_models():
    def s(model, **dep):
        return Settings(model=model, dependencies=DependencySettings(**dep))

    assert Settings().dependencies.detect == "auto"
    assert dl.wanted(s("cli:codex/gpt-6-luna"), "cli:codex/gpt-6-luna")
    assert dl.wanted(s("cli:claude"), "cli:claude")
    assert not dl.wanted(s("fake/unmeasured"), "fake/unmeasured")
    assert not dl.wanted(s("demo"), "demo")
    assert not dl.wanted(s("llamacpp/qwen"), "llamacpp/qwen")
    assert not dl.wanted(s("ollama/x", trusted_models=["ollama/x"]), "ollama/x")
    assert dl.wanted(s("fake/t", trusted_models=["fake/t"]), "fake/t")
    assert not dl.wanted(s("cli:claude", verify="off"), "cli:claude")
    assert not dl.wanted(s("cli:claude", detect="free"), "cli:claude")
    assert dl.wanted(s("fake/unmeasured", detect="llm"), "fake/unmeasured")
    assert not dl.wanted(s(None), None)


def test_model_links_cached_per_statement_and_within_budget(paper):  # noqa: F811
    check(paper, Fake(), settings(verify="off"))
    conn = open_db(paper)
    sents = dd.sentences(conn)
    conn.close()
    deps = dl.dependents(sents)
    assert len(deps) >= 2
    cache = GlobalCache(paper.parent / "gc-ml")
    try:
        v = Fake(json.dumps({"links": []}))
        _l, calls, _c = dl.model_links(sents, [], v, cache, model="fake/model")
        assert calls == 1
        est = dl.estimate(sents, [], cache, "fake/model")
        assert est["cached"] == est["dependents"] and est["calls"] == 0
        # one statement edited: only it is asked again
        first = deps[0]
        edited = [dd.Sent(**{**s.__dict__, "text": s.text + " Indeed."}) if s.key == first.key
                  else s for s in sents]  # fmt: skip
        est = dl.estimate(edited, [], cache, "fake/model")
        assert est["dependents"] - est["cached"] == 1 and est["calls"] == 1
        v2 = Fake(json.dumps({"links": []}))
        _l, calls, _c = dl.model_links(edited, [], v2, cache, model="fake/model")
        assert calls == 1 and v2.asked == 1
        # the budget: no request starts once the next one could pass max_usd
        st: dict = {}
        v3 = Fake(json.dumps({"links": []}))
        _l, calls, _c = dl.model_links(sents, [], v3, cache, model="fake/other", max_usd=0.01,
                                       estimate_usd=0.05, stats=st)  # fmt: skip
        assert calls == 0 and v3.asked == 0 and st["budget_exhausted"]
    finally:
        cache.close()


def test_dry_run_announces_model_links_and_a_prompt_change(paper):  # noqa: F811
    check(paper, Checker())
    # links checked with an older prompt version are announced as checked again
    conn = open_db(paper)
    links = dd.load(conn)
    for ln in links:
        if ln.detail.get("checks"):
            ln.detail["checks"]["prompt_version"] = 2
    dd.store(conn, links)
    conn.close()
    s = settings(detect="auto")
    out = run_check(paper, s, None, CheckOptions(cache_dir=paper.parent / "gc", dry_run=True))
    notes = "\n".join(out.notices)
    assert "the check prompt changed (version 3)" in notes and "checked again" in notes
    assert "model links:" in notes and "request(s)" in notes
    # detect = free: no model links announced
    out = run_check(paper, settings(detect="free"), None,
                    CheckOptions(cache_dir=paper.parent / "gc", dry_run=True))  # fmt: skip
    assert not any(n.startswith("model links:") for n in out.notices)


def test_verdicts_cascade_unchanged_by_tiebreak_off(paper):  # noqa: F811
    """With the tie-break off the old two-check rule holds exactly (the phase-25 behaviour)."""
    check(paper, Checker(), settings(verify_tiebreak=False))
    vs.set_verdict(paper, "L10", "false")
    rep = report(paper)
    c11 = next(c for c in rep["claims"] if c["line"] == 11)
    assert c11["verdict_source"] != "cascade"
