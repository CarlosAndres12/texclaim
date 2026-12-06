"""`texclaim cascade explain|preview` and the re-check estimate, shared by the CLI, the web app
and the MCP server. Nothing here writes or calls a model."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from texclaim import paths
from texclaim.config import ConfigError, Settings
from texclaim.deps import cascade as cc
from texclaim.deps import state as ds
from texclaim.verdicts import service as vs
from texclaim.verdicts import store


def _state(folder: Path) -> ds.CascadeState:
    from texclaim.db.state_store import open_db

    if not paths.paper_db_path(folder).exists():
        raise ConfigError(f"no state in {folder}; run `texclaim check` first")
    conn = open_db(folder)
    try:
        return ds.load_state(conn, folder)
    finally:
        conn.close()


def _brief(state: ds.CascadeState, key: str) -> dict:
    row = next((c for c in state.rows if c.key == key), None)
    return {"key": key, "label": state.labels.get(key, key), "text": state.texts.get(key, ""),
            "file": row.file if row else None, "line": row.line if row else None}  # fmt: skip


def status_json(state: ds.CascadeState, key: str) -> dict:
    st = state.statuses[key]
    return {
        **_brief(state, key), **st.to_json(), "kind": state.kinds.get(key),
        "human": state.human.get(key), "chain": cc.chain(state.statuses, key) if st.root else [],
        "chain_text": state.chain_text(key) if st.root else [],
        "because": [{**b, **{k: v for k, v in _brief(state, b["premise"]).items()
                             if k != "key"}} for b in st.because],
        "premises": [_brief(state, ln.premise) | {"kind": ln.kind}
                     for ln in state.links if ln.dependent == key],
        "dependents": [_brief(state, ln.dependent) | {"kind": ln.kind}
                       for ln in state.links if ln.premise == key],
    }  # fmt: skip


def explain(folder: Path, selector: str) -> dict:
    """Why a claim has its effective verdict: own verdict, caps, chain to the root, notes,
    context and whether a re-check is offered."""
    rows = vs.load_rows(folder)
    claim = vs.one(rows, selector)
    state = _state(folder)
    return status_json(state, claim.key)


def preview(folder: Path, selector: str, label: str, *, source: str | None = None) -> dict:
    """What-if: the claims whose effective verdict, source or notes would change if `label` were
    set on the claim (or on one of its sources). No writes."""
    label = (label or "").strip().lower()
    if label not in store.ALL_LABELS:
        raise store.VerdictError(f"label must be one of {', '.join(store.ALL_LABELS)}")
    rows = vs.load_rows(folder)
    claim = vs.one(rows, selector)
    state = _state(folder)
    verdict = None if label == store.CLEAR else store.LABELS[label][0]
    human = dict(state.human)
    units = state.units
    if source is None:
        if verdict is None:
            human.pop(claim.key, None)
        else:
            human[claim.key] = verdict
    else:
        if source not in claim.bib_keys:
            raise vs.SelectorError(f"{claim.key} does not cite {source}")
        units = {k: list(v) for k, v in state.units.items()}
        lst = units.get(claim.key, [])
        for i, u in enumerate(lst):
            if u.bib_key == source:
                lst[i] = replace(u, verdict=verdict, human=verdict is not None)
    after = cc.compute(state.claims, units, human, state.links)
    changed = cc.diff(state.statuses, after)
    affected = []
    for k in changed:
        if k == claim.key:
            continue
        a, b = state.statuses[k], after[k]
        affected.append({**_brief(state, k), "before": a.effective, "after": b.effective,
                         "source_before": a.source, "source_after": b.source})  # fmt: skip
    me = after[claim.key]
    may_rest = []
    if label in FAILING and source is None:
        may_rest = may_rest_on(folder, state, [claim.key, *(a["key"] for a in affected)],
                               skip={claim.key, *(a["key"] for a in affected)})  # fmt: skip
    return {
        "claim": claim.key,
        "label": label,
        "source": source,
        "count": len(affected),
        "affected": affected,
        "effective": me.effective,
        "offers": sum(1 for s in after.values() if s.recheck),
        "offers_before": sum(1 for s in state.statuses.values() if s.recheck),
        "may_rest": may_rest,
    }


FAILING = ("false", "partly", "not-supported")


def may_rest_on(folder: Path, state: ds.CascadeState, premises: list[str],
                skip: set[str]) -> list[dict]:  # fmt: skip
    """Statements that may rest on `premises` but are not affected: linked to them by a
    suggested link or by one the checks did not confirm (status rejected, origin auto). Each
    with the link a person can confirm. Links a person rejected are left out."""
    from texclaim.db.state_store import open_db
    from texclaim.deps import detect as dd
    from texclaim.deps import view as dv

    conn = open_db(folder)
    try:
        links = dv.build(folder, state.rows, dd.load(conn)).links
    finally:
        conn.close()
    want = set(premises)
    out: dict[str, dict] = {}
    for x in links:
        if x["premise"] not in want or x["dependent"] in skip or x["kind"] == "basis":
            continue
        open_ = x["status"] == "suggested" or (x["status"] == "rejected" and x["origin"] != "human")
        if not open_ or x["dependent"] in out:
            continue
        out[x["dependent"]] = {
            **_brief(state, x["dependent"]), "premise": x["premise"], "kind": x["kind"],
            "premise_label": state.labels.get(x["premise"], x["premise"]),
            "status": x["status"], "outcome": (x.get("checks") or {}).get("outcome"),
        }  # fmt: skip
    return list(out.values())


def estimate_cost(model: str | None, input_tokens: int, calls: int) -> tuple[float | None, str]:
    """(USD or None, billing): billing is subscription (agent CLIs), local, demo, api, unknown."""
    if not calls:
        return 0.0, "api"
    if not model:
        return None, "unknown"
    if model == "demo":
        return 0.0, "demo"
    if model.startswith("cli:"):
        return None, "subscription"
    from texclaim.verifier import local_server

    if local_server.is_local(model):
        return None, "local"
    try:
        import litellm

        p, c = litellm.cost_per_token(model=model, prompt_tokens=input_tokens,
                                      completion_tokens=400 * calls)  # fmt: skip
        return round(p + c, 4), "api"
    except Exception:  # noqa: BLE001 - unknown price
        return None, "unknown"


def recheck_estimate(folder: Path, settings: Settings) -> dict:
    """The offered re-checks (R14) with an estimate of their cost."""
    from texclaim.db.state_store import open_db
    from texclaim.verifier.evidence import estimate_tokens

    state = _state(folder)
    keys = ds.offers(state)
    tokens = 0
    if keys:
        conn = open_db(folder)
        try:
            pages = conn.execute(
                "SELECT text_sha256 FROM references_catalog WHERE bib_key='@self'"
            ).fetchone()
            size = 0
            if pages and pages["text_sha256"]:
                size = conn.execute(
                    "SELECT COALESCE(SUM(LENGTH(text)),0) FROM source_pages WHERE text_sha256=?",
                    (pages["text_sha256"],),
                ).fetchone()[0]
        finally:
            conn.close()
        per = estimate_tokens(size) + 900
        for k in keys:
            tokens += per + estimate_tokens(state.texts.get(k, ""))
    usd, billing = estimate_cost(settings.model, tokens, len(keys))
    person = [k for k in keys if state.statuses[k].person]
    return {
        "count": len(keys), "person": len(person), "keys": keys, "input_tokens": tokens,
        "cost_usd": usd, "billing": billing, "model": settings.model,
        "setting": settings.cascade.recheck,
    }  # fmt: skip
