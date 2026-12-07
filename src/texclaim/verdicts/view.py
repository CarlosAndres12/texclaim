"""Claims with their own, human and effective verdicts, for reports (PLAN_V4 §2, §3, rule R4).

Phase 23 has no cascade: a claim's effective verdict is its claim-scope human verdict when set,
else its own verdict O(c) from its unit verdicts (each unit: source-scope human verdict, else the
model's). A claim-scope verdict replaces the verdict of the claim's `@self`/`@corpus` units only;
cited-work units keep theirs.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.verdicts import store
from texclaim.verdicts.anchor import Candidate, Placement, reanchor
from texclaim.verdicts.keys import key_text

S, P, N, C, U = "SUPPORTED", "PARTIALLY_SUPPORTED", "NOT_FOUND", "CONTRADICTED", "UNCHECKABLE"
RANK = {C: 1, N: 2, P: 3, S: 4}
FLAGGED = {C, P, N}
SOURCES_DISAGREE = "SOURCES_DISAGREE"


def truth_unit(bib_key: str) -> bool:
    """Units that judge whether the statement is true (claim scope applies to them): the
    manuscript itself, a folder of documents, the reference document of `check --against`."""
    return bib_key in ("@self", "@doc") or bib_key.startswith("@corpus")


def own_verdict(verdicts: list[str]) -> tuple[str | None, str | None]:
    """R4: any C and any S -> P (sources disagree); else any C -> C; else S, P, N; only neutral
    units -> UNCHECKABLE; no unit at all -> None."""
    if not verdicts:
        return None, None
    ranked = {v for v in verdicts if v in RANK}
    if not ranked:
        return U, None
    if C in ranked and S in ranked:
        return P, SOURCES_DISAGREE
    if C in ranked:
        return C, None
    for v in (S, P, N):
        if v in ranked:
            return v, None
    return U, None  # pragma: no cover


def summary(rec: dict | None, carried: Placement | None = None) -> dict | None:
    """What a report shows of a stored verdict."""
    if not rec:
        return None
    out = {
        "verdict": rec["verdict"], "label": rec.get("label") or store.label_of(rec["verdict"]),
        "reason": rec.get("reason"), "scope": rec.get("scope", "claim"),
        "source": rec.get("source"), "note": rec.get("note"), "evidence": rec.get("evidence"),
        "by": rec.get("by"), "at": rec.get("at"), "carried": None,
    }  # fmt: skip
    if carried is not None:
        out["carried"] = {
            "from": rec.get("claim"),
            "old_text": rec.get("text") or "",
            "reason": carried.reason,
        }
    return out


@dataclass
class ClaimRow:
    pk: int
    key: str
    ordinal: int
    file: str
    line: int
    line_end: int
    section: str
    role: str
    origin: str
    unit_kind: str
    latex: str
    text: str
    bib_keys: list[str] = field(default_factory=list)
    prev: str = ""
    next: str = ""
    copies: int = 1

    def info(self) -> dict:
        """The fields a verdict record keeps about its claim."""
        return {
            "key": self.key, "text": self.text, "file": self.file, "line": self.line,
            "prev": self.prev, "next": self.next, "copies": self.copies, "keys": self.bib_keys,
        }  # fmt: skip


def claim_rows(conn: sqlite3.Connection) -> list[ClaimRow]:
    rows = conn.execute(
        "SELECT claim_pk, claim_key, ordinal, file_path, line_start, line_end, section_path,"
        " role, origin, unit_kind, raw_latex, text_norm FROM claims ORDER BY claim_pk"
    ).fetchall()
    keys: dict[int, list[str]] = {}
    for r in conn.execute("SELECT claim_pk, bib_key FROM citations ORDER BY citation_pk"):
        lst = keys.setdefault(r["claim_pk"], [])
        if r["bib_key"] not in lst:
            lst.append(r["bib_key"])
    out = [
        ClaimRow(
            r["claim_pk"],
            r["claim_key"],
            r["ordinal"],
            r["file_path"],
            r["line_start"],
            r["line_end"],
            r["section_path"] or "",
            r["role"] or "",
            r["origin"],
            r["unit_kind"],
            r["raw_latex"],
            key_text(r["text_norm"]),
            keys.get(r["claim_pk"], []),
        )  # fmt: skip
        for r in rows
    ]
    bases: dict[str, int] = {}
    for c in out:
        b = c.key.partition("#")[0]
        bases[b] = bases.get(b, 0) + 1
    for i, c in enumerate(out):
        if i and out[i - 1].file == c.file:
            c.prev = out[i - 1].text
        if i + 1 < len(out) and out[i + 1].file == c.file:
            c.next = out[i + 1].text
        c.copies = bases.get(c.key.partition("#")[0], 1)
    return out


@dataclass
class HumanView:
    active: dict[str, dict]  # targets that apply where they are
    carried: dict[str, tuple[dict, Placement]]  # new target -> (record, placement)
    placements: list[Placement]

    def for_unit(self, claim_key: str | None, bib_key: str) -> dict | None:
        """The human verdict that is a unit's verdict: source scope, or claim scope on a
        `@self`/`@corpus` unit. Carried (unconfirmed) verdicts never apply to units."""
        if not claim_key:
            return None
        rec = self.active.get(store.target(claim_key, bib_key))
        if rec is None and truth_unit(bib_key):
            rec = self.active.get(claim_key)
        return rec


def human_view(paper: Path, claims: list[ClaimRow]) -> HumanView:
    records = store.load(paper)
    if not records:
        return HumanView({}, {}, [])
    cands = [
        Candidate(c.key, c.text, c.file, c.line, i, c.prev, c.next, c.bib_keys)
        for i, c in enumerate(claims)
    ]
    placements, staying = reanchor(records, cands)
    active = {t: r for t, r in records.items() if t in staying}
    carried: dict[str, tuple[dict, Placement]] = {}
    for p in placements:
        if p.status == "carried" and p.candidate:
            src = p.record.get("source") if p.record.get("scope") == "source" else None
            carried[store.target(p.candidate, src)] = (p.record, p)
    return HumanView(active, carried, placements)


def apply_to_units(units: list[dict], view: HumanView) -> None:
    """effective_verdict, human_verdict and verdict_source on each report unit (in place)."""
    for u in units:
        rec = view.for_unit(u.get("claim_key"), u["bib_key"])
        u["human_verdict"] = summary(rec)
        u["effective_verdict"] = rec["verdict"] if rec else u["verdict"]
        u["verdict_source"] = "human" if rec else "model"


def build_claims(
    claims: list[ClaimRow], units_by_claim: dict[int, list[dict]], view: HumanView
) -> list[dict]:
    out = []
    for c in claims:
        units = units_by_claim.get(c.pk, [])
        verdicts = []
        sources: dict[str, dict] = {}
        for u in units:
            tgt = store.target(c.key, u["bib_key"])
            rec = view.active.get(tgt)
            car = view.carried.get(tgt)
            if rec is None and car is not None:
                rec = car[0]
            if rec is not None:
                sources[u["bib_key"]] = summary(rec, car[1] if car and rec is car[0] else None)
            verdicts.append(rec["verdict"] if rec else u["verdict"])
        own, own_reason = own_verdict(verdicts)
        rec, placement = view.active.get(c.key), None
        if rec is None and c.key in view.carried:
            rec, placement = view.carried[c.key]
        human = summary(rec, placement)
        effective = human["verdict"] if human else own
        out.append({
            "key": c.key, "ordinal": c.ordinal, "text": c.text, "claim_latex": c.latex,
            "file": c.file, "line": c.line, "line_end": c.line_end, "section": c.section,
            "role": c.role, "origin": c.origin, "unit_kind": c.unit_kind,
            "keys": [k for k in c.bib_keys], "units": [u["id"] for u in units],
            "own_verdict": own, "own_reason": own_reason, "human": human,
            "source_verdicts": sources, "effective_verdict": effective,
            "verdict_source": "human" if human else ("model" if own else None),
        })  # fmt: skip
    return out


def human_findings(claims: list[dict]) -> list[dict]:
    """Claim-level findings of kind `human`: a ranked human verdict that differs from the claim's
    own verdict, when the person says something is wrong or the checks said otherwise."""
    out = []
    for c in claims:
        h = c["human"]
        if not h or h["verdict"] not in RANK:
            continue
        own = c["own_verdict"]
        if h["verdict"] == own:
            continue
        if h["verdict"] not in FLAGGED and own not in RANK:
            continue  # "True" on a claim nothing checked is not a finding
        out.append({
            "kind": "human", "id": "H-" + c["key"].removeprefix("K-").replace("#", "-"),
            "claim_key": c["key"], "file": c["file"], "line": c["line"],
            "claim_latex": c["claim_latex"], "claim_text": c["text"], "verdict": h["verdict"],
            "own_verdict": own, "human": h, "suppressed": False, "claim_origin": c["origin"],
            "role": c["role"],
        })  # fmt: skip
    return out
