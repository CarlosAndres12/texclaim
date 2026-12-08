"""Blind link checks (texclaim.deps.verify): automatic links cascade only when independent
checks agree. The model is always a fake that answers from the two sentences it is shown."""

import json

import pytest
from typer.testing import CliRunner

from fixtures.make_pdfs import paper_pdf
from test_links import BIB, BODY, TEX, Fake, pairs, report
from test_links import check as _check
from texclaim.check import CheckOptions, run_check
from texclaim.cli import app
from texclaim.config import DependencySettings, Settings
from texclaim.db.state_store import open_db
from texclaim.deps import detect as dd
from texclaim.deps import service as ls
from texclaim.deps import verify as dv
from texclaim.sources.global_cache import GlobalCache
from texclaim.verdicts import service as vs

REPEAT = ("Our model reaches 85", "Our model reaches 85")
HALVES = ("Our model always halves", "Training our model takes")
THEREFORE = ("Therefore our model", "Training our model takes")


@pytest.fixture(autouse=True)
def _checked_links_cascade(monkeypatch):
    """These tests cover what the checks let cascade (`dependencies.auto_cascade = checked`);
    the default holds every automatic link for a person (test_auto_cascade_default_holds)."""
    from texclaim.deps import service

    real = service.hold_automatic
    monkeypatch.setattr(service, "hold_automatic", lambda links, mode: real(links, "checked"))


def items_of(user: str) -> list[tuple[int, str, str]]:
    """(item number, statement A, statement B) as a check sees them."""
    out, n, a = [], 0, ""
    lines = user.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("ITEM "):
            n = int(ln[5:])
        elif ln.startswith("Statement A "):
            a = lines[i + 1].strip()
        elif ln.startswith("Statement B "):
            out.append((n, a, lines[i + 1].strip()))
    return out


def framing_of(system: str) -> str | None:
    return next((f for f, text in dv.FRAMINGS.items() if text == system), None)


class Checker(Fake):
    """Answers link checks: `rules` maps (dependent prefix, premise prefix) to a kind, or to a
    function of the framing giving a kind or None. Anything else is `none`."""

    def __init__(self, rules=None, cost=0.0, links_answer=None):
        super().__init__(links_answer)
        self.rules = rules if rules is not None else {REPEAT: "repeats", HALVES: "derives",
                                                      THEREFORE: lambda f: "derives" if f ==
                                                      "rests" else None}  # fmt: skip
        self.cost = cost
        self.prompts: list[tuple[str, str]] = []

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
                    rel, kind = "A_rests_on_B", k
                elif b.startswith(dp) and a.startswith(pp):
                    rel, kind = "B_rests_on_A", k
            out.append({"item": n, "relation": rel, "kind": kind,
                        "reason": f"{framing}: {rel}", "confidence": "high"})  # fmt: skip
        return json.dumps({"items": out}), self.cost


def settings(**dep):
    """The fake check model counts as measured here (`trusted_models`), so the links its checks
    verify pass verdicts on; test_unmeasured_model_leaves_verified_links_suggested drops it."""
    dep.setdefault("trusted_models", ["fake/model"])
    # a trusted model would turn model links on (detect = auto); these tests are about the
    # checks, so they use the free detectors unless a test says otherwise
    dep.setdefault("detect", "free")
    return Settings(offline=True, model="fake/model", dependencies=DependencySettings(**dep))


def check(paper, verifier, s=None):
    return _check(paper, verifier, s or settings())


@pytest.fixture
def paper(tmp_path):
    p = tmp_path / "paper"
    (p / "papers").mkdir(parents=True)
    (p / "main.tex").write_text(TEX)
    (p / "refs.bib").write_text(BIB)
    (p / "papers/a.pdf").write_bytes(paper_pdf("Attention is all you need", "Ashish Vaswani",
                                               [BODY, BODY]))  # fmt: skip
    return p


def at(rep, d, p):
    return pairs(rep)[(d, p)]


# ---- consensus (pure) ---------------------------------------------------------------------------
def C(direction, kind=None, conf="high"):
    return {"direction": direction, "kind": kind, "reason": "", "confidence": conf}


def test_consensus_rules():
    f, r, n = "forward", "reverse", "none"
    assert dv.consensus([C(f, "derives"), C(f, "derives")]) == ("verified", "derives")
    # the weaker kind: two checks must both say repeats before a copy passes on a False
    assert dv.consensus([C(f, "repeats"), C(f, "derives")]) == ("verified", "derives")
    assert dv.consensus([C(f, "repeats"), C(f, "restates")]) == ("verified", "restates")
    assert dv.consensus([C(f, "repeats"), C(f, "repeats")]) == ("verified", "repeats")
    # two copies: the direction is the reading convention, not something the checks can see
    assert dv.consensus([C(f, "repeats"), C(r, "repeats")]) == ("verified", "repeats")
    assert dv.consensus([C(f, "derives"), C(r, "derives")]) == ("split", None)
    assert dv.consensus([C(n), C(n)]) == ("rejected", None)
    assert dv.consensus([C(r, "derives"), C(r, "derives")]) == ("reversed", None)
    assert dv.consensus([C(f, "derives"), C(n)]) == ("split", None)
    assert dv.consensus([C(f, "derives"), None]) == ("incomplete", None)
    assert dv.consensus([]) == ("incomplete", None)
    assert dv.consensus([C(f, "derives")]) == ("verified", "derives")
    # "repeats" between sentences whose numbers differ is a restatement
    got = dv.consensus([C(f, "repeats"), C(f, "repeats")], "It takes 2.1 h.", "It takes 3 h.")
    assert got == ("verified", "restates")


def test_parse_answers():
    raw = json.dumps({"items": [
        {"item": 1, "relation": "A_rests_on_B", "kind": "weird", "reason": "x" * 400},
        {"item": 2, "relation": "none", "kind": "derives", "confidence": "HIGH"},
        {"item": 3, "relation": "maybe"}, {"item": 9, "relation": "none"}, "junk",
    ]})  # fmt: skip
    got = dv.parse("text before " + raw, 3)
    assert got[1]["kind"] == "derives" and len(got[1]["reason"]) == 300
    assert got[1]["confidence"] == "medium"
    assert got[2] == {"relation": "none", "kind": None, "reason": "", "confidence": "high"}
    assert set(got) == {1, 2}
    assert dv.parse("no json", 2) == {}
    assert dv.check_plan(5, "m", ["a"]) == [("if_false", "a"), ("rests", "m"), ("reviewer", "m")]
    assert dv.check_plan(0, "m", []) == [("if_false", "m")]


# ---- in a check ---------------------------------------------------------------------------------
def test_blind_checks_in_a_check(paper):
    v = Checker()
    out = check(paper, v)
    rep = report(paper)
    # a word-for-word copy, checked: active, kind from the checks
    rp = at(rep, 4, 9)
    assert rp["status"] == "active" and rp["kind"] == "repeats"
    assert rp["checks"]["outcome"] == "verified" and len(rp["checks"]["items"]) == 2
    assert {c["framing"] for c in rp["checks"]["items"]} == {"rests", "if_false"}
    assert all(c["reason"] and c["model"] == "fake/model" for c in rp["checks"]["items"])
    # an evidence link from an untrusted model: verified by the checks, so it cascades
    assert at(rep, 24, 10)["status"] == "active" and at(rep, 24, 10)["kind"] == "derives"
    # the checks disagree: suggested
    th = at(rep, 11, 10)
    assert th["status"] == "suggested" and th["checks"]["outcome"] == "split"
    # every check says no link: rejected by the checks, not by a person
    tb = at(rep, 23, 14)
    assert tb["status"] == "rejected" and tb["origin"] == "auto"
    assert tb["checks"]["outcome"] == "rejected"
    # basis links are not checked (they never cap)
    assert at(rep, 11, 7)["kind"] == "basis" and at(rep, 11, 7)["checks"] is None
    assert any(n.startswith("link checks:") for n in out.notices)
    assert rep["run"]["counts"]["links"]["rejected"] >= 1
    assert v.asked >= 2 and rep["run"]["llm_calls"] >= v.asked
    md = (paper / "texclaim_report.md").read_text()
    assert "checked by 2 independent checks" in md
    # only verified links cascade: L10 false caps L24 (derives) but not L11 (only suggested)
    vs.set_verdict(paper, "L10", "false")
    rep = report(paper)
    c24 = next(c for c in rep["claims"] if c["line"] == 24)
    assert c24["verdict_source"] == "cascade" and c24["effective_verdict"] == "NOT_FOUND"
    c11 = next(c for c in rep["claims"] if c["line"] == 11)
    assert c11["verdict_source"] != "cascade"
    vs.set_verdict(paper, "L10", "clear")
    # nothing changed: the re-run makes no model call at all and keeps every status
    v2 = Checker()
    out2 = check(paper, v2)
    assert v2.asked == 0 and v2.calls == 0 and out2.queue == []
    assert out2.queue_result.llm_calls == 0
    rep2 = report(paper)
    assert {k: x["status"] for k, x in pairs(rep2).items()} == {
        k: x["status"] for k, x in pairs(rep).items()}  # fmt: skip


def test_checks_are_blind(paper):
    v = Checker()
    check(paper, v)
    assert v.prompts
    for _framing, user in v.prompts:
        low = user.lower()
        for word in (
            "cue",
            "duplicate",
            "evidence",
            "detector",
            "score",
            "suggested",
            "active",
            "derives",
            "restates",
            "repeats",
            "premise",
            "dependent",
            "method",
        ):
            assert word not in low, word
    # the two checks see each pair in opposite orders
    seen: dict[str, set[tuple[str, str]]] = {}
    for framing, user in v.prompts:
        for _n, a, b in items_of(user):
            seen.setdefault(framing, set()).add((a, b))
    assert seen["rests"] and {(b, a) for a, b in seen["rests"]} == seen["if_false"]


def test_three_checks_and_batches(paper):
    check(paper, Checker(), settings(verify="off"))
    v = Checker()
    s = settings(verify_checks=3, verify_batch=4)
    check(paper, v, s)
    rep = report(paper)
    assert len(at(rep, 4, 9)["checks"]["items"]) == 3
    assert any(len(items_of(u)) > 1 for _f, u in v.prompts)  # several links per request
    # "Therefore" is verified only by the first framing: with three checks it stays suggested
    assert at(rep, 11, 10)["status"] == "suggested"
    # one check uses the if_false framing alone, which finds no link here (answers are reused)
    v1 = Checker()
    check(paper, v1, settings(verify_checks=1))
    assert v1.asked == 0 and at(report(paper), 11, 10)["status"] == "rejected"
    assert at(report(paper), 4, 9)["status"] == "active"


def test_no_model_leaves_links_suggested(paper):
    check(paper, Checker(), settings(verify_model="demo"))
    rep = report(paper)
    auto = [x for x in rep["links"] if x["origin"] == "auto" and x["kind"] != "basis"]
    assert auto and all(x["status"] == "suggested" for x in auto)
    assert all(x["checks"]["outcome"] == "incomplete" for x in auto)
    # off: the detectors' own statuses (the duplicate is active again)
    check(paper, Checker(), settings(verify="off"))
    assert at(report(paper), 4, 9)["status"] == "active"


def test_budget_stops_the_checks(paper):
    check(paper, Checker(), settings(verify="off"))
    s = settings()
    s.budget.concurrency = 1
    v = Checker(cost=1.0)
    conn = open_db(paper)
    cache = GlobalCache(paper.parent / "gc2")
    try:
        st = ls.refresh(conn, paper, s, verifier=v, cache=cache, max_usd=1.5)
    finally:
        cache.close()
        conn.close()
    assert v.asked == 1 and st["verify"]["budget_exhausted"] and st["cost"] == 1.0


def test_person_decides_over_the_checks(paper):
    check(paper, Checker())
    # a link the checks rejected can still be confirmed by a person
    r = ls.edit(paper, "confirm", "L23", "L14")
    assert r["link"]["status"] == "active" and r["link"]["origin"] == "human"
    assert r["link"]["checks"]["outcome"] == "rejected"
    # a link the checks verified can be rejected, and it never comes back
    ls.edit(paper, "reject", "L24", "L10")
    v = Checker()
    check(paper, v, settings(verify_checks=3))  # a third check is asked, never for those pairs
    rep = report(paper)
    assert at(rep, 24, 10)["status"] == "rejected" and at(rep, 24, 10)["origin"] == "human"
    assert at(rep, 23, 14)["status"] == "active"
    asked = {(a[:20], b[:20]) for _f, u in v.prompts for _n, a, b in items_of(u)}
    assert v.prompts and not any("always halves" in a + b for a, b in asked)


def test_dry_run_counts_link_checks(paper):
    check(paper, Checker())
    s = settings(verify_checks=3)
    out = run_check(paper, s, None, CheckOptions(cache_dir=paper.parent / "gc", dry_run=True))
    note = next(n for n in out.notices if n.startswith("link checks:"))
    conn = open_db(paper)
    n = len(dv.candidates(dd.load(conn), set()))
    conn.close()
    # the third check reuses the tie-break answer the first run asked for its split link
    assert f"about {n} automatic links, {3 * n} checks ({2 * n + 1} cached)" in note
    out = run_check(paper, settings(verify_model="demo"), None,
                    CheckOptions(cache_dir=paper.parent / "gc", dry_run=True))  # fmt: skip
    assert any("stay suggested" in n for n in out.notices)


# ---- interfaces ---------------------------------------------------------------------------------
def test_cli_links_verify_and_list(paper, monkeypatch):
    check(paper, Checker(), settings(verify="off"))
    monkeypatch.setenv("TEXCLAIM_MODEL", "fake/model")
    monkeypatch.setattr("texclaim.check.make_verifier", lambda s, api_key=None: Checker())
    run = CliRunner()
    r = run.invoke(app, ["links", "verify", str(paper)])
    assert r.exit_code == 0, r.output
    assert "verified" in r.output and "rejected" in r.output
    # fake/model is not on the measured list: verified links wait for the person
    assert "stay suggested: fake/model is not on the measured list" in r.output
    r = run.invoke(app, ["links", "list", str(paper)])
    assert "The checks agree; confirm to apply" in r.output
    assert "check 1 (fake/model, " in r.output and "NOT CONFIRMED BY THE MODEL'S CHECKS" in r.output
    # on the measured list (paper config), the same answers (cached: no call) pass verdicts on
    (paper / ".texclaim").mkdir(exist_ok=True)
    (paper / ".texclaim/config.toml").write_text(
        '[dependencies]\ntrusted_models = ["fake/model"]\n'
    )
    r = run.invoke(app, ["links", "verify", str(paper)])
    assert r.exit_code == 0 and "0 model call(s)" in r.output, r.output
    r = run.invoke(app, ["links", "list", str(paper), "--status", "active"])
    assert "Confirmed by 2 separate model checks" in r.output and "passes verdicts on" in r.output
    r = run.invoke(app, ["links", "verify", str(paper), "--checks", "4"])
    assert r.exit_code == 2
    monkeypatch.setenv("TEXCLAIM_MODEL", "demo")
    r = run.invoke(app, ["links", "verify", str(paper)])
    assert r.exit_code == 2 and "demo" in r.output


def test_settings_validate():
    with pytest.raises(ValueError):
        DependencySettings(verify_checks=4)
    with pytest.raises(ValueError):
        DependencySettings(verify="maybe")
    assert Settings().dependencies.verify == "model"
    assert Settings().dependencies.verify_checks == 2


# ---- caveats of the blind checks (PLAN_LINKS L1) -----------------------------------------------
def test_unmeasured_model_leaves_verified_links_suggested(paper):
    check(paper, Checker(), settings(trusted_models=[]))
    rep = report(paper)
    rp = at(rep, 4, 9)
    assert rp["status"] == "suggested" and rp["checks"]["outcome"] == "verified"
    assert rp["checks"]["unmeasured"] is True
    vs.set_verdict(paper, "L10", "false")
    c24 = next(c for c in report(paper)["claims"] if c["line"] == 24)
    assert c24["verdict_source"] != "cascade"  # the checks agree, but the person confirms
    vs.set_verdict(paper, "L10", "clear")
    # a model on the measured list: the same answers pass verdicts on
    v = Checker()
    v.model = "cli:codex/gpt-6-luna"
    check(paper, v, Settings(offline=True, model="cli:codex/gpt-6-luna"))
    assert at(report(paper), 4, 9)["status"] == "active"
    assert "unmeasured" not in at(report(paper), 4, 9)["checks"]
    assert "cli:codex/gpt-6-luna" in dd.measured_models()


def test_may_rest_on_this(paper):
    from texclaim.deps.explain import preview

    check(paper, Checker())
    p = preview(paper, "L10", "false")
    assert [a["line"] for a in p["affected"]] == [24]
    # L11 rests on L10 by a link the checks split on: not affected, but listed with its link
    rest = {m["line"]: m for m in p["may_rest"]}
    assert 11 in rest and rest[11]["premise"] == p["claim"] and rest[11]["status"] == "suggested"
    assert 24 not in rest
    # links the checks did not confirm are listed too; a True verdict lists nothing
    q = preview(paper, "L14", "not-supported")
    assert any(m["line"] == 23 and m["status"] == "rejected" for m in q["may_rest"])
    assert preview(paper, "L14", "true")["may_rest"] == []
    r = CliRunner().invoke(app, ["cascade", "preview", "L14", "false", str(paper)])
    assert "1 more may rest on this" in r.output and "L23 <- L14" in r.output
    # confirming one makes it pass the verdict on; a person's reject removes it from the list
    ls.edit(paper, "confirm", "L23", "L14")
    q = preview(paper, "L14", "not-supported")
    assert any(a["line"] == 23 for a in q["affected"])
    assert not any(m["line"] == 23 for m in q["may_rest"])
    ls.edit(paper, "reject", "L11", "L10")
    assert not any(m["line"] == 11 for m in preview(paper, "L10", "false")["may_rest"])


def test_kind_change_keeps_a_suggested_link_suggested_and_reverse(paper):
    check(paper, Checker())
    r = ls.edit(paper, "kind", "L11", "L10", kind="restates")
    link = r["link"]
    assert link["status"] == "suggested" and link["kind"] == "restates"
    assert link["origin"] == "auto" and link["human"] == "kind" and r["previous"] is None
    # the checks still look at it, and nothing is asked again
    v = Checker()
    check(paper, v)
    again = at(report(paper), 11, 10)
    assert v.asked == 0 and again["status"] == "suggested" and again["kind"] == "restates"
    assert again["checks"]["outcome"] == "split"
    with pytest.raises(ls.LinkError):
        ls.edit(paper, "kind", "L11", "L10")  # no kind given
    # confirming is a separate action
    assert ls.edit(paper, "confirm", "L11", "L10")["link"]["status"] == "active"
    # Reverse: the link is rejected and the other direction added, in one change
    r = ls.edit(paper, "reverse", "L24", "L10")
    rep = report(paper)
    assert at(rep, 24, 10)["status"] == "rejected" and at(rep, 24, 10)["origin"] == "human"
    assert at(rep, 10, 24)["status"] == "active" and at(rep, 10, 24)["origin"] == "human"
    assert r["link"]["id"] == at(rep, 10, 24)["id"]
    assert [x["previous"] for x in r["previous_all"]] == [None, None]
    r = CliRunner().invoke(app, ["links", "kind", "L4", "L9", "restates", str(paper)])
    assert r.exit_code == 0, r.output


def test_links_stop_and_progress(paper):
    import threading

    check(paper, Checker(), settings(verify="off"))
    conn = open_db(paper)
    cache = GlobalCache(paper.parent / "gc3")
    stop = threading.Event()
    stop.set()
    seen = []
    try:
        st = ls.refresh(conn, paper, settings(), verifier=Checker(), cache=cache, stop=stop,
                        on_batch=lambda d, t: seen.append((d, t)))  # fmt: skip
        assert st["model_calls"] == 0 and st["verify"]["stopped"]
        assert st["verify"]["verified"] == 0 and st["verify"]["unsure"] == st["verify"]["links"]
        seen.clear()
        st = ls.refresh(conn, paper, settings(), verifier=Checker(), cache=cache,
                        on_batch=lambda d, t: seen.append((d, t)))  # fmt: skip
    finally:
        cache.close()
        conn.close()
    # the tie-break requests come after the first checks, so the total grows once
    assert st["model_calls"] > 0 and seen[0][0] == 0
    assert seen[-1] == (st["model_calls"], st["model_calls"])
    assert all(d <= t for d, t in seen)


def test_check_links_job_estimate_and_second_click(paper, monkeypatch, tmp_path):
    import time

    from fastapi.testclient import TestClient

    from texclaim.web.app import create_app
    from texclaim.web.projects import ProjectStore

    check(paper, Checker(), settings(verify="off"))
    (paper / ".texclaim").mkdir(exist_ok=True)
    (paper / ".texclaim/config.toml").write_text(
        '[dependencies]\ntrusted_models = ["fake/model"]\ndetect = "free"\n'
    )
    made: list[Checker] = []

    def make(s, api_key=None):
        made.append(Checker())
        return made[-1]

    monkeypatch.setattr("texclaim.check.make_verifier", make)
    with TestClient(create_app(ProjectStore(tmp_path / "data")), base_url="http://127.0.0.1") as c:
        pid = c.post("/api/projects/local", json={"path": str(paper)}).json()["id"]
        c.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
        assert c.get(f"/api/projects/{pid}/links/estimate").json()["usable"] is False
        assert c.post(f"/api/projects/{pid}/links/check", json={}).status_code == 400
        c.put(f"/api/projects/{pid}/settings", json={"model": "fake/model"})
        est = c.get(f"/api/projects/{pid}/links/estimate").json()
        assert est["usable"] and est["measured"] and est["calls"] >= 1 and est["links"] >= 4
        assert est["minutes"] >= 1
        assert "cli:codex/gpt-6-luna" in c.get("/api/config").json()["measured_models"]

        def run() -> dict:
            r = c.post(f"/api/projects/{pid}/links/check", json={})
            assert r.status_code == 200 and r.json()["kind"] == "links", r.text
            for _ in range(200):
                cur = c.get(f"/api/projects/{pid}/runs/current").json()
                if cur["state"] != "running":
                    return cur
                time.sleep(0.05)
            raise AssertionError("links job did not finish")

        cur = run()
        log = cur["log"]
        assert log[0]["type"] == "start" and log[0]["kind"] == "links"
        batches = [e for e in log if e["type"] == "batch"]
        done = log[-1]
        assert done["type"] == "done" and done["kind"] == "links" and done["verified"] >= 1
        # the estimate cannot know which links will need a tie-break before the answers
        assert done["calls"] == est["calls"] + 1 and batches[-1]["done"] == done["calls"]
        assert c.get(f"/api/projects/{pid}/links/estimate").json()["calls"] == 0
        cur = run()  # the second click makes no model call
        assert cur["log"][-1]["calls"] == 0 and cur["log"][-1]["verified"] == done["verified"]
        assert sum(v.asked for v in made) == done["calls"]
