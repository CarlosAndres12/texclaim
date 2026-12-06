"""Detecting links and recording the person's link edits, shared by the CLI, the web app and the
check pipeline. Every edit rewrites the report files from state.db without model calls."""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from texclaim.config import ConfigError, Settings
from texclaim.deps import detect as dd
from texclaim.deps.view import endpoint
from texclaim.verdicts import service as vs
from texclaim.verdicts import store

log = logging.getLogger(__name__)
ACTIONS = ("add", "confirm", "reject", "clear")


class LinkError(ValueError):
    pass


def refresh(
    conn: sqlite3.Connection,
    folder: Path | None,
    settings: Settings,
    *,
    verifier=None,
    cache=None,
    llm: bool | None = None,
) -> dict:
    """Recompute the automatic links and store them in `claim_links`. Model links run when
    `dependencies.detect` is "llm" (or `llm=True`); without a verifier only cached answers are
    used. Returns counts and the model calls made."""
    dep = settings.dependencies
    if dep.detect == "off" and not llm:
        dd.store(conn, [])
        return {"links": 0, "active": 0, "suggested": 0, "model_calls": 0, "cost": 0.0}
    sents = dd.sentences(conn)
    links = dd.detect(conn, folder, evidence_setting=dep.evidence_links,
                      extra_trusted=dep.trusted_models)  # fmt: skip
    calls, cost = 0, 0.0
    if llm or (llm is None and dep.detect == "llm"):
        from texclaim.deps.llm import model_links

        model = getattr(verifier, "model", None) or settings.model
        extra, calls, cost = model_links(
            sents, links, verifier, cache, model=model, setting=dep.evidence_links
        )
        links = dd.merge(links + extra, sents)
    dd.store(conn, links)
    return {
        "links": len(links),
        "active": sum(ln.status == "active" for ln in links),
        "suggested": sum(ln.status == "suggested" for ln in links),
        "model_calls": calls,
        "cost": cost,
    }


def detect(folder: Path, settings: Settings | None = None, *, llm: bool = False) -> dict:
    """`texclaim links detect`: recompute the links of the last check and rebuild the reports.
    With `llm`, ask the model for links (needs a configured model)."""
    from texclaim import paths
    from texclaim.config import load_settings
    from texclaim.db.state_store import open_db
    from texclaim.reporting.write import rebuild_reports
    from texclaim.sources.global_cache import GlobalCache

    if not paths.paper_db_path(folder).exists():
        raise ConfigError(f"no state in {folder}; run `texclaim check` first")
    settings = settings or load_settings(folder)
    verifier = None
    if llm or settings.dependencies.detect == "llm":
        from texclaim.check import make_verifier

        verifier = make_verifier(settings)
    conn = open_db(folder)
    cache = GlobalCache(paths.global_cache_dir(None))
    try:
        stats = refresh(conn, folder, settings, verifier=verifier, cache=cache,
                        llm=True if llm else None)  # fmt: skip
    finally:
        cache.close()
        conn.close()
    rebuild_reports(folder, settings)
    return stats


def _report_links(folder: Path) -> list[dict]:
    import json

    from texclaim.reporting.write import REPORT_JSON, rebuild_reports

    p = folder / REPORT_JSON
    rep = None
    if p.exists():
        try:
            rep = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rep = None
    if rep is None or "links" not in rep:
        rep = rebuild_reports(folder)
    if rep is None:
        raise ConfigError(f"no state in {folder}; run `texclaim check` first")
    return rep.get("links") or []


def list_links(folder: Path) -> list[dict]:
    return _report_links(folder)


def _active_graph(links: list[dict]) -> dict[str, set[str]]:
    g: dict[str, set[str]] = {}
    for x in links:
        if x["status"] == "active" and x["kind"] != "basis":
            g.setdefault(x["dependent"], set()).add(x["premise"])
    return g


def closes_cycle(links: list[dict], dependent: str, premise: str) -> bool:
    """Whether dependent <- premise closes a cycle: the premise already rests on the dependent."""
    g = _active_graph(links)
    stack, seen = [premise], set()
    while stack:
        x = stack.pop()
        if x == dependent:
            return True
        if x in seen:
            continue
        seen.add(x)
        stack.extend(g.get(x, ()))
    return False


def edit(
    folder: Path,
    action: str,
    dependent: str,
    premise: str,
    *,
    kind: str | None = None,
    group: str | None = None,
    note: str = "",
) -> dict:
    """Add, confirm (optionally with another kind or group), reject or clear (forget your edit)
    the link `dependent <- premise`. Selectors as for verdicts (K-..., L88, file.tex:88).
    Returns {link, previous, warning} for Undo."""
    from texclaim.reporting.write import rebuild_reports

    if action not in ACTIONS:
        raise LinkError(f"action must be one of {', '.join(ACTIONS)}")
    if kind is not None and kind not in dd.KINDS:
        raise LinkError(f"kind must be one of {', '.join(dd.KINDS)}")
    if group and (kind or "derives") != "derives":
        raise LinkError("only derives links take a group")
    rows = vs.load_rows(folder)
    d = vs.one(rows, dependent)
    p = vs.one(rows, premise)
    if d.key == p.key:
        raise LinkError("a claim cannot rest on itself")
    links = _report_links(folder)
    current = next((x for x in links if x["dependent"] == d.key and x["premise"] == p.key), None)
    if action == "confirm" and current is None and kind is None:
        raise LinkError(f"no link {d.key} <- {p.key} to confirm; add it with a kind")
    pair = store.pair(d.key, p.key)
    changes: list[tuple[str, dict | None]] = []
    if current and current.get("carried"):  # written under the new keys from now on
        changes.append((current["carried"]["from"], None))
    warning = None
    if action == "clear":
        changes.append((pair, None))
    else:
        rec = {
            "dependent": d.key, "premise": p.key,
            "status": "rejected" if action == "reject" else "active",
            "origin": "added" if action == "add" or current is None else "confirmed",
            "ends": {"dependent": endpoint(d), "premise": endpoint(p)},
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }  # fmt: skip
        if action != "reject":
            rec["kind"] = kind or (current or {}).get("kind") or "derives"
            g = group if group is not None else (current or {}).get("group")
            if g and rec["kind"] == "derives":
                rec["group"] = str(g)[:40]
            if current is None or current["status"] != "active" or current["dependent"] != d.key:
                if closes_cycle(links, d.key, p.key):
                    warning = "this link closes a cycle of dependencies"
        elif current is not None:
            rec["kind"] = current.get("kind")
        if note.strip():
            rec["note"] = note.strip()[:2000]
        by = store.reviewer()
        if by:
            rec["by"] = by
        changes.append((pair, rec))
    prev = store.apply_link_change(folder, changes, action=f"link-{action}")
    rep = rebuild_reports(folder)
    link = next((x for x in (rep or {}).get("links", []) if x["id"] == pair), None)
    return {"link": link, "previous": prev[-1], "warning": warning, "target": pair}
