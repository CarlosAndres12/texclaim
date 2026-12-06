"""The author's review of each finding: open, accepted, dismissed or fixed, with a note.

Kept in `<paper>/.texclaim/review.json`, keyed like suppressions by (claim_hash, bib_key), so a
decision survives re-runs while the claim text is unchanged and lapses when the claim is rewritten.
Dismissing a finding also suppresses it (reason: the note), so `--fail-on` and the reports agree
with the review.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from texclaim import paths
from texclaim.reporting import suppressions as sup

STATUSES = ("open", "accepted", "dismissed", "fixed")
DISMISSED_REASON = "dismissed in review"


def _path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / "review.json"


def _key(claim_hash: str, bib_key: str) -> str:
    return f"{claim_hash}|{bib_key}"


def load(paper: Path) -> dict[str, dict]:
    p = _path(paper)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("items", {})
    except (OSError, ValueError):
        return {}


def get(items: dict[str, dict], claim_hash: str | None, bib_key: str | None) -> dict | None:
    if not claim_hash or not bib_key:
        return None
    return items.get(_key(claim_hash, bib_key))


def set_status(
    paper: Path, claim_hash: str, bib_key: str, status: str, note: str = ""
) -> dict | None:
    """Record a decision; `open` with no note forgets it. Returns the stored record."""
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    items = load(paper)
    k = _key(claim_hash, bib_key)
    note = note.strip()
    rec = None
    if status == "open" and not note:
        items.pop(k, None)
    else:
        rec = {"status": status, "note": note, "updated": datetime.now(UTC).isoformat()}
        items[k] = rec
    p = _path(paper)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"items": items}, indent=2, ensure_ascii=False), encoding="utf-8")
    # dismissing is a suppression; anything else lifts the one the review made
    if status == "dismissed":
        sup.add(paper, note or DISMISSED_REASON, claim_hash=claim_hash, bib_key=bib_key)
    else:
        current = sup.file_reason(sup.load(paper), claim_hash, bib_key)
        if current is not None:
            sup.remove(paper, claim_hash=claim_hash, bib_key=bib_key)
    return rec


def apply(report: dict, paper: Path) -> dict:
    """Attach the review to each unit of a report (in place) and bring `suppressed` up to date
    with the suppressions file, which a review may have changed since the report was written.
    Suppressions from `% texclaim: ignore[...]` comments in the manuscript are left alone."""
    items = load(paper)
    current = sup.load(paper)
    seen: set[int] = set()
    for u in report.get("units", []) + report.get("findings", []):
        if u.get("kind", "unit") != "unit" or id(u) in seen:
            continue
        seen.add(id(u))
        ch, bk = u.get("claim_hash"), u.get("bib_key")
        u["review"] = get(items, ch, bk)
        if not ch or not bk or u.get("suppression_source") == "pragma":
            continue
        reason = sup.file_reason(current, ch, bk)
        u["suppressed"] = reason is not None
        u["suppression_reason"] = reason
        u["suppression_source"] = "file" if reason is not None else None
    return report


# ---- what changed since the previous check -----------------------------------------------------
def _flagged(rep: dict) -> dict[str, dict]:
    return {
        _key(f["claim_hash"], f["bib_key"]): f
        for f in rep.get("findings", [])
        if f.get("kind") == "unit" and f.get("claim_hash") and not f.get("suppressed")
    }


def changes(previous: dict | None, current: dict) -> dict | None:
    """New, still-open and resolved findings between two reports (None without a comparable
    previous report: the first check, or one written by a texclaim without claim hashes)."""
    if not previous or not previous.get("units"):
        return None
    if not all(u.get("claim_hash") for u in previous["units"]):
        return None
    before, now = _flagged(previous), _flagged(current)
    units = {_key(u["claim_hash"], u["bib_key"]): u for u in current.get("units", [])}
    resolved = []
    for k, u in before.items():
        if k in now:
            continue
        after = units.get(k)
        resolved.append({
            "claim_text": u.get("claim_text"), "bib_key": u.get("bib_key"),
            "file": u.get("file"), "line": u.get("line"), "verdict_before": u.get("verdict"),
            "verdict_now": after["verdict"] if after else None,
            "how": "verdict" if after else "rewritten",
        })  # fmt: skip
    run = previous.get("run") or {}
    return {
        "previous_run": run.get("run_id"),
        "previous_finished": run.get("finished_at"),
        "new": [f["id"] for k, f in now.items() if k not in before],
        "persisting": [f["id"] for k, f in now.items() if k in before],
        "resolved": resolved,
    }
