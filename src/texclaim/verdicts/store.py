"""Human verdicts: `<paper>/.texclaim/verdicts.json` (PLAN_V4 §3).

A verdict is set by a person on a claim (`claim` scope: "this statement holds") or on one of its
units (`source` scope: "this source does or does not support it"). Targets are `K-...` for claim
scope and `K-...|<bib key>` for source scope. The file survives `texclaim clean`, can be committed
(the `.texclaim/.gitignore` allows it) and is written atomically under a file lock. Every change is
appended to `verdicts.log.jsonl` (not committed), which is trimmed when it grows past a size cap.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from filelock import FileLock

from texclaim import paths

FILE = "verdicts.json"
LOG = "verdicts.log.jsonl"
LOG_MAX_BYTES = 512 * 1024
NOT_APPLICABLE = "NOT_APPLICABLE"

# label -> (stored verdict, reason); "clear" removes the verdict
LABELS: dict[str, tuple[str, str | None]] = {
    "true": ("SUPPORTED", None),
    "partly": ("PARTIALLY_SUPPORTED", None),
    "false": ("CONTRADICTED", None),
    "not-supported": ("NOT_FOUND", None),
    "cant-tell": ("UNCHECKABLE", None),
    "not-applicable": ("UNCHECKABLE", NOT_APPLICABLE),
}
CLEAR = "clear"
ALL_LABELS = (*LABELS, CLEAR)


class VerdictError(ValueError):
    pass


def label_of(verdict: str, reason: str | None = None) -> str:
    for label, (v, r) in LABELS.items():
        if v == verdict and r == reason:
            return label
    return "cant-tell" if verdict == "UNCHECKABLE" else verdict.lower()


def target(claim_key: str, source: str | None = None) -> str:
    return f"{claim_key}|{source}" if source else claim_key


def path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / FILE


def log_path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / LOG


def _lock(paper: Path) -> FileLock:
    d = paths.paper_state_dir(paper)
    d.mkdir(parents=True, exist_ok=True)
    return FileLock(str(d / (FILE + ".lock")), timeout=10)


def load(paper: Path) -> dict[str, dict]:
    """Every stored verdict by target. A damaged file reads as empty (and is never overwritten
    silently: `save` refuses to replace a file it could not read)."""
    p = path(paper)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = data.get("verdicts") if isinstance(data, dict) else None
    if not isinstance(items, dict):
        return {}
    return {str(k): v for k, v in items.items() if isinstance(v, dict) and v.get("verdict")}


def _readable(paper: Path) -> bool:
    p = path(paper)
    if not p.exists():
        return True
    try:
        json.loads(p.read_text(encoding="utf-8"))
        return True
    except (OSError, ValueError):
        return False


def _write(paper: Path, items: dict[str, dict]) -> None:
    from texclaim.init_project import ensure_gitignore

    ensure_gitignore(paper)
    p = path(paper)
    body = {"version": 1, "verdicts": dict(sorted(items.items()))}
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".verdicts.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(body, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _log(paper: Path, entry: dict) -> None:
    p = log_path(paper)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with p.open("a", encoding="utf-8") as f:
        f.write(line)
    if p.stat().st_size > LOG_MAX_BYTES:  # keep the newest half
        lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
        p.write_text("".join(lines[len(lines) // 2 :]), encoding="utf-8")


def parse_evidence(value: str | dict | None) -> dict | None:
    """`DOC#PAGE` (or a dict with doc/page/quote/type/date) -> {"doc", "page"?, ...}."""
    if not value:
        return None
    if isinstance(value, dict):
        out = {k: str(value[k])[:500] for k in ("doc", "page", "quote", "type", "date")
               if value.get(k)}  # fmt: skip
        return out or None
    doc, _, page = str(value).partition("#")
    out = {"doc": doc.strip()[:500]}
    if page.strip():
        out["page"] = page.strip()[:20]
    return out if out["doc"] else None


def reviewer() -> str | None:
    by = (os.environ.get("TEXCLAIM_REVIEWER") or "").strip()
    return by[:200] or None


def apply_change(
    paper: Path, changes: list[tuple[str, dict | None]], *, action: str = "set"
) -> list[dict | None]:
    """Set (record) or remove (None) several targets in one locked write. Returns the previous
    records, in order."""
    with _lock(paper):
        if not _readable(paper):
            raise VerdictError(f"{path(paper)} cannot be read; fix or remove it first")
        items = load(paper)
        before = []
        now = datetime.now(UTC).isoformat(timespec="seconds")
        for tgt, rec in changes:
            prev = items.get(tgt)
            before.append(prev)
            if rec is None:
                items.pop(tgt, None)
            else:
                items[tgt] = rec
            _log(paper, {
                "at": now, "by": reviewer(), "action": action, "target": tgt,
                "from": prev.get("label") if prev else None,
                "to": rec.get("label") if rec else None,
                "note": (rec or {}).get("note") or None,
            })  # fmt: skip
        _write(paper, items)
    return before


def make_record(
    *,
    claim: dict,
    label: str,
    source: str | None = None,
    note: str = "",
    evidence: str | dict | None = None,
) -> dict:
    """A verdict record for `claim` (a report claim: key, text, file, line, prev, next)."""
    if label not in LABELS:
        raise VerdictError(f"label must be one of {', '.join(ALL_LABELS)}")
    verdict, reason = LABELS[label]
    rec = {
        "claim": claim["key"],
        "scope": "source" if source else "claim",
        "verdict": verdict,
        "label": label,
        "text": claim.get("text") or "",
        "file": claim.get("file"),
        "line": claim.get("line"),
        "prev": claim.get("prev") or "",
        "next": claim.get("next") or "",
        "copies": claim.get("copies") or 1,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if source:
        rec["source"] = source
    if reason:
        rec["reason"] = reason
    if note.strip():
        rec["note"] = note.strip()[:2000]
    ev = parse_evidence(evidence)
    if ev:
        rec["evidence"] = ev
    by = reviewer()
    if by:
        rec["by"] = by
    return rec


def set_verdict(
    paper: Path,
    claim: dict,
    label: str,
    *,
    source: str | None = None,
    note: str = "",
    evidence: str | dict | None = None,
) -> tuple[dict | None, dict | None]:
    """Set or clear one verdict. Returns (previous record, new record)."""
    label = (label or "").strip().lower()
    if label not in ALL_LABELS:
        raise VerdictError(f"label must be one of {', '.join(ALL_LABELS)}")
    if source and source not in (claim.get("keys") or []):
        raise VerdictError(f"{claim['key']} does not cite {source}")
    tgt = target(claim["key"], source)
    rec = None
    if label != CLEAR:
        rec = make_record(claim=claim, label=label, source=source, note=note, evidence=evidence)
    (prev,) = apply_change(paper, [(tgt, rec)], action="clear" if rec is None else "set")
    return prev, rec
