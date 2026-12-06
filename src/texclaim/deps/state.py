"""The cascade's inputs read from state.db and `.texclaim/verdicts.json`, and the resolver for
context results (PLAN_V4 §5.2, §7).

`current_results` holds only context-free (plain) results. Results of `@self` checks re-run with
a PREMISE STATUS block carry a `context_hash` and are read here, latest per (unit, context); the
cascade (R13) decides which one a claim uses.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.deps import cascade as cc
from texclaim.verdicts import store
from texclaim.verdicts.keys import key_text
from texclaim.verdicts.view import ClaimRow, HumanView, claim_rows, human_view

_WORD = re.compile(r"\w+", re.U)


def covers(span: str | None, claim_text: str) -> bool:
    """Whether a citation's attributed span covers the whole claim (R10): at least 90 % of the
    claim's words are in the span."""
    words = [w.lower() for w in _WORD.findall(key_text(claim_text))]
    if not words or not span:
        return False
    have = {w.lower() for w in _WORD.findall(key_text(span))}
    return sum(w in have for w in words) >= 0.9 * len(words)


def context_rows(conn: sqlite3.Connection) -> dict[str, dict[str, sqlite3.Row]]:
    """The latest result per (@self unit, context hash), with what the context stood for."""
    try:
        rows = conn.execute(
            "SELECT r.*, uc.context_json, uc.block, uc.claim_key AS context_claim"
            " FROM verification_results r JOIN unit_context uc"
            " ON uc.unit_key = r.unit_key AND uc.context_hash = r.context_hash"
            " WHERE r.context_hash != '' AND r.result_id = (SELECT MAX(result_id)"
            " FROM verification_results WHERE unit_key = r.unit_key"
            " AND context_hash = r.context_hash)"
        ).fetchall()
    except sqlite3.OperationalError:  # a database from before phase 25
        return {}
    out: dict[str, dict[str, sqlite3.Row]] = {}
    for r in rows:
        out.setdefault(r["unit_key"], {})[r["context_hash"]] = r
    return out


def labels(rows: list[ClaimRow]) -> dict[str, str]:
    """How chains name claims: L88 in a one-file document, main.tex:88 otherwise."""
    files = {c.file for c in rows}
    one = len(files) <= 1
    return {c.key: (f"L{c.line}" if one else f"{c.file}:{c.line}") for c in rows}


@dataclass
class CascadeState:
    rows: list[ClaimRow]
    claims: list[cc.ClaimIn]
    units: dict[str, list[cc.UnitIn]]
    human: dict[str, str]
    links: list[cc.LinkIn]
    kinds: dict[str, str]
    self_units: dict[str, str]  # claim key -> its @self unit key
    contexts: dict[str, dict[str, sqlite3.Row]]
    labels: dict[str, str]
    texts: dict[str, str]
    statuses: dict[str, cc.Status] = field(default_factory=dict)

    def compute(self, human: dict[str, str] | None = None,
                links: list[cc.LinkIn] | None = None) -> dict[str, cc.Status]:  # fmt: skip
        return cc.compute(self.claims, self.units, self.human if human is None else human,
                          self.links if links is None else links)  # fmt: skip

    def chain_text(self, key: str, statuses: dict[str, cc.Status] | None = None,
                   words: dict | None = None, you: str = "set by you",
                   check: str = "its own check") -> list[str]:  # fmt: skip
        return cc.chain_text(statuses or self.statuses, key, self.labels, self.human, words,
                             you, check)  # fmt: skip


def human_claim_scope(view: HumanView) -> dict[str, str]:
    """Claim-scope human verdicts by claim key, carried (unconfirmed) ones included (RA3)."""
    out = {t: r["verdict"] for t, r in view.active.items() if "|" not in t}
    for t, (rec, _p) in view.carried.items():
        if "|" not in t:
            out.setdefault(t, rec["verdict"])
    return out


def cascade_links(links: list[dict]) -> list[cc.LinkIn]:
    """The links that cascade: active ones (automatic, or added and confirmed by a person);
    suggested and rejected links never do."""
    out = []
    for x in links:
        if x.get("status") != "active":
            continue
        if x.get("kind") not in (*cc.CASCADING, cc.BASIS):
            continue
        out.append(cc.LinkIn(x["dependent"], x["premise"], x["kind"], x.get("group"),
                             x.get("origin") == "human"))  # fmt: skip
    return out


def load_state(
    conn: sqlite3.Connection,
    paper: Path,
    *,
    rows: list[ClaimRow] | None = None,
    view: HumanView | None = None,
    links: list[dict] | None = None,
) -> CascadeState:
    from texclaim.deps import detect as dd
    from texclaim.deps import view as dv

    rows = rows if rows is not None else claim_rows(conn)
    view = view if view is not None else human_view(paper, rows)
    if links is None:
        links = dv.build(paper, rows, dd.load(conn)).links
    kinds = store.kind_map(paper)
    by_pk = {c.pk: c for c in rows}
    units: dict[str, list[cc.UnitIn]] = {c.key: [] for c in rows}
    self_units: dict[str, str] = {}
    contexts = context_rows(conn)
    seen: set[tuple[str, str]] = set()
    q = conn.execute(
        "SELECT c.claim_pk, c.bib_key, c.unit_key, c.attributed_span, res.verdict,"
        " res.citation_function FROM citations c"
        " JOIN current_results res ON res.unit_key = c.unit_key ORDER BY c.citation_pk"
    ).fetchall()
    for r in q:
        c = by_pk.get(r["claim_pk"])
        if c is None or (c.key, r["bib_key"]) in seen:
            continue
        seen.add((c.key, r["bib_key"]))
        rec = view.active.get(store.target(c.key, r["bib_key"]))
        verdict = rec["verdict"] if rec else r["verdict"]
        ctx: tuple[cc.ContextResult, ...] = ()
        if r["bib_key"] == cc.SELF:
            self_units.setdefault(c.key, r["unit_key"])
            ctx = tuple(
                cc.ContextResult(h, {p: e["value"] for p, e in
                                     json.loads(row["context_json"]).items()}, row["verdict"])
                for h, row in sorted(contexts.get(r["unit_key"], {}).items())
                if row["context_claim"] == c.key
            )  # fmt: skip
        units[c.key].append(cc.UnitIn(
            r["bib_key"], verdict, rec is not None, r["citation_function"],
            covers(r["attributed_span"], c.text), ctx,
        ))  # fmt: skip
    claims = [cc.ClaimIn(c.key, "", c.text, kinds.get(c.key)) for c in rows]
    lab = labels(rows)
    claims = [cc.ClaimIn(c.key, lab[c.key], c.text, c.kind) for c in claims]
    st = CascadeState(
        rows, claims, units, human_claim_scope(view), cascade_links(links), kinds, self_units,
        contexts, lab, {c.key: c.text for c in rows},
    )  # fmt: skip
    st.statuses = st.compute()
    return st


def offers(state: CascadeState, *, person_only: bool = False) -> list[str]:
    """Claims whose @self unit is offered for a re-check (R14), premises first."""
    keys = [k for k, st in state.statuses.items() if st.recheck and (st.person or not person_only)]
    return topo_order(keys, state.links)


def topo_order(keys: list[str], links: list[cc.LinkIn]) -> list[str]:
    """`keys` with premises before the claims that rest on them (cycles keep reading order)."""
    want = set(keys)
    prem: dict[str, set[str]] = {}
    for ln in links:
        if ln.dependent in want and ln.premise in want:
            prem.setdefault(ln.dependent, set()).add(ln.premise)
    out: list[str] = []
    done: set[str] = set()
    pending = sorted(want)
    while pending:
        ready = [k for k in pending if not (prem.get(k, set()) - done - {k})]
        if not ready:  # a cycle: take the rest in key order
            ready = pending[:1]
        for k in ready:
            out.append(k)
            done.add(k)
        pending = [k for k in pending if k not in done]
    return out
