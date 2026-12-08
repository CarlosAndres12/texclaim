"""Links as reports show them: automatic links (`claim_links`) with the person's edits applied
(PLAN_V4 §4.3).

Human edits live in `.texclaim/verdicts.json` under `links`, one record per ordered pair: an
added or confirmed link (`status: active`, with its kind and group) or a rejected pair (`status:
rejected`), which hides the automatic link of that pair for good. Endpoints whose claim was
rewritten follow the verdict rules (RA6 = RA1-RA5): a cosmetic edit carries the endpoint to the
new claim (shown as carried until confirmed); anything else leaves the record unplaced
(`link_orphans`), and a link whose premise is gone gives its dependent the note
`premise_removed`.

A `kind` record (status `kind`) changes only the kind of an automatic link: its status stays
what the detectors and checks gave it (a suggested link stays suggested), its origin stays `auto`
and `human` is "kind".

Automatic links carry `checks` (the blind link checks, `texclaim.deps.verify`): their outcome
(verified, rejected, split, reversed, incomplete) and each check's direction, kind and reason. A
link the checks rejected has status `rejected` with origin `auto`; a person can still confirm it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from texclaim.deps.detect import Link
from texclaim.verdicts import store
from texclaim.verdicts.anchor import Candidate, reanchor
from texclaim.verdicts.view import ClaimRow

STATUS_ORDER = {"active": 0, "suggested": 1, "rejected": 2}


@dataclass
class LinkView:
    links: list[dict]
    orphans: list[dict]
    notes: dict[str, list[str]] = field(default_factory=dict)

    def for_claim(self, key: str) -> tuple[list[str], list[str]]:
        """(premises, dependents) of a claim over active and suggested links."""
        prem = [x["premise"] for x in self.links
                if x["dependent"] == key and x["status"] != "rejected"]  # fmt: skip
        dep = [x["dependent"] for x in self.links
               if x["premise"] == key and x["status"] != "rejected"]  # fmt: skip
        return prem, dep


def overstated(links: list[dict]) -> dict[str, list[str]]:
    """Dependent -> premises the blind checks say it rests on but claims more than they show
    (`checks.overstates_premise`, PLAN_LINKS L3). A note for the report and the link row only:
    it never changes a cap, a finding, a prompt or a unit key. Links a person rejected are left
    out."""
    out: dict[str, list[str]] = {}
    for x in links:
        ch = x.get("checks") or {}
        if x["status"] == "rejected" or ch.get("outcome") != "verified":
            continue
        if ch.get("overstates_premise"):
            out.setdefault(x["dependent"], []).append(x["premise"])
    return out


def endpoint(c: ClaimRow) -> dict:
    """What a human link record keeps about one end, for re-anchoring."""
    return {"text": c.text, "file": c.file, "line": c.line, "prev": c.prev, "next": c.next,
            "copies": c.copies}  # fmt: skip


def _placements(records: dict[str, dict], claims: list[ClaimRow]) -> dict[str, str | None]:
    """Old claim key -> current key (itself, or the claim a cosmetic edit carried it to), or
    None when it cannot be placed."""
    present = {c.key for c in claims}
    out: dict[str, str | None] = {}
    todo: dict[str, dict] = {}
    for rec in records.values():
        for end in ("dependent", "premise"):
            key = rec[end]
            if key in out or key in todo:
                continue
            info = (rec.get("ends") or {}).get(end) or {}
            if key in present and (info.get("copies") or 1) <= 1:
                out[key] = key
                continue
            todo[key] = {"claim": key, "scope": "claim", **info}
    if todo:
        cands = [Candidate(c.key, c.text, c.file, c.line, i, c.prev, c.next, c.bib_keys)
                 for i, c in enumerate(claims)]  # fmt: skip
        placements, staying = reanchor(todo, cands)
        for key in staying:
            out[key] = key
        for p in placements:
            out[p.target] = p.candidate if p.status == "carried" else None
    for key in todo:
        out.setdefault(key, key if key in present else None)
    return out


def _line(c: ClaimRow | None) -> dict:
    return {"file": c.file, "line": c.line, "text": c.text} if c else {}


def build(paper: Path, claims: list[ClaimRow], auto: list[Link]) -> LinkView:
    by_key = {c.key: c for c in claims}
    out: dict[tuple[str, str], dict] = {}
    for ln in auto:
        if ln.dependent not in by_key or ln.premise not in by_key:
            continue
        out[ln.pair] = {
            "dependent": ln.dependent, "premise": ln.premise, "kind": ln.kind,
            "status": ln.status, "origin": "auto", "method": ln.method, "group": ln.group,
            "detail": ln.detail, "detected": {"kind": ln.kind, "status": ln.status},
            "checks": ln.detail.get("checks"), "note": None, "by": None, "at": None,
            "carried": None,
        }  # fmt: skip
    records = store.load_links(paper)
    where = _placements(records, claims) if records else {}
    orphans: list[dict] = []
    notes: dict[str, list[str]] = {}
    for pair_key, rec in records.items():
        d, p = where.get(rec["dependent"]), where.get(rec["premise"])
        if d is None or p is None or d == p:
            if rec.get("status") == "active" and d is not None and p is None:
                notes.setdefault(d, []).append("premise_removed")
            orphans.append({"target": pair_key, "dependent": rec["dependent"],
                            "premise": rec["premise"], "status": rec.get("status"),
                            "kind": rec.get("kind"),
                            "dependent_placed": d, "premise_placed": p,
                            "ends": rec.get("ends") or {}})  # fmt: skip
            continue
        carried = None
        if (d, p) != (rec["dependent"], rec["premise"]):
            carried = {"from": pair_key}
        auto_link = out.get((d, p))
        if rec.get("status") == "kind":
            if auto_link is None:  # the automatic link is gone: nothing to re-kind
                continue
            x = auto_link
            kind = rec.get("kind") or x.get("kind") or "derives"
            out[(d, p)] = {**x, "kind": kind, "group": rec.get("group") if kind == "derives"
                           else None, "human": "kind", "by": rec.get("by"), "at": rec.get("at"),
                           "carried": carried}  # fmt: skip
            continue
        base = auto_link or {
            "dependent": d, "premise": p, "origin": "human", "method": "human", "detail": {},
            "detected": None, "checks": None,
        }  # fmt: skip
        if rec.get("status") == "rejected":
            if auto_link is None:
                base = {**base, "kind": rec.get("kind") or "derives", "group": None}
            base = {**base, "status": "rejected"}
        else:
            base = {**base, "kind": rec.get("kind") or base.get("kind") or "derives",
                    "group": rec.get("group"), "status": "active"}  # fmt: skip
        base.update({"origin": "human", "note": rec.get("note"), "by": rec.get("by"),
                     "at": rec.get("at"), "carried": carried,
                     "human": rec.get("origin") or "added"})  # fmt: skip
        out[(d, p)] = base
    links = []
    for (d, p), x in out.items():
        x["id"] = store.pair(d, p)
        x["dependent_at"] = _line(by_key.get(d))
        x["premise_at"] = _line(by_key.get(p))
        links.append(x)
    order = {c.key: i for i, c in enumerate(claims)}
    links.sort(key=lambda x: (order.get(x["dependent"], 0), order.get(x["premise"], 0)))
    return LinkView(links, orphans, notes)
