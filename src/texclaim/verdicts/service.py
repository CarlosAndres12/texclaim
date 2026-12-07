"""Setting verdicts and confirming re-anchored ones, shared by the CLI and the web app.

Every change rewrites the report files from state.db (no model calls), so the CLI, the web app
and downloads show the same thing.
"""

from __future__ import annotations

import re
from pathlib import Path

from texclaim import paths
from texclaim.config import ConfigError
from texclaim.db.state_store import open_db
from texclaim.verdicts import store
from texclaim.verdicts.view import ClaimRow, claim_rows, human_view

_LINE = re.compile(r"^[Ll](\d+)$")
_FILE_LINE = re.compile(r"^(.+):(\d+)$")


class SelectorError(ValueError):
    """No claim, or several claims, match a selector."""

    def __init__(self, message: str, candidates: list[ClaimRow] | None = None) -> None:
        super().__init__(message)
        self.candidates = candidates or []


def load_rows(folder: Path) -> list[ClaimRow]:
    if not paths.paper_db_path(folder).exists():
        raise ConfigError(f"no state in {folder}; run `texclaim check` first")
    conn = open_db(folder)
    try:
        return claim_rows(conn)
    finally:
        conn.close()


def select(rows: list[ClaimRow], selector: str) -> list[ClaimRow]:
    """Claims matching `K-...` (or a unique prefix), `L88` (any file) or `file.tex:88`."""
    sel = selector.strip()
    if sel.upper().startswith("K-"):
        exact = [c for c in rows if c.key == sel]
        return exact or [c for c in rows if c.key.lower().startswith(sel.lower())]
    m = _LINE.match(sel)
    if m:
        n = int(m.group(1))
        return [c for c in rows if c.line <= n <= max(c.line, c.line_end)]
    m = _FILE_LINE.match(sel)
    if m:
        f, n = m.group(1), int(m.group(2))
        return [
            c for c in rows
            if (c.file == f or c.file.endswith("/" + f)) and c.line <= n <= max(c.line, c.line_end)
        ]  # fmt: skip
    raise SelectorError(f"unknown selector {selector!r}: use K-..., L88 or file.tex:88")


def one(rows: list[ClaimRow], selector: str) -> ClaimRow:
    hits = select(rows, selector)
    if not hits:
        raise SelectorError(f"no claim matches {selector}")
    if len(hits) > 1:
        raise SelectorError(f"{selector} matches {len(hits)} claims; use a K-... key", hits)
    return hits[0]


def set_verdict(
    folder: Path,
    selector: str,
    label: str,
    *,
    source: str | None = None,
    note: str = "",
    evidence: str | dict | None = None,
) -> dict:
    """Set or clear a verdict and rebuild the reports. Returns {claim, target, previous, record}."""
    from texclaim.reporting.write import rebuild_reports

    claim = one(load_rows(folder), selector)
    if source is not None and source not in claim.bib_keys:
        raise SelectorError(
            f"{claim.key} does not cite {source} (it cites: {', '.join(claim.bib_keys) or '-'})"
        )
    evidence = with_document_sha(folder, evidence)
    prev, rec = store.set_verdict(
        folder, claim.info(), label, source=source, note=note, evidence=evidence
    )
    rebuild_reports(folder)
    return {"claim": claim.key, "target": store.target(claim.key, source), "previous": prev,
            "record": rec}  # fmt: skip


def with_document_sha(folder: Path, evidence: str | dict | None) -> str | dict | None:
    """Evidence naming a document of an attached folder records the file's SHA-256, so the
    verdict is flagged `evidence_changed` when that file changes (PLAN_V4 §3.1)."""
    ev = store.parse_evidence(evidence)
    if not ev or ev.get("sha"):
        return evidence
    try:
        from texclaim.config import load_settings
        from texclaim.corpus.service import open_library, with_recorded_folders

        settings = with_recorded_folders(folder, load_settings(folder))
        if not settings.corpus.folders:
            return evidence
        with open_library(folder, settings) as lib:
            got = lib.rows.get(ev["doc"])
            if got is not None:
                return {**ev, "sha": got[1]["file_sha256"]}
    except Exception:  # noqa: BLE001 - evidence is kept as given
        pass
    return evidence


def set_kind(folder: Path, selector: str, kind: str) -> dict:
    """Set or clear a claim's kind (R22 a) and rebuild the reports."""
    from texclaim.reporting.write import rebuild_reports

    claim = one(load_rows(folder), selector)
    prev, rec = store.set_kind(folder, claim.info(), kind)
    rebuild_reports(folder)
    return {"claim": claim.key, "previous": prev, "record": rec}


def placements(folder: Path) -> list[dict]:
    view = human_view(folder, load_rows(folder))
    return [p.to_json() for p in view.placements]


def resolve(folder: Path, target: str, action: str, claim_key: str | None = None) -> dict:
    """Confirm a carried verdict, attach an orphan or suggestion to a claim, or delete it."""
    from texclaim.reporting.write import rebuild_reports

    if action not in ("confirm", "attach", "delete"):
        raise SelectorError("action must be confirm, attach or delete")
    rows = load_rows(folder)
    view = human_view(folder, rows)
    p = next((p for p in view.placements if p.target == target), None)
    if p is None:
        raise SelectorError(f"{target} has no verdict waiting to be placed")
    rec = p.record
    changes: list[tuple[str, dict | None]] = [(target, None)]
    new_target = None
    if action != "delete":
        key = claim_key if action == "attach" else p.candidate
        if not key:
            raise SelectorError("attach needs the claim (K-...) to attach the verdict to")
        claim = one(rows, key)
        src = rec.get("source") if rec.get("scope") == "source" else None
        if src and src not in claim.bib_keys:
            raise SelectorError(f"{claim.key} does not cite {src}")
        new = {**rec, **{k: v for k, v in claim.info().items() if k != "keys"}}
        new["claim"] = claim.key
        new["moved_from"] = rec.get("claim")
        new.pop("key", None)
        new_target = store.target(claim.key, src)
        changes.append((new_target, new))
    store.apply_change(folder, changes, action=action)
    rebuild_reports(folder)
    return {"target": target, "action": action, "new_target": new_target}
