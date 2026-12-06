from texclaim.reporting.review import changes


def _u(i, ch, verdict, bib="a", suppressed=False):
    return {"id": i, "kind": "unit", "claim_hash": ch, "bib_key": bib, "verdict": verdict,
            "claim_text": f"claim {ch}", "file": "m.tex", "line": 1,
            "suppressed": suppressed}  # fmt: skip


def _rep(units, flagged=("contradicted", "not_found")):
    return {"run": {"run_id": "r"}, "units": units,
            "findings": [u for u in units if u["verdict"] in flagged]}  # fmt: skip


def test_changes_between_reports():
    before = _rep([_u("F-1", "h1", "contradicted"), _u("F-2", "h2", "not_found"),
                   _u("F-3", "h3", "contradicted"), _u("F-4", "h4", "supported")])  # fmt: skip
    now = _rep([_u("F-1", "h1", "contradicted"), _u("F-2", "h2", "supported"),
                _u("F-4", "h4", "contradicted"), _u("F-5", "h5x", "supported")])  # fmt: skip
    c = changes(before, now)
    assert c["persisting"] == ["F-1"] and c["new"] == ["F-4"]
    how = {r["claim_text"]: (r["how"], r["verdict_now"]) for r in c["resolved"]}
    assert how == {"claim h2": ("verdict", "supported"), "claim h3": ("rewritten", None)}


def test_no_changes_without_a_comparable_report():
    now = _rep([_u("F-1", "h1", "contradicted")])
    assert changes(None, now) is None
    assert changes({"units": [{"id": "F-1", "verdict": "supported"}]}, now) is None
