"""Re-checks driven by the cascade (PLAN_V4 §5 R14, R22 b).

- **Cascaded re-checks (R14)**: a claim whose premises changed has its `@self` unit re-checked
  with a PREMISE STATUS block (its context); the result is stored under the context's hash and
  never replaces the plain result. One pass in topological order: premises first, each claim once
  with its final context.
- **Edited premises (R22 b)**: when a statement's text changes, every statement that rested on it
  (directly or through a chain, over the links of the previous check) has its `@self` unit
  checked again in the same run, whatever `cascade.recheck` says.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from texclaim.deps import cascade as cc
from texclaim.deps import state as ds
from texclaim.models import Unit


@dataclass
class Before:
    """The claims and links of the previous check, read before the manuscript is parsed again."""

    claims: dict[str, dict]  # key -> text, file, line, prev, next, copies
    links: list[tuple[str, str]]  # (dependent, premise) over active links of every kind


def snapshot(folder: Path) -> Before | None:
    from texclaim import paths
    from texclaim.db.state_store import open_db
    from texclaim.deps import detect as dd
    from texclaim.verdicts import store
    from texclaim.verdicts.view import claim_rows

    if not paths.paper_db_path(folder).exists():
        return None
    conn = open_db(folder)
    try:
        rows = claim_rows(conn)
        if not rows or not all(c.key for c in rows):
            return None
        links = [(ln.dependent, ln.premise) for ln in dd.load(conn) if ln.status == "active"]
    finally:
        conn.close()
    links += [(r["dependent"], r["premise"]) for r in store.load_links(folder).values()
              if r.get("status") == "active"]  # fmt: skip
    claims = {c.key: {"text": c.text, "file": c.file, "line": c.line, "prev": c.prev,
                      "next": c.next, "copies": c.copies} for c in rows}  # fmt: skip
    return Before(claims, links)


def edited(before: Before, conn: sqlite3.Connection) -> dict[str, str]:
    """Old key -> new key of statements whose text changed (cosmetic edits included)."""
    from texclaim.verdicts.anchor import Candidate, reanchor
    from texclaim.verdicts.view import claim_rows

    rows = claim_rows(conn)
    present = {c.key for c in rows}
    gone = {k: v for k, v in before.claims.items() if k not in present}
    if not gone:
        return {}
    records = {k: {"claim": k, "scope": "claim", "verdict": "SUPPORTED", **v}
               for k, v in gone.items()}  # fmt: skip
    cands = [Candidate(c.key, c.text, c.file, c.line, i, c.prev, c.next, c.bib_keys)
             for i, c in enumerate(rows) if c.key not in before.claims]  # fmt: skip
    placements, _ = reanchor(records, cands)
    return {p.target: p.candidate for p in placements
            if p.candidate and p.status in ("carried", "suggested")}  # fmt: skip


def dependents_of_edits(before: Before, conn: sqlite3.Connection) -> tuple[set[str], int]:
    """New keys of the statements that rested, directly or through a chain, on an edited one;
    and how many statements were edited."""
    moved = edited(before, conn)
    if not moved:
        return set(), 0
    users: dict[str, set[str]] = {}
    for d, p in before.links:
        users.setdefault(p, set()).add(d)
    out: set[str] = set()
    stack = list(moved)
    seen = set(stack)
    while stack:
        k = stack.pop()
        for d in users.get(k, ()):
            if d in seen:
                continue
            seen.add(d)
            out.add(moved.get(d, d))
            stack.append(d)
    present = {r[0] for r in conn.execute("SELECT claim_key FROM claims")}
    return {k for k in out if k in present and k not in moved.values()}, len(moved)


def plan_round(
    conn: sqlite3.Connection,
    folder: Path,
    units: list[Unit],
    *,
    person_only: bool,
    done: set[str],
) -> list[Unit]:
    """The next round of cascaded re-checks: offered claims none of whose premises is still
    waiting, each `@self` unit with its PREMISE STATUS block (recorded in unit_context)."""
    by_claim: dict[str, Unit] = {}
    for u in units:
        if u.bib_key == cc.SELF:
            for k in u.claim_keys:
                by_claim.setdefault(k, u)
    state = ds.load_state(conn, folder)
    keys = [k for k in ds.offers(state, person_only=person_only)
            if k not in done and k in by_claim]  # fmt: skip
    if not keys:
        return []
    pending = set(keys)
    prem: dict[str, set[str]] = {}
    for ln in state.links:
        prem.setdefault(ln.dependent, set()).add(ln.premise)

    def waits(k: str) -> bool:
        stack, seen = list(prem.get(k, ())), {k}
        while stack:
            p = stack.pop()
            if p in seen:
                continue
            seen.add(p)
            if p in pending:
                return True
            stack.extend(prem.get(p, ()))
        return False

    ready = [k for k in keys if not waits(k)] or keys[:1]  # a cycle: one at a time
    out = []
    for k in ready:
        st = state.statuses[k]
        block = cc.render_context(st.context, state.texts)
        u = by_claim[k]
        conn.execute(
            "INSERT OR REPLACE INTO unit_context VALUES (?,?,?,?,?)",
            (u.unit_key, st.context_hash, k, json.dumps(st.context, sort_keys=True), block),
        )
        out.append(replace(u, claim_keys=[k], context_block=block, context_hash=st.context_hash))
    return out


def offer_counts(conn: sqlite3.Connection, folder: Path) -> tuple[int, int]:
    """(offered re-checks, of which caused by a person)."""
    state = ds.load_state(conn, folder)
    keys = ds.offers(state)
    return len(keys), sum(1 for k in keys if state.statuses[k].person)
