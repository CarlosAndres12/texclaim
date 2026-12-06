"""Phase 25: the cascade (PLAN_V4 §5): every rule as a fixture, the worked examples (via the
gold scenarios in evals/cascade), the cascade reviewers' counterexamples as regression tests and
the R21 properties with Hypothesis."""

import importlib.util
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from texclaim.deps import cascade as cc
from texclaim.deps.cascade import C, ClaimIn, ContextResult, LinkIn, N, P, S, U, UnitIn

_RUN = Path(__file__).resolve().parents[1] / "evals" / "cascade" / "run.py"
_spec = importlib.util.spec_from_file_location("cascade_scenarios", _RUN)
scenarios = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scenarios)


def claim(key, kind=None):
    return ClaimIn(key, key, f"Statement {key}.", kind)


def compute(claims, units, links=(), human=None):
    cl = [c if isinstance(c, ClaimIn) else claim(c) for c in claims]
    us = {
        k: [u if isinstance(u, UnitIn) else UnitIn("@self", u) for u in v]
        for k, v in units.items()
    }  # fmt: skip
    return cc.compute(cl, us, human or {}, [LinkIn(*x) if isinstance(x, tuple) else x
                                            for x in links])  # fmt: skip


def codes(st_):
    return {n["code"] for n in st_.notes}


# ---- the gold scenarios (worked examples 5.1) must all pass --------------------------------------
@pytest.mark.parametrize("name,data", scenarios.load(), ids=[n for n, _ in scenarios.load()])
def test_gold_scenarios(name, data):
    assert scenarios.run_scenario(data) == []


# ---- R2, R4, R8 ----------------------------------------------------------------------------------
def test_values_and_own_verdict():
    assert cc.vmin(None, cc.RANK[S], cc.TOP) == cc.RANK[S]
    assert cc.vmin(None) is None and cc.vmin(cc.TOP) == cc.TOP
    assert cc.own_verdict([C, S]) == (P, "SOURCES_DISAGREE")
    assert cc.own_verdict([C, N]) == (C, None)
    assert cc.own_verdict([N, P]) == (P, None)
    assert cc.own_verdict([U]) == (U, None)
    assert cc.own_verdict([]) == (None, None)


@pytest.mark.parametrize(
    "kind,premise,cap,note",
    [
        ("derives", S, None, None), ("restates", S, None, None), ("repeats", S, None, None),
        ("derives", P, P, None), ("restates", P, P, None), ("repeats", P, P, None),
        ("derives", N, N, None), ("restates", N, N, None), ("repeats", N, N, None),
        ("derives", C, N, None), ("restates", C, N, "premise_contradicted"),
        ("repeats", C, C, None),
        ("derives", U, None, "premise_unverified"), ("repeats", U, None, "premise_unverified"),
    ],
)  # fmt: skip
def test_cap_table_r8(kind, premise, cap, note):
    out = compute(["D", "Q"], {"D": [S], "Q": [U]}, [("D", "Q", kind)],
                  human={"Q": premise} if premise != U else {})  # fmt: skip
    d = out["D"]
    assert d.cap == cap
    assert d.effective == (cap or S)
    if note:
        assert note in codes(d)


def test_repeats_versus_restates_a_counterexample():
    """A paraphrase of a false statement may be true (N); a copy of it is false (C)."""
    out = compute(["A", "B", "Q"], {"A": [S], "B": [S], "Q": [U]},
                  [("A", "Q", "repeats"), ("B", "Q", "restates")], {"Q": C})  # fmt: skip
    assert out["A"].effective == C and out["B"].effective == N


# ---- R5 ------------------------------------------------------------------------------------------
def test_human_claim_scope_and_conflicts():
    out = compute(["D", "Q"], {"D": [S], "Q": [U]}, [("D", "Q", "derives")], {"D": S, "Q": C})
    assert out["D"].effective == S and out["D"].source == "human"
    assert "premise_conflict" in codes(out["D"])
    out = compute(["A", "B"], {"A": [S], "B": [S]}, [("A", "B", "restates")], {"A": S, "B": C})
    assert "human_inconsistent" in codes(out["A"]) and "human_inconsistent" in codes(out["B"])


def test_cant_tell_is_neutral_but_capped():
    out = compute(["D", "Q"], {"D": [S], "Q": [U]}, [("D", "Q", "derives")], {"D": U})
    assert out["D"].own == U and out["D"].effective == U
    out = compute(["D", "Q"], {"D": [S], "Q": [U]}, [("D", "Q", "derives")], {"D": U, "Q": C})
    assert out["D"].effective == N and out["D"].source == "cascade"


def test_an_unchecked_claim_never_inherits_a_positive_verdict():
    """A cap is an upper bound, not evidence: a premise that is partly true does not make an
    unchecked claim 'partly true'; a failed premise still marks it not supported."""
    out = compute(["D", "Q"], {"D": [U], "Q": [P]}, [("D", "Q", "restates")], {})
    assert out["D"].effective == U
    out = compute(["D", "Q"], {"D": [], "Q": [N]}, [("D", "Q", "derives")], {})
    assert out["D"].effective == N and out["D"].source == "cascade"


# ---- R9 groups only on derives -------------------------------------------------------------------
def test_groups_only_on_derives():
    links = [LinkIn("D", "A", "restates", "g"), LinkIn("D", "B", "restates", "g")]
    out = compute(["D", "A", "B"], {"D": [S], "A": [S], "B": [U]}, links, {"B": C})
    assert out["D"].effective == N  # restates links are not alternatives
    links = [LinkIn("D", "A", "derives", "g"), LinkIn("D", "B", "derives", "g")]
    out = compute(["D", "A", "B"], {"D": [S], "A": [S], "B": [U]}, links, {"B": C})
    assert out["D"].effective == S
    out = compute(["D", "A", "B"], {"D": [S], "A": [U], "B": [U]}, links, {"A": N, "B": C})
    assert out["D"].effective == N  # the group's best member


# ---- R10 the narrow shield -----------------------------------------------------------------------
@pytest.mark.parametrize(
    "unit,shielded",
    [
        (UnitIn("smith", S, citation_function="SUPPORTS_CLAIM", covers=True), True),
        (UnitIn("smith", S, citation_function="POINTER", covers=True), False),
        (UnitIn("smith", S, citation_function="ATTRIBUTION", covers=True), False),
        (UnitIn("smith", S, citation_function="SUPPORTS_CLAIM", covers=False), False),
        (UnitIn("smith", P, citation_function="SUPPORTS_CLAIM", covers=True), False),
        (UnitIn("@corpus", S), True),
    ],
)
def test_shield_only_for_independent_full_support(unit, shielded):
    out = compute(["D", "Q"], {"D": [unit], "Q": [U]}, [("D", "Q", "derives")], {"Q": C})
    d = out["D"]
    if shielded:
        assert d.effective == unit.verdict and "premise_conflict" in codes(d)
    else:
        assert d.effective == N


def test_shield_on_restatements_depends_on_the_root():
    unit = UnitIn("smith", S, citation_function="SUPPORTS_CLAIM", covers=True)
    model_root = compute(["D", "Q"], {"D": [unit], "Q": [C]}, [("D", "Q", "repeats")])
    assert model_root["D"].effective == P and "SOURCES_DISAGREE" in codes(model_root["D"])
    human_root = compute(["D", "Q"], {"D": [unit], "Q": [U]}, [("D", "Q", "repeats")], {"Q": C})
    assert human_root["D"].effective == C


# ---- R12, R13 contexts ---------------------------------------------------------------------------
def _with_context(out, key, verdict, base_units):
    st_ = out[key]
    r = ContextResult(st_.context_hash, {p: e["value"] for p, e in st_.context.items()}, verdict)
    return {**base_units, key: [UnitIn("@self", base_units[key][0], contexts=(r,))]}


def test_recheck_lifts_the_caps_it_was_told_about():
    units = {"D": [S], "Q": [U]}
    links = [("D", "Q", "derives")]
    out = compute(["D", "Q"], units, links, {"Q": C})
    assert out["D"].effective == N and out["D"].recheck
    lifted = compute(["D", "Q"], _with_context(out, "D", S, units), links, {"Q": C})
    assert lifted["D"].effective == S and lifted["D"].source == "model" and not lifted["D"].recheck
    neutral = compute(["D", "Q"], _with_context(out, "D", U, units), links, {"Q": C})
    assert neutral["D"].effective == N  # a neutral re-check keeps the cap


def test_lowering_a_premise_never_raises_a_claim():
    units = {"D": [S], "A": [U], "B": [U]}
    links = [("D", "A", "derives"), ("D", "B", "derives")]
    out = compute(["D", "A", "B"], units, links, {"A": N})
    lifted_units = _with_context(out, "D", S, units)
    assert compute(["D", "A", "B"], lifted_units, links, {"A": N})["D"].effective == S
    # A lower: the result told about "A: N" still applies but no longer exactly
    worse = compute(["D", "A", "B"], lifted_units, links, {"A": C})
    assert worse["D"].effective == N
    # another premise lowered: still not above what the cap says
    other = compute(["D", "A", "B"], lifted_units, links, {"A": N, "B": C})
    assert other["D"].effective == N


def test_a_context_result_never_applies_once_the_premise_is_better():
    units = {"D": [S], "Q": [U]}
    links = [("D", "Q", "derives")]
    out = compute(["D", "Q"], units, links, {"Q": C})
    down = _with_context(out, "D", N, units)
    assert compute(["D", "Q"], down, links, {"Q": C})["D"].effective == N
    assert compute(["D", "Q"], down, links, {})["D"].effective == S  # free undo


def test_corpus_and_cited_units_never_take_a_context():
    r = ContextResult("x", {"Q": C}, C)
    units = {"D": [UnitIn("@corpus", S, contexts=(r,)), UnitIn("smith", S, contexts=(r,))],
             "Q": [U]}  # fmt: skip
    out = compute(["D", "Q"], units, [("D", "Q", "derives")], {"Q": C})
    assert out["D"].self_verdict is None and not out["D"].recheck


def test_neutral_premises_are_not_a_context():
    out = compute(["D", "Q"], {"D": [S], "Q": [U]}, [("D", "Q", "derives")])
    assert out["D"].context == {} and out["D"].context_hash == "" and not out["D"].recheck


# ---- R14 offers, R15 basis, R16 reverse ----------------------------------------------------------
def test_offers_skip_human_verdicts_and_know_who_caused_them():
    links = [("D", "Q", "derives"), ("E", "Q", "derives")]
    out = compute(["D", "E", "Q"], {"D": [S], "E": [S], "Q": [C]}, links, {"E": S})
    assert out["D"].recheck and not out["D"].person  # the model said Q is false
    assert not out["E"].recheck  # a person's verdict is never re-checked
    out = compute(["D", "Q"], {"D": [S], "Q": [U]}, links[:1], {"Q": C})
    assert out["D"].person
    human_link = LinkIn("D", "Q", "derives", None, True)
    out = compute(["D", "Q"], {"D": [S], "Q": [C]}, [human_link])
    assert out["D"].person  # a link the person added


def test_basis_links_never_cap():
    out = compute(["D", "Q"], {"D": [C], "Q": [U]}, [("D", "Q", "basis")], {"Q": C})
    assert out["D"].effective == C and out["D"].cap is None
    assert "counter_evidence_changed" in codes(out["D"]) and out["D"].recheck


def test_reverse_note_leaves_the_premise_unchanged():
    out = compute(["S1", "P1"], {"S1": [C], "P1": [S]}, [("S1", "P1", "restates")])
    assert out["P1"].effective == S and "restatement_contradicted" in codes(out["P1"])
    assert out["P1"].recheck
    # inherited failure is not "its own reasons"
    out = compute(["S1", "P1", "Q"], {"S1": [S], "P1": [S], "Q": [U]},
                  [("S1", "P1", "restates"), ("P1", "Q", "derives")], {"Q": C})  # fmt: skip
    assert "restatement_contradicted" not in codes(out["P1"])


# ---- R17 explanation, R18 cycles -----------------------------------------------------------------
def test_because_root_and_chain():
    out = compute(["L90", "L88", "L52", "L40"], {"L90": [S], "L88": [S], "L52": [U], "L40": [U]},
                  [("L90", "L88", "derives"), ("L88", "L52", "derives"),
                   ("L88", "L40", "derives")], {"L52": C})  # fmt: skip
    assert [b["premise"] for b in out["L90"].because] == ["L88"]
    assert out["L90"].root == ["L52"]
    assert cc.chain(out, "L90") == [["L90", "L88", "L52"]]
    text = cc.chain_text(out, "L90", {k: k for k in out}, {"L52": C})
    assert text == ["L90 ← L88 ← L52 (False, set by you)"]


def test_cycles_terminate_and_are_noted():
    links = [("A", "B", "derives"), ("B", "C1", "derives"), ("C1", "A", "derives")]
    out = compute(["A", "B", "C1"], {"A": [S], "B": [S], "C1": [N]}, links)
    assert {k: v.effective for k, v in out.items()} == {"A": N, "B": N, "C1": N}
    assert all("dependency_cycle" in codes(v) for v in out.values())


# ---- R19 triage, R20 findings, R22 kinds ---------------------------------------------------------
def test_compute_takes_no_triage():
    import inspect

    assert list(inspect.signature(cc.compute).parameters) == [
        "claims", "unit_results", "human", "links"]  # fmt: skip


def test_kinds_are_neutral_and_noted_transitively():
    cl = [claim("A", "opinion"), claim("D"), claim("E")]
    out = compute(cl, {"A": [C], "D": [S], "E": [S]},
                  [("D", "A", "derives"), ("E", "D", "derives")])  # fmt: skip
    assert out["A"].own == U and out["A"].effective == U
    assert out["D"].effective == S and "rests_on_opinion" in codes(out["D"])
    assert "rests_on_opinion" in codes(out["E"]) and "premise_unverified" not in codes(out["D"])
    back = compute(["A", "D", "E"], {"A": [C], "D": [S], "E": [S]},
                   [("D", "A", "derives"), ("E", "D", "derives")])  # fmt: skip
    assert "rests_on_opinion" not in codes(back["E"]) and back["D"].effective == N


def test_suggested_links_never_cascade():
    from texclaim.deps.state import cascade_links

    links = [{"dependent": "D", "premise": "Q", "kind": "derives", "status": "suggested"},
             {"dependent": "E", "premise": "Q", "kind": "derives", "status": "rejected"},
             {"dependent": "F", "premise": "Q", "kind": "derives", "status": "active",
              "origin": "human"}]  # fmt: skip
    got = cascade_links(links)
    assert [(x.dependent, x.human) for x in got] == [("F", True)]


# ---- R21 properties ------------------------------------------------------------------------------
KEYS = ["A", "B", "C", "D", "E", "F"]
VERDICTS = st.sampled_from([S, P, N, C, U])
RANKED = st.sampled_from([S, P, N, C])


@st.composite
def worlds(draw, contexts=False, groups=True):
    keys = KEYS[: draw(st.integers(2, len(KEYS)))]
    units = {}
    for k in keys:
        lst = []
        if draw(st.booleans()):
            lst.append(UnitIn("@self", draw(VERDICTS)))
        if draw(st.booleans()):
            lst.append(UnitIn("src", draw(VERDICTS), False, draw(st.sampled_from(
                ["SUPPORTS_CLAIM", "POINTER"])), draw(st.booleans())))  # fmt: skip
        units[k] = lst
    pairs = draw(st.lists(st.tuples(st.sampled_from(keys), st.sampled_from(keys)), max_size=8))
    links = []
    for d, p in pairs:
        if d == p:
            continue
        kind = draw(st.sampled_from(["derives", "restates", "repeats", "basis"]))
        group = draw(st.sampled_from([None, "g"])) if groups and kind == "derives" else None
        links.append(LinkIn(d, p, kind, group, draw(st.booleans())))
    human = {k: draw(VERDICTS) for k in keys if draw(st.integers(0, 3)) == 0}
    kinds = {k: draw(st.sampled_from([None, "opinion", "result"])) for k in keys}
    claims = [ClaimIn(k, k, f"Statement {k}.", kinds[k]) for k in keys]
    return claims, units, human, links


def snap(out):
    return {k: (v.effective, v.source, v.context_hash, cc._codes(v), v.recheck)
            for k, v in out.items()}  # fmt: skip


PROPS = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@PROPS
@given(worlds(), st.randoms())
def test_pure_idempotent_and_order_independent(world, rnd):
    claims, units, human, links = world
    a = snap(cc.compute(claims, units, human, links))
    assert snap(cc.compute(claims, units, human, links)) == a
    c2, l2 = list(claims), list(links)
    rnd.shuffle(c2)
    rnd.shuffle(l2)
    assert snap(cc.compute(c2, units, dict(reversed(list(human.items()))), l2)) == a


@PROPS
@given(worlds(), st.sampled_from(KEYS), RANKED)
def test_removing_an_input_restores_the_output(world, key, verdict):
    claims, units, human, links = world
    a = snap(cc.compute(claims, units, human, links))
    cc.compute(claims, units, {**human, key: verdict}, links)
    assert snap(cc.compute(claims, units, human, links)) == a


def _le(a, b):
    """a <= b over effective verdicts (neutral compares as unknown: skipped)."""
    ra, rb = cc.rank(a), cc.rank(b)
    return ra is None or rb is None or ra <= rb


@PROPS
@given(worlds(groups=False), st.data())
def test_monotone_in_human_verdicts(world, data):
    claims, units, human, links = world
    key = data.draw(st.sampled_from([c.key for c in claims]))
    hi = data.draw(RANKED)
    lo = data.draw(st.sampled_from([v for v in (S, P, N, C) if cc.RANK[v] <= cc.RANK[hi]]))
    up = cc.compute(claims, units, {**human, key: hi}, links)
    down = cc.compute(claims, units, {**human, key: lo}, links)
    for k in up:
        assert _le(down[k].effective, up[k].effective), k


@PROPS
@given(worlds(groups=False), st.data())
def test_monotone_in_unit_verdicts(world, data):
    claims, units, human, links = world
    key = data.draw(st.sampled_from([c.key for c in claims]))
    if not units[key]:
        return
    i = data.draw(st.integers(0, len(units[key]) - 1))
    u = units[key][i]
    if cc.rank(u.verdict) is None:
        return
    lower = data.draw(
        st.sampled_from([v for v in (S, P, N, C) if cc.RANK[v] <= cc.rank(u.verdict)])
    )
    from dataclasses import replace

    units2 = {**units, key: [*units[key][:i], replace(u, verdict=lower), *units[key][i + 1 :]]}
    a = cc.compute(claims, units, human, links)
    b = cc.compute(claims, units2, human, links)
    for k in a:
        assert _le(b[k].effective, a[k].effective), k


@PROPS
@given(worlds(groups=False), st.data())
def test_monotone_in_added_links(world, data):
    claims, units, human, links = world
    keys = [c.key for c in claims]
    d = data.draw(st.sampled_from(keys))
    p = data.draw(st.sampled_from([k for k in keys if k != d]))
    if any(ln.dependent == d and ln.premise == p for ln in links):
        return
    kind = data.draw(st.sampled_from(["derives", "restates", "repeats"]))
    a = cc.compute(claims, units, human, links)
    b = cc.compute(claims, units, human, [*links, LinkIn(d, p, kind)])
    for k in a:
        assert _le(b[k].effective, a[k].effective), k


@PROPS
@given(worlds())
def test_never_above_the_plain_check_without_a_person(world):
    claims, units, human, links = world
    out = cc.compute(claims, units, human, links)
    for k, v in out.items():
        if k in human or cc.rank(v.effective) is None:
            continue
        plain = cc.rank(v.own_plain)
        if plain is not None and not [c for c in claims if c.key == k][0].kind == "opinion":
            assert cc.rank(v.effective) <= plain


@PROPS
@given(worlds(), st.data())
def test_contexts_terminate_and_undo_is_free(world, data):
    """Store a re-check result for every offered claim, then drop the person's verdicts: the
    output is the one without any verdict (free undo), and everything terminates."""
    claims, units, human, links = world
    base = snap(cc.compute(claims, units, {}, links))
    out = cc.compute(claims, units, human, links)
    units2 = {k: list(v) for k, v in units.items()}
    for k, s_ in out.items():
        if not s_.recheck:
            continue
        lst = units2[k]
        for i, u in enumerate(lst):
            if u.bib_key == "@self" and not u.human:
                r = ContextResult(s_.context_hash, {p: e["value"] for p, e in s_.context.items()},
                                  data.draw(VERDICTS))  # fmt: skip
                lst[i] = UnitIn(u.bib_key, u.verdict, u.human, u.citation_function, u.covers,
                                (*u.contexts, r))  # fmt: skip
    cc.compute(claims, units2, human, links)
    plain = {k: [UnitIn(u.bib_key, u.verdict, u.human, u.citation_function, u.covers)
                 for u in v] for k, v in units2.items()}  # fmt: skip
    assert snap(cc.compute(claims, plain, {}, links)) == base
