"""Detecting links and recording the person's link edits, shared by the CLI, the web app and the
check pipeline. Every edit rewrites the report files from state.db without model calls."""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from texclaim.config import ConfigError, Settings
from texclaim.deps import detect as dd
from texclaim.deps.verify import Stats
from texclaim.deps.view import endpoint
from texclaim.verdicts import service as vs
from texclaim.verdicts import store

log = logging.getLogger(__name__)
ACTIONS = ("add", "confirm", "reject", "clear")


class LinkError(ValueError):
    pass


def _human_pairs(folder: Path | None) -> set[tuple[str, str]]:
    if folder is None:
        return set()
    return {(r["dependent"], r["premise"]) for r in store.load_links(folder).values()}


def _verifiers(plan, verifier, settings: Settings, build: bool) -> dict[str, object]:
    """A verifier with `ask` per model of the checks. The check's verifier is reused for its
    own model; other models are built only when model calls are allowed (`build`). `demo` and
    verifiers without `ask` give none: their links are not checked."""
    out: dict[str, object] = {}
    for _framing, model in plan:
        if model in out:
            continue
        v = None
        if model and model != "demo":
            if verifier is not None and getattr(verifier, "model", None) == model:
                v = verifier
            elif build:
                from texclaim.check import make_verifier

                try:
                    v = make_verifier(settings.model_copy(update={"model": model}))
                except Exception as e:  # noqa: BLE001 - no verifier: the links stay suggested
                    log.warning("link checks: cannot use %s: %s", model, e)
                    v = None
        out[model] = v if v is not None and hasattr(v, "ask") else None
    return out


def verify_model(settings: Settings, verifier=None) -> str | None:
    dep = settings.dependencies
    return dep.verify_model or getattr(verifier, "model", None) or settings.model


def verify_links(
    links: list[dd.Link],
    sents: list[dd.Sent],
    folder: Path | None,
    settings: Settings,
    *,
    verifier=None,
    cache=None,
    max_usd: float | None = None,
    force: bool = False,
    allow_calls: bool | None = None,
) -> tuple[list[dd.Link], Stats | None]:
    """Blind checks of the automatic links (`texclaim.deps.verify`). Off: the detectors'
    statuses stay. Without a usable model only cached checks count, so unchecked links are
    suggested."""
    from texclaim.deps import verify as dverify

    dep = settings.dependencies
    if dep.verify == "off" and not force:
        return links, None
    for ln in links:
        ln.detail.setdefault("detector", {"status": ln.status, "kind": ln.kind})
    model = verify_model(settings, verifier)
    plan = dverify.check_plan(dep.verify_checks, model, dep.verify_models)
    build = verifier is not None if allow_calls is None else allow_calls
    verifiers = _verifiers(plan, verifier, settings, build=build)
    todo = dverify.candidates(links, _human_pairs(folder))
    estimate = 0.0
    if any(verifiers.values()):
        from texclaim.deps.explain import estimate_cost

        usd, _billing = estimate_cost(model, 900 + 350 * dep.verify_batch, 1)
        estimate = usd or 0.0
    results, stats = dverify.run_checks(
        [ln.pair for ln in todo], sents, plan, verifiers, cache, batch=dep.verify_batch,
        concurrency=settings.budget.concurrency, max_usd=max_usd, estimate=estimate,
    )  # fmt: skip
    dverify.apply(todo, results, sents, stats)
    return links, stats


def refresh(
    conn: sqlite3.Connection,
    folder: Path | None,
    settings: Settings,
    *,
    verifier=None,
    cache=None,
    llm: bool | None = None,
    max_usd: float | None = None,
    force_verify: bool = False,
    allow_calls: bool | None = None,
) -> dict:
    """Recompute the automatic links and store them in `claim_links`. Model links run when
    `dependencies.detect` is "llm" (or `llm=True`); without a verifier only cached answers are
    used. Then every automatic link is checked blind (`dependencies.verify`), within `max_usd`.
    Returns counts and the model calls made."""
    dep = settings.dependencies
    empty = {"links": 0, "active": 0, "suggested": 0, "rejected": 0, "model_calls": 0,
             "cost": 0.0, "verify": None}  # fmt: skip
    if dep.detect == "off" and not llm:
        dd.store(conn, [])
        return empty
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
    left = None if max_usd is None else max(0.0, max_usd - cost)
    links, vstats = verify_links(
        links, sents, folder, settings, verifier=verifier, cache=cache, max_usd=left,
        force=force_verify, allow_calls=allow_calls,
    )  # fmt: skip
    dd.store(conn, links)
    out = {
        "links": len(links),
        "active": sum(ln.status == "active" for ln in links),
        "suggested": sum(ln.status == "suggested" for ln in links),
        "rejected": sum(ln.status == "rejected" for ln in links),
        "model_calls": calls + (vstats.calls if vstats else 0),
        "cost": cost + (vstats.cost if vstats else 0.0),
        "verify": None,
    }
    if vstats is not None:
        out["verify"] = {
            "links": vstats.links, "verified": vstats.verified, "rejected": vstats.rejected,
            "unsure": vstats.unsure, "calls": vstats.calls, "cached": vstats.cached,
            "cost": vstats.cost, "budget_exhausted": vstats.budget_exhausted,
            "checks": settings.dependencies.verify_checks,
            "model": verify_model(settings, verifier),
        }  # fmt: skip
    return out


def check_estimate(conn: sqlite3.Connection, folder: Path | None, settings: Settings,
                   cache=None) -> dict | None:  # fmt: skip
    """For `--dry-run`: the link checks the links found by the last check would need, how many
    are cached, the model calls and an estimate of their cost. None when checks are off."""
    from texclaim.deps import verify as dverify
    from texclaim.deps.explain import estimate_cost

    dep = settings.dependencies
    if dep.verify == "off" or dep.detect == "off":
        return None
    model = verify_model(settings)
    plan = dverify.check_plan(dep.verify_checks, model, dep.verify_models)
    sents = dd.sentences(conn)
    todo = dverify.candidates(dd.load(conn), _human_pairs(folder))
    items = dverify.make_items([ln.pair for ln in todo], sents)
    per_model: dict[str, int] = {}
    cached = 0
    for it in items:
        for framing, m in plan:
            hit = cache.get_links(dverify.cache_key(it, framing, m)) if cache is not None else None
            if hit:
                cached += 1
            else:
                per_model[m] = per_model.get(m, 0) + 1
    batch = max(1, dep.verify_batch)
    calls = sum((n + batch - 1) // batch for m, n in per_model.items() if m and m != "demo")
    tokens = calls * 900 + sum(per_model.values()) * 350
    usd, billing = estimate_cost(model, tokens, calls)
    return {"links": len(items), "checks": len(items) * len(plan), "cached": cached,
            "calls": calls, "input_tokens": tokens, "cost_usd": usd, "billing": billing,
            "model": model, "usable": bool(model) and model != "demo"}  # fmt: skip


def detect(
    folder: Path,
    settings: Settings | None = None,
    *,
    llm: bool = False,
    verify: bool = False,
    model: str | None = None,
    checks: int | None = None,
) -> dict:
    """`texclaim links detect` / `links verify`: recompute the links of the last check, check
    them blind (`dependencies.verify`; `verify=True` runs the checks even when it is off) and
    rebuild the reports. With `llm`, also ask the model for links. Without a usable model the
    checks use only cached answers (`verify=True` then fails instead)."""
    from texclaim import paths
    from texclaim.config import load_settings
    from texclaim.db.state_store import open_db
    from texclaim.reporting.write import rebuild_reports
    from texclaim.sources.global_cache import GlobalCache

    if not paths.paper_db_path(folder).exists():
        raise ConfigError(f"no state in {folder}; run `texclaim check` first")
    settings = settings or load_settings(folder)
    upd = {}
    if model:
        upd["verify_model"] = model
    if checks is not None:
        if not 1 <= checks <= 3:
            raise ConfigError("checks must be 1, 2 or 3")
        upd["verify_checks"] = checks
    if upd:
        dep = settings.dependencies.model_copy(update=upd)
        settings = settings.model_copy(update={"dependencies": dep})
    dep = settings.dependencies
    want_verify = verify or dep.verify == "model"
    if verify:
        m = verify_model(settings)
        if not m:
            raise ConfigError("no model configured to check links; set TEXCLAIM_MODEL or "
                              "dependencies.verify_model")  # fmt: skip
        if m == "demo" and not dep.verify_models:
            raise ConfigError("the demo model cannot check links; choose a real model")
    verifier = None
    if (llm or dep.detect == "llm" or want_verify) and settings.model:
        from texclaim.check import make_verifier

        try:
            verifier = make_verifier(settings)
        except ConfigError:
            if llm:
                raise
    conn = open_db(folder)
    cache = GlobalCache(paths.global_cache_dir(None))
    try:
        stats = refresh(conn, folder, settings, verifier=verifier, cache=cache,
                        llm=True if llm else None, force_verify=verify,
                        allow_calls=bool(llm or want_verify),
                        max_usd=settings.budget.max_llm_usd_per_run)  # fmt: skip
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
