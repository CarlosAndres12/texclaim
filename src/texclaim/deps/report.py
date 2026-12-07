"""The cascade in reports: effective verdicts, explanations, notes and `cascade` findings
(PLAN_V4 §5 R17, R20, §7 report schema 2)."""

from __future__ import annotations

import json

from texclaim.deps import cascade as cc
from texclaim.deps.state import CascadeState

RESULT_FIELDS = ("verdict", "reason_code", "citation_function", "evidence_scope", "claim_scope",
                 "analysis", "what_is_wrong", "what_source_says", "suggested_fix", "confidence",
                 "model", "prompt_version")  # fmt: skip


def _swap_self_unit(u: dict, row, context: dict, run_id: str | None) -> None:
    """Show the context result R13 chose for a `@self` unit; the plain verdict stays on record."""
    u["plain_verdict"] = u["verdict"]
    for f in RESULT_FIELDS:
        u[f] = row[f]
    u["needs_review"] = bool(row["needs_review"])
    u["quotes"] = [{**q, "section": None, "link": None}
                   for q in json.loads(row["evidence_json"] or "[]")]  # fmt: skip
    u["verified_this_run"] = (
        bool(run_id) and row["run_id"] == run_id and row["origin"] in ("llm", "table")
    )
    u["context"] = {"hash": row["context_hash"], "premises": context}
    if u.get("verdict_source") != "human":
        u["effective_verdict"] = u["verdict"]


def apply(
    state: CascadeState,
    claims: list[dict],
    units_by_claim: dict[int, list[dict]],
    run_id: str | None,
    link_notes: dict[str, list[str]],
) -> None:
    """Write the cascade into the report's claims and `@self` units (in place)."""
    pk = {c.key: c.pk for c in state.rows}
    swapped: set[str] = set()
    for c in claims:
        st = state.statuses.get(c["key"])
        if st is None:
            continue
        notes = [dict(n) for n in st.notes]
        for code in link_notes.get(c["key"], []):
            if not any(n["code"] == code for n in notes):
                notes.append({"code": code, "about": []})
        c.update({
            "effective_verdict": st.effective, "verdict_source": st.source,
            "kind": state.kinds.get(c["key"]), "cap": st.cap, "because": st.because,
            "root": st.root, "chain": cc.chain(state.statuses, c["key"]) if st.root else [],
            "chain_text": state.chain_text(c["key"]) if st.root else [],
            "notes": notes, "context": st.context, "context_hash": st.context_hash,
            "recheck": st.recheck, "recheck_person": st.person,
            "label": state.labels.get(c["key"], c["key"]),
        })  # fmt: skip
        if st.self_context:
            ukey = state.self_units.get(c["key"])
            row = state.contexts.get(ukey or "", {}).get(st.self_context)
            unit = next((u for u in units_by_claim.get(pk[c["key"]], [])
                         if u["unit_key"] == ukey), None)  # fmt: skip
            if row is not None and unit is not None and ukey not in swapped:
                swapped.add(ukey)
                _swap_self_unit(unit, row, json.loads(row["context_json"]), run_id)


def findings(claims: list[dict]) -> list[dict]:
    """R20: `cascade` findings. premise_failed (E <= N) and premise_weak (E = P) when the value
    is inherited; premise_conflict (your verdict or an independent source disagrees with a
    premise); restatement_contradicted (a copy of this statement failed its own check)."""
    out = []
    for c in claims:
        codes: list[str] = []
        e = c.get("effective_verdict")
        if c.get("verdict_source") == "cascade" and cc.rank(e) is not None:
            codes.append("premise_failed" if cc.rank(e) <= cc.RANK[cc.N] else
                         "premise_weak" if cc.rank(e) == cc.RANK[cc.P] else "")  # fmt: skip
        for n in c.get("notes") or []:
            if n["code"] in ("premise_conflict", "restatement_contradicted"):
                codes.append(n["code"])
        for code in dict.fromkeys(x for x in codes if x):
            about = sorted({a for n in c.get("notes") or [] if n["code"] == code
                            for a in n["about"]})  # fmt: skip
            out.append({
                "kind": "cascade", "code": code,
                "id": "X-" + c["key"].removeprefix("K-").replace("#", "-") + "-" + code[:12],
                "claim_key": c["key"], "file": c["file"], "line": c["line"],
                "claim_latex": c["claim_latex"], "claim_text": c["text"], "verdict": e,
                "own_verdict": c.get("own_verdict"), "because": c.get("because") or [],
                "root": c.get("root") or [], "chain": c.get("chain") or [],
                "chain_text": c.get("chain_text") or [], "about": about,
                "recheck": c.get("recheck"), "suppressed": False,
                "claim_origin": c["origin"], "role": c["role"],
            })  # fmt: skip
    return out


def summary(state: CascadeState) -> dict:
    """Run counts: inherited verdicts and re-check offers."""
    st = state.statuses.values()
    return {
        "inherited": sum(1 for s in st if s.source == "cascade"),
        "offers": sum(1 for s in st if s.recheck),
        "offers_person": sum(1 for s in st if s.recheck and s.person),
        "cycles": sum(1 for s in st if s.cycle),
    }
