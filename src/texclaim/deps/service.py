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
ACTIONS = ("add", "confirm", "reject", "clear", "kind", "reverse")
AGENT_NAMES = {"claude": "Claude", "codex": "Codex", "pi": "pi", "agy": "Antigravity"}
SECONDS_PER_REQUEST = 30  # a request of 8 links to an agent CLI (evals/deps/RESULTS.md)


class LinkError(ValueError):
    pass


def _human_pairs(folder: Path | None) -> set[tuple[str, str]]:
    """Pairs a person decided (added, confirmed, rejected). A kind set on a suggested link is
    not a decision: the checks still look at it."""
    if folder is None:
        return set()
    return {(r["dependent"], r["premise"]) for r in store.load_links(folder).values()
            if r.get("status") != "kind"}  # fmt: skip


def hold_automatic(links: list, auto_cascade: str) -> int:
    """With `dependencies.auto_cascade = confirmed` (the default), no automatic link passes
    verdicts on: one that would be active stays suggested, marked `held`, until a person confirms
    it. The held-out scoring (PLAN_LINKS L4, 2026-12-08) found about half of the automatically
    cascading links wrong. Returns how many links were held."""
    if auto_cascade != "confirmed":
        return 0
    n = 0
    for ln in links:
        if ln.status == "active":
            ln.status = "suggested"
            ln.detail["held"] = True
            n += 1
    return n


def measured(settings: Settings, verifier=None) -> bool:
    """Whether every model of the link checks is on the measured list: only then do the links
    the checks verify pass verdicts on (the gate evidence links use)."""

    plan = check_models(settings, verifier)
    dep = settings.dependencies
    return all(dd.trusted(m, "auto", dep.trusted_models) for _f, m in plan)


def check_models(settings: Settings, verifier=None) -> list[tuple[str, str]]:
    """(framing, model) of every check a link may get: the checks, then the tie-break."""
    from texclaim.deps import verify as dverify

    dep = settings.dependencies
    model = verify_model(settings, verifier)
    plan = dverify.check_plan(dep.verify_checks, model, dep.verify_models)
    tb = dverify.tiebreak_check(dep.verify_checks, model, dep.verify_models, dep.verify_tiebreak)
    return plan + ([tb] if tb else [])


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
    on_batch=None,
    stop=None,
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
    tb = dverify.tiebreak_check(dep.verify_checks, model, dep.verify_models, dep.verify_tiebreak)
    build = verifier is not None if allow_calls is None else allow_calls
    verifiers = _verifiers(plan + ([tb] if tb else []), verifier, settings, build=build)
    todo = dverify.candidates(links, _human_pairs(folder))
    estimate = 0.0
    if any(verifiers.values()):
        from texclaim.deps.explain import estimate_cost

        usd, _billing = estimate_cost(model, 900 + 350 * dep.verify_batch, 1)
        estimate = usd or 0.0
    results, stats = dverify.run_checks(
        [ln.pair for ln in todo], sents, plan, verifiers, cache, batch=dep.verify_batch,
        concurrency=settings.budget.concurrency, max_usd=max_usd, estimate=estimate,
        on_batch=on_batch, stop=stop, tiebreak=tb,
    )  # fmt: skip
    dverify.apply(todo, results, sents, stats, measured=measured(settings, verifier))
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
    on_batch=None,
    stop=None,
) -> dict:
    """Recompute the automatic links and store them in `claim_links`. Model links run when
    `dependencies.detect` is "llm", or "auto" with the checks on and a measured remote or
    subscription model (`texclaim.deps.llm.wanted`), or `llm=True`; without a verifier only
    cached answers are used. Then every automatic link is checked blind
    (`dependencies.verify`). Both stay within `max_usd`. Returns counts and the model calls
    made."""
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
    mstats: dict = {}
    from texclaim.deps import llm as dllm

    model = getattr(verifier, "model", None) or settings.model
    if llm or (llm is None and dllm.wanted(settings, model)):
        est = 0.0
        if verifier is not None:
            from texclaim.deps.explain import estimate_cost

            est = estimate_cost(model, 2500, 1)[0] or 0.0
        extra, calls, cost = dllm.model_links(
            sents, links, verifier, cache, model=model, setting=dep.evidence_links,
            max_usd=max_usd, estimate_usd=est, stats=mstats,
            concurrency=settings.budget.concurrency,
        )  # fmt: skip
        links = dd.merge(links + extra, sents)
    left = None if max_usd is None else max(0.0, max_usd - cost)
    links, vstats = verify_links(
        links, sents, folder, settings, verifier=verifier, cache=cache, max_usd=left,
        force=force_verify, allow_calls=allow_calls, on_batch=on_batch, stop=stop,
    )  # fmt: skip
    held = hold_automatic(links, dep.auto_cascade)
    dd.store(conn, links)
    out = {
        "links": len(links),
        "active": sum(ln.status == "active" for ln in links),
        "suggested": sum(ln.status == "suggested" for ln in links),
        "rejected": sum(ln.status == "rejected" for ln in links),
        "model_calls": calls + (vstats.calls if vstats else 0),
        "cost": cost + (vstats.cost if vstats else 0.0),
        "verify": None,
        "model_links_budget_exhausted": bool(mstats.get("budget_exhausted")),
        "held": held,
    }
    if vstats is not None:
        out["verify"] = {
            "links": vstats.links, "verified": vstats.verified, "rejected": vstats.rejected,
            "unsure": vstats.unsure, "calls": vstats.calls, "cached": vstats.cached,
            "unmeasured": vstats.unmeasured, "stopped": vstats.stopped,
            "tiebreaks": vstats.tiebreaks,
            "cost": vstats.cost, "budget_exhausted": vstats.budget_exhausted,
            "checks": settings.dependencies.verify_checks,
            "tiebreak": settings.dependencies.verify_tiebreak
            and settings.dependencies.verify_checks == 2,
            "model": verify_model(settings, verifier),
            "models": sorted({m for _f, m in check_models(settings, verifier) if m}),
        }  # fmt: skip
    return out


def check_estimate(conn: sqlite3.Connection, folder: Path | None, settings: Settings,
                   cache=None, force: bool = False) -> dict | None:  # fmt: skip
    """For `--dry-run` and "Check links": the link checks the links found by the last check
    would need, how many are cached, the model calls, an estimate of their cost and time, and
    whether the check model is measured. Also announced (PLAN_LINKS L3): `prompt_changed`, the
    links whose stored checks were asked with an older prompt version (they are checked again),
    `tiebreaks`, the tie-break checks the cached answers already call for, and `model_links`,
    the requests model links need (`detect = auto` or llm). `calls` counts both;
    `check_calls` only the link checks. None when checks are off (unless
    `force`)."""
    from texclaim.deps import verify as dverify
    from texclaim.deps.explain import estimate_cost

    dep = settings.dependencies
    if not force and (dep.verify == "off" or dep.detect == "off"):
        return None
    model = verify_model(settings)
    plan = dverify.check_plan(dep.verify_checks, model, dep.verify_models)
    tb = dverify.tiebreak_check(dep.verify_checks, model, dep.verify_models, dep.verify_tiebreak)
    sents = dd.sentences(conn)
    stored = dd.load(conn)
    todo = dverify.candidates(stored, _human_pairs(folder))
    items = dverify.make_items([ln.pair for ln in todo], sents)
    # requests are batched per (framing, model), as `verify.run_checks` asks them
    per_check: dict[tuple[str, str], int] = {}
    cached = 0
    tiebreaks = 0

    def hit(it, framing: str, m: str):
        got = cache.get_links(dverify.cache_key(it, framing, m)) if cache is not None else None
        return got[0] if got else None

    for it in items:
        answers = []
        for framing, m in plan:
            ans = hit(it, framing, m)
            answers.append(None if ans is None else
                           dverify.relative(ans, dverify.order(it, framing)))  # fmt: skip
            if ans is not None:
                cached += 1
            else:
                per_check[(framing, m)] = per_check.get((framing, m), 0) + 1
        if tb and dverify.needs_tiebreak(answers):
            if hit(it, *tb) is None:
                tiebreaks += 1
                per_check[tb] = per_check.get(tb, 0) + 1
            else:
                cached += 1
    prompt_changed = sum(
        1 for ln in todo
        if (ln.detail.get("checks") or {}).get("items")
        and (ln.detail["checks"].get("prompt_version") or 2) != dverify.VERIFY_PROMPT_VERSION
    )  # fmt: skip
    mlinks = None
    from texclaim.deps import llm as dllm

    if dllm.wanted(settings, settings.model):
        mlinks = dllm.estimate(sents, stored, cache, settings.model)
    batch = max(1, dep.verify_batch)
    check_calls = sum((n + batch - 1) // batch for (_f, m), n in per_check.items()
                      if m and m != "demo")  # fmt: skip
    # the requests model links need run in the same job: counted in `calls`
    calls = check_calls + ((mlinks or {}).get("calls") or 0)
    tokens = calls * 900 + sum(per_check.values()) * 350
    usd, billing = estimate_cost(model, tokens, calls)
    rounds = (calls + max(1, settings.budget.concurrency) - 1) // max(
        1, settings.budget.concurrency
    )
    minutes = max(1, -(-rounds * SECONDS_PER_REQUEST // 60)) if calls else 0
    agent = None
    if model and model.startswith("cli:"):
        name = model[4:].split("/", 1)[0]
        agent = AGENT_NAMES.get(name, name)
    return {"links": len(items), "checks": len(items) * len(plan), "cached": cached,
            "calls": calls, "check_calls": check_calls, "input_tokens": tokens,
            "cost_usd": usd, "billing": billing,
            "model": model, "usable": bool(model) and model != "demo", "minutes": minutes,
            "agent": agent, "measured": measured(settings), "tiebreaks": tiebreaks,
            "tiebreak": tb is not None, "prompt_changed": prompt_changed,
            "prompt_version": dverify.VERIFY_PROMPT_VERSION, "model_links": mlinks,
            "models": sorted({m for _f, m in check_models(settings) if m})}  # fmt: skip


def with_checks(settings: Settings, model: str | None = None, checks: int | None = None,
                models: list[str] | None = None,
                tiebreak: bool | None = None) -> Settings:  # fmt: skip
    """The settings with another check model, number of checks per link, model per check
    (check 1, check 2, tie-break or check 3; "" = the check model) or tie-break rule."""
    upd: dict = {}
    if model:
        upd["verify_model"] = model
    if checks is not None:
        if not 1 <= checks <= 3:
            raise ConfigError("checks must be 1, 2 or 3")
        upd["verify_checks"] = checks
    if models is not None:
        if len(models) > 3:
            raise ConfigError("give at most three check models (check 1, check 2, tie-break)")
        upd["verify_models"] = [m.strip() for m in models]
    if tiebreak is not None:
        upd["verify_tiebreak"] = tiebreak
    if not upd:
        return settings
    dep = settings.dependencies.model_copy(update=upd)
    return settings.model_copy(update={"dependencies": dep})


def usable_check_model(settings: Settings) -> str:
    """The model of the link checks; ConfigError when there is none or it is the demo."""
    m = verify_model(settings)
    models = [x for _f, x in check_models(settings)]
    if not m and not all(models):
        raise ConfigError("no model configured to check links; set TEXCLAIM_MODEL or "
                          "dependencies.verify_model")  # fmt: skip
    if any(x == "demo" for x in models):
        raise ConfigError("the demo model cannot check links; choose a real model")
    return m or models[0]


def links_estimate(folder: Path, settings: Settings) -> dict:
    """What "Check links" would do now: links, requests, cost and time (no model calls)."""
    from texclaim import paths
    from texclaim.db.state_store import open_db
    from texclaim.sources.global_cache import GlobalCache

    if not paths.paper_db_path(folder).exists():
        raise ConfigError(f"no state in {folder}; run `texclaim check` first")
    conn = open_db(folder)
    cache = GlobalCache(paths.global_cache_dir(None))
    try:
        est = check_estimate(conn, folder, settings, cache, force=True) or {}
    finally:
        cache.close()
        conn.close()
    try:
        usable_check_model(settings)
        est["usable"] = True
    except ConfigError:
        est["usable"] = False
    return est


def detect(
    folder: Path,
    settings: Settings | None = None,
    *,
    llm: bool = False,
    verify: bool = False,
    model: str | None = None,
    checks: int | None = None,
    models: list[str] | None = None,
    tiebreak: bool | None = None,
    on_batch=None,
    stop=None,
    cache=None,
) -> dict:
    """`texclaim links detect` / `links verify` / "Check links": recompute the links of the last
    check, check them blind (`dependencies.verify`; `verify=True` runs the checks even when it is
    off) and rebuild the reports. With `llm`, also ask the model for links. Without a usable
    model the checks use only cached answers (`verify=True` then fails instead). `on_batch(done,
    total)` reports each request; `stop` ends the checks early (the rest stay suggested). `cache`
    replaces the global cache (an evaluation's answer bank, `texclaim.verifier.bank.BankLinks`;
    the caller closes it)."""
    from texclaim import paths
    from texclaim.config import load_settings
    from texclaim.db.state_store import open_db
    from texclaim.reporting.write import rebuild_reports
    from texclaim.sources.global_cache import GlobalCache

    if not paths.paper_db_path(folder).exists():
        raise ConfigError(f"no state in {folder}; run `texclaim check` first")
    settings = with_checks(settings or load_settings(folder), model, checks, models, tiebreak)
    dep = settings.dependencies
    want_verify = verify or dep.verify == "model"
    if verify:
        usable_check_model(settings)
    verifier = None
    from texclaim.deps import llm as dllm

    if (llm or dllm.wanted(settings, settings.model) or want_verify) and settings.model:
        from texclaim.check import make_verifier

        try:
            verifier = make_verifier(settings)
        except ConfigError:
            if llm:
                raise
    conn = open_db(folder)
    own = cache is None
    if own:
        cache = GlobalCache(paths.global_cache_dir(None))
    try:
        stats = refresh(conn, folder, settings, verifier=verifier, cache=cache,
                        llm=True if llm else None, force_verify=verify,
                        allow_calls=bool(llm or want_verify),
                        max_usd=settings.budget.max_llm_usd_per_run,
                        on_batch=on_batch, stop=stop)  # fmt: skip
    finally:
        if own:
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
    the link `dependent <- premise`; `kind` changes only the kind of an automatic link (a
    suggested link stays suggested); `reverse` rejects the link and adds `premise <- dependent`
    (for links the checks say run the other way). Selectors as for verdicts (K-..., L88,
    file.tex:88). Returns {link, previous, previous_all, warning} for Undo."""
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
    by = store.reviewer()
    now = datetime.now(UTC).isoformat(timespec="seconds")
    if action == "kind":
        if kind is None:
            raise LinkError("give the new kind")
        if current is None or current["origin"] == "human":
            raise LinkError(f"no automatic link {d.key} <- {p.key}; use confirm to change yours")
        rec = {"dependent": d.key, "premise": p.key, "status": "kind", "origin": "kind",
               "kind": kind, "ends": {"dependent": endpoint(d), "premise": endpoint(p)},
               "at": now}  # fmt: skip
        if group and kind == "derives":
            rec["group"] = str(group)[:40]
        if by:
            rec["by"] = by
        changes.append((pair, rec))
    elif action == "reverse":
        if current is None:
            raise LinkError(f"no link {d.key} <- {p.key} to reverse")
        items = [c for c in ((current.get("checks") or {}).get("items") or []) if c]
        kinds = [c["kind"] for c in items if c.get("direction") == "reverse" and c.get("kind")]
        from texclaim.deps.verify import weakest

        new_kind = kind or (weakest(kinds) if kinds else current.get("kind")) or "derives"
        if new_kind not in dd.KINDS:
            new_kind = "derives"
        ends_dp = {"dependent": endpoint(d), "premise": endpoint(p)}
        ends_pd = {"dependent": endpoint(p), "premise": endpoint(d)}
        rej = {"dependent": d.key, "premise": p.key, "status": "rejected", "origin": "confirmed",
               "kind": current.get("kind"), "ends": ends_dp, "at": now,
               "note": "reversed"}  # fmt: skip
        add = {"dependent": p.key, "premise": d.key, "status": "active", "origin": "added",
               "kind": new_kind, "ends": ends_pd, "at": now}  # fmt: skip
        if by:
            rej["by"] = add["by"] = by
        if closes_cycle([x for x in links if x["id"] != pair], p.key, d.key):
            warning = "this link closes a cycle of dependencies"
        changes += [(pair, rej), (store.pair(p.key, d.key), add)]
    elif action == "clear":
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
        if by:
            rec["by"] = by
        changes.append((pair, rec))
    prev = store.apply_link_change(folder, changes, action=f"link-{action}")
    rep = rebuild_reports(folder)
    target = changes[-1][0]
    link = next((x for x in (rep or {}).get("links", []) if x["id"] == target), None)
    previous = prev[-1] if action != "reverse" else prev[-2]
    return {"link": link, "previous": previous, "warning": warning, "target": target,
            "previous_all": [{"target": k, "previous": v}
                             for (k, _r), v in zip(changes, prev, strict=True)]}  # fmt: skip
