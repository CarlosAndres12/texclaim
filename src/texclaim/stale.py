"""Is the report out of date? (PLAN_V4 §15.1 stale marker.)

Compares the manuscript and `.bib` files recorded by the last check with the files on disk. Only
when one changed is the manuscript parsed again (no network, no model) to count the statements
that are new or rewritten since the report. Nothing is written to state.db.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from texclaim import paths

log = logging.getLogger(__name__)


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def changed_files(folder: Path) -> list[str]:
    """Files recorded by the last check whose content differs now (or that are gone)."""
    from texclaim.db.state_store import open_db

    if not paths.paper_db_path(folder).exists():
        return []
    conn = open_db(folder)
    try:
        rows = conn.execute("SELECT path, sha256 FROM source_files").fetchall()
    finally:
        conn.close()
    out = []
    state = paths.paper_state_dir(folder)
    for r in rows:
        p = folder / r["path"]
        if not p.exists() and (state / r["path"]).exists():
            p = state / r["path"]
        if _digest(p) != r["sha256"]:
            out.append(r["path"])
    return sorted(out)


def stale(folder: Path, settings=None) -> dict:
    """{"files_changed": [...], "claims_changed": n, "claims_removed": n}. `claims_changed`
    counts statements whose text is new or rewritten since the last check."""
    folder = folder.resolve()
    files = changed_files(folder)
    out = {"files_changed": files, "claims_changed": 0, "claims_removed": 0}
    if not files:
        return out
    try:
        from texclaim import formats
        from texclaim.config import load_settings
        from texclaim.db.state_store import open_db
        from texclaim.parser import parse_manuscript
        from texclaim.verdicts.keys import assign_keys

        settings = settings or load_settings(folder)
        fmt = formats.prepare(folder, settings.main)
        parsed = parse_manuscript(folder, fmt.main, settings.extra_cite_commands, internal=True)
        formats.remap(fmt, parsed)
        assign_keys(parsed.claims)
        now = {c.claim_key for c in parsed.claims}
        conn = open_db(folder)
        try:
            before = {r[0] for r in conn.execute("SELECT claim_key FROM claims") if r[0]}
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - a hint only; a check reports parse errors
        log.debug("stale check failed: %s", e)
        return out
    out["claims_changed"] = len(now - before)
    out["claims_removed"] = len(before - now)
    return out
