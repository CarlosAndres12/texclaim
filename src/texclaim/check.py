"""The `check` pipeline: prepare, plan, verify, resume (PLAN §10)."""

from __future__ import annotations

import asyncio
import json
import signal
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import texclaim
from texclaim import paths
from texclaim.config import ConfigError, Settings
from texclaim.db.state_store import create_run, finish_run, open_db, run_lock
from texclaim.models import Unit
from texclaim.pipeline import Prepared, prepare
from texclaim.planner import is_deterministic, load_units
from texclaim.sources.global_cache import GlobalCache
from texclaim.verifier.engine import (
    CostBudget,
    QueueOutcome,
    no_vision_record,
    run_queue,
    store_result,
    write_deterministic,
)
from texclaim.verifier.llm_client import Verifier

FLAGGED = {"CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND"}
GRACE_SECONDS = 10


@dataclass
class CheckOptions:
    force: bool = False
    recheck: str | None = None  # flagged | stale-model | cascaded
    resume: bool = False
    only_files: list[str] = field(default_factory=list)
    only_keys: list[str] = field(default_factory=list)
    # reviewer-reply mode: (claim_hash, bib_key) pairs already checked in an earlier version
    since: set[tuple[str, str]] | None = None
    concurrency: int | None = None
    max_cost: float | None = None
    dry_run: bool = False
    report_language: str = "en"
    cache_dir: Path | None = None
    openalex_key: str | None = None
    on_stage: Callable[[str], None] | None = None
    on_result: Callable | None = None
    on_plan: Callable[[int, int], None] | None = None  # (queued, reused)
    # indexing of attached folders: (folder, texclaim.corpus.index.Progress)
    on_index: Callable | None = None
    on_sources: Callable[[int, int], None] | None = None  # (done, total) cited works located
    on_links: Callable[[int, int], None] | None = None  # (done, total) link-check requests


@dataclass
class CheckOutcome:
    run_id: str | None
    status: str
    prepared: Prepared
    units: list[Unit]
    queue: list[Unit]
    reused: int = 0
    queue_result: QueueOutcome = field(default_factory=QueueOutcome)
    notices: list[str] = field(default_factory=list)
    folder: Path | None = None

    @property
    def incomplete(self) -> bool:
        q = self.queue_result
        return bool(q.errors or q.budget_exhausted or q.interrupted)


def current_result(conn: sqlite3.Connection, unit_key: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM current_results WHERE unit_key=?", (unit_key,)).fetchone()


def is_flagged(r: sqlite3.Row) -> bool:
    return r["verdict"] in FLAGGED or bool(r["needs_review"])


def last_resumable(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM runs WHERE status IN ('interrupted','budget_exhausted') "
        "ORDER BY run_id DESC LIMIT 1"
    ).fetchone()


def _selector_matches(sel: dict, r: sqlite3.Row, model: str | None) -> bool:
    if sel.get("force"):
        return True
    if sel.get("recheck") == "flagged":
        return is_flagged(r)
    if sel.get("recheck") == "stale-model":
        return r["origin"] in ("llm", "table") and r["model"] != model
    return False


def plan(
    conn: sqlite3.Connection,
    units: list[Unit],
    *,
    selector: dict,
    epoch: str | None,
    model: str | None,
    only_files: list[str],
    only_keys: list[str],
    run_id: str | None,
    write: bool = True,
    human: Callable[[Unit], bool] | None = None,
    force_units: set[str] | None = None,
    vision: str | None = None,
    no_vision: str = "",
) -> tuple[list[Unit], int]:
    """The work list: units with no stored result, plus those the selector re-opens and
    `force_units` (statements resting on edited text, R22 b). Units whose verdict a person set
    are never sent to the model, not even with --force. Figure units are read by `vision` (the
    model that reads images); without one they get UNCHECKABLE / NO_VISION_MODEL (`no_vision`
    says why), which is replaced as soon as a vision model is available."""
    queue: list[Unit] = []
    reused = 0
    force_units = force_units or set()
    for u in units:
        if only_files and u.file_path not in only_files:
            continue
        if only_keys and u.bib_key not in only_keys:
            continue
        r = current_result(conn, u.unit_key)
        if human is not None and not is_deterministic(u) and human(u):
            reused += r is not None
            continue
        if is_deterministic(u):
            if r is None and write and run_id:
                write_deterministic(conn, run_id, u)
            elif r is not None:
                reused += 1
            continue
        m = vision if u.is_figure else model
        if u.is_figure and vision is None:
            if r is not None and (r["origin"] == "llm" or r["reason_code"] == "NO_VISION_MODEL"):
                reused += 1  # a check made with a vision model earlier stays valid
            elif write and run_id:
                store_result(conn, run_id, u.unit_key, no_vision_record(no_vision))
            continue
        if u.is_figure and r is not None and r["reason_code"] == "NO_VISION_MODEL":
            queue.append(u)  # a vision model is available now
        elif r is None or u.unit_key in force_units:
            queue.append(u)
        elif r["origin"] in ("llm", "table") and r["model"] == "demo" and m not in (None, "demo"):
            queue.append(u)  # demo verdicts are placeholders, never reused by a real model
        elif _selector_matches(selector, r, m) and (epoch is None or r["created_at"] < epoch):
            queue.append(u)
        else:
            reused += 1
    queue.sort(key=lambda u: (u.text_sha256 or "", u.order))
    return queue, reused


def against_units(units: list[Unit], profile: str, claim_types) -> tuple[list[Unit], int]:
    """Reference-document mode: one unit per statement, except the statement types that are not
    checked (opinions by default outside academic; a kind a person set always keeps its unit)."""
    from texclaim.profiles import checked_types, is_academic

    wanted = None if is_academic(profile) else checked_types(profile, claim_types)
    out = [u for u in units if u.origin != "against" or wanted is None or u.claim_kind
           or (u.claim_type or "fact") in wanted]  # fmt: skip
    return out, sum(1 for u in out if u.origin == "against")


def human_set(folder: Path) -> Callable[[Unit], bool] | None:
    """Whether a person settled this unit, for every claim that uses the unit: a verdict at source
    scope on (claim, key), or at claim scope on a `@self`/`@corpus` unit; or a kind that is not
    checked as a fact (assumption, opinion, forecast: R22 a) on a `@self`/`@corpus` unit."""
    from texclaim.deps.cascade import NEUTRAL_KINDS
    from texclaim.verdicts import store
    from texclaim.verdicts.view import truth_unit

    targets = set(store.load(folder))
    neutral = {k for k, v in store.kind_map(folder).items() if v in NEUTRAL_KINDS}
    if not targets and not neutral:
        return None

    def check(u: Unit) -> bool:
        if not u.claim_keys:
            return False
        return all(
            store.target(k, u.bib_key) in targets
            or (truth_unit(u.bib_key) and (k in targets or k in neutral))
            for k in u.claim_keys
        )

    return check


def _refresh_links(
    conn,
    folder: Path,
    settings: Settings,
    verifier,
    cache_dir,
    max_usd: float | None = None,
    on_batch=None,
) -> tuple[list[str], dict]:
    """Recompute the dependency links (free; model links only when asked for) and check them
    blind (`dependencies.verify`) within `max_usd`. A failure here never fails the check: the
    links are left as they were. Returns (notices, stats)."""
    import logging

    from texclaim.deps.service import refresh

    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    try:
        stats = refresh(conn, folder, settings, verifier=verifier, cache=cache, max_usd=max_usd,
                        on_batch=on_batch)  # fmt: skip
    except Exception as e:  # noqa: BLE001
        logging.getLogger(__name__).warning("dependency links: %s", e)
        return [f"dependency links were not updated: {type(e).__name__}"], {}
    finally:
        cache.close()
    notices = []
    v = stats.get("verify")
    if v and v["links"]:
        notices.append(
            f"link checks: {v['verified']} of {v['links']} automatic links verified by "
            f"{v['checks']} independent check(s), {v['rejected']} rejected, {v['unsure']} left "
            f"as suggestions; {v['calls']} model call(s), {v['cached']} cached"
        )
        if v.get("unmeasured"):
            notices.append(f"link checks: {v['unmeasured']} verified link(s) stay suggested "
                           f"because {v['model']} is not on the measured list; confirm them "
                           "to apply")  # fmt: skip
        if v["budget_exhausted"]:
            notices.append("link checks stopped at the maximum cost; the rest stay suggested")
    elif stats.get("model_calls"):
        notices.append(f"dependency links: {stats['model_calls']} model call(s) "
                       f"(${stats['cost']:.4f})")  # fmt: skip
    return notices, stats


def _link_check_notice(conn, folder: Path, settings: Settings, cache_dir) -> list[str]:
    """`--dry-run`: the blind link checks the last check's links would need."""
    from texclaim.deps.service import check_estimate

    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    try:
        e = check_estimate(conn, folder, settings, cache)
    finally:
        cache.close()
    if not e:
        return []
    out = []
    ml = e.get("model_links")
    if ml and ml["calls"]:  # detect = auto (the default) or llm
        out.append(f"model links: {ml['dependents'] - ml['cached']} of {ml['dependents']} "
                   f"statements to ask the model about ({ml['calls']} request(s), cached "
                   "afterwards; `dependencies.detect = free` turns them off)")  # fmt: skip
    if not e["links"]:
        return out
    if not e["usable"]:
        return out + [f"link checks: {e['links']} automatic links stay suggested (no model can "
                      "check them)"]  # fmt: skip
    if e.get("prompt_changed"):
        out.append(f"link checks: the check prompt changed (version {e['prompt_version']}); "
                   f"{e['prompt_changed']} link(s) checked before will be checked again, and a "
                   "link whose outcome changes re-checks the statements resting on it "
                   "(re-checks are automatic by default)")  # fmt: skip
    cost = (f"about ${e['cost_usd']:.4f}" if e["cost_usd"] is not None
            else "billed to your agent CLI's subscription" if e["billing"] == "subscription"
            else "local model" if e["billing"] == "local" else "cost unknown")  # fmt: skip
    tb = (f", {e['tiebreaks']} tie-break check(s) known to be needed"
          if e.get("tiebreaks") else "")  # fmt: skip
    return out + [f"link checks: about {e['links']} automatic links, {e['checks']} checks "
                  f"({e['cached']} cached{tb}), {e['check_calls']} model call(s), {cost}; counted "
                  "within the maximum cost of the run"]  # fmt: skip


def _cascade_phase(
    conn,
    folder,
    settings,
    verifier,
    opts,
    units,
    run_id,
    stop,
    handle_signals,
    notices,
    spent: float = 0.0,
) -> QueueOutcome:
    """R14: re-check the claims whose premises changed, premises first (`--recheck cascaded`
    runs every offer; `cascade.recheck = auto` runs those caused by a person)."""
    from texclaim.deps import recheck as rc

    total = QueueOutcome()
    run_all = opts.recheck == "cascaded"
    auto = settings.cascade.recheck == "auto"
    if not run_all and not auto:
        n, mine = rc.offer_counts(conn, folder)
        if n and (settings.cascade.recheck != "never" or n > mine):
            shown = n if settings.cascade.recheck != "never" else n - mine
            notices.append(
                f"cascade: {shown} statement(s) whose premises changed can be checked again; "
                "run `texclaim check --recheck cascaded`"
            )
        return total
    if verifier is None:
        return total
    cap = opts.max_cost if opts.max_cost is not None else settings.budget.max_llm_usd_per_run
    budget = CostBudget(None if cap is None else max(0.0, cap - spent))  # one cap for the run
    done: set[str] = set()
    cache = GlobalCache(paths.global_cache_dir(opts.cache_dir))
    try:
        for _ in range(1000):
            batch = rc.plan_round(conn, folder, units, person_only=not run_all, done=done)
            if not batch:
                break
            if opts.on_stage:
                opts.on_stage("re-check")
            res = asyncio.run(
                _verify_phase(batch, conn, verifier, settings, run_id, opts, budget,
                              stop or asyncio.Event(), cache, handle_signals)
            )  # fmt: skip
            done.update(k for u in batch for k in u.claim_keys)
            for f in ("verified", "errors", "llm_calls", "skipped"):
                setattr(total, f, getattr(total, f) + getattr(res, f))
            total.cost_usd += res.cost_usd
            if res.interrupted or res.budget_exhausted:
                total.interrupted |= res.interrupted
                total.budget_exhausted |= res.budget_exhausted
                break
    finally:
        cache.close()
    if done:
        notices.append(f"cascade: {len(done)} statement(s) checked again with their premises' "
                       "new status")  # fmt: skip
    return total


def make_vision_verifier(
    settings: Settings, verifier, api_key: str | None = None, cache_dir: Path | None = None
) -> tuple[Verifier | None, str | None, str]:
    """(verifier for figure units, its model, why there is none). The main verifier is reused
    when the vision model is the main model."""
    from texclaim.verifier import vision

    name, why = vision.resolve(settings, cache_dir)
    if name is None:
        return None, None, why
    if verifier is None or name == settings.model or name == getattr(verifier, "model", None):
        return verifier, name, ""
    try:
        return make_verifier(settings.model_copy(update={"model": name}), api_key), name, ""
    except ConfigError as e:
        return None, None, f"vision model {name}: {e}"


def make_verifier(settings: Settings, api_key: str | None = None) -> Verifier:
    from texclaim.config import require_model
    from texclaim.verifier.llm_client import LiteLLMVerifier

    model = require_model(settings)
    if model == "demo":
        from texclaim.verifier.demo import DemoVerifier

        return DemoVerifier()
    if model.startswith("cli:"):
        from texclaim.verifier.cli_agent import CliAgentVerifier
        from texclaim.verifier.llm_client import ProviderError

        try:
            return CliAgentVerifier(model)
        except (ValueError, ProviderError) as e:
            raise ConfigError(str(e)) from e
    return LiteLLMVerifier(model, api_key=api_key)


def install_signal_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> Callable:
    """First Ctrl+C or SIGTERM stops scheduling; the second exits at once."""

    def handler() -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()

    installed = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, handler)
            installed.append(sig)
        except (NotImplementedError, RuntimeError):
            pass

    def undo() -> None:
        for sig in installed:
            loop.remove_signal_handler(sig)

    return undo


async def _verify_phase(
    queue,
    conn,
    verifier,
    settings,
    run_id,
    opts,
    budget,
    stop,
    cache,
    handle_signals,
    vision=None,
) -> QueueOutcome:
    undo = install_signal_handlers(asyncio.get_running_loop(), stop) if handle_signals else None
    try:
        task = asyncio.create_task(
            run_queue(
                queue, conn, verifier, settings,
                run_id=run_id, budget=budget, concurrency=opts.concurrency or 1, stop=stop,
                report_language=opts.report_language, cache=cache, on_result=opts.on_result,
                vision=vision,
            )
        )  # fmt: skip
        stop_wait = asyncio.create_task(stop.wait())
        await asyncio.wait({task, stop_wait}, return_when=asyncio.FIRST_COMPLETED)
        if not task.done():  # interrupted: give in-flight calls a short grace period
            await asyncio.wait({task}, timeout=GRACE_SECONDS)
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                res = QueueOutcome(interrupted=True)
                return res
        stop_wait.cancel()
        return task.result()
    finally:
        if undo:
            undo()


def run_check(
    folder: Path,
    settings: Settings,
    verifier: Verifier | None,
    opts: CheckOptions,
    *,
    extractor=None,
    stop: asyncio.Event | None = None,
    handle_signals: bool = False,
) -> CheckOutcome:
    folder = folder.resolve()
    with run_lock(folder):
        return _run_check_locked(folder, settings, verifier, opts, extractor, stop, handle_signals)


def _run_check_locked(folder, settings, verifier, opts, extractor, stop, handle_signals):
    from texclaim.deps import recheck as rc

    prior = rc.snapshot(folder)
    privacy_notes: list[str] = []
    if settings.corpus.folders:  # who may read the folders (PLAN_V4 §6.8), before any work
        from texclaim.corpus.privacy import check as privacy_check

        privacy_notes = privacy_check(settings)
    prep = prepare(
        folder, settings, cache_dir=opts.cache_dir, openalex_key=opts.openalex_key,
        extractor=extractor, on_stage=opts.on_stage, on_index=opts.on_index, keep_library=True,
        on_sources=opts.on_sources,
    )  # fmt: skip
    conn = open_db(folder)
    notices: list[str] = privacy_notes + list(prep.notices)
    if getattr(prep.fmt, "kind", None) == "multi":  # phase 30
        names = [d.document for d in prep.fmt.docs]
        shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
        notices.insert(0, f"documents: {len(names)} documents checked as manuscripts ({shown}); "
                       "each statement is also checked against the best passages of the other "
                       "documents, never their full text")  # fmt: skip
    try:
        model = getattr(verifier, "model", None) or settings.model
        ctx = verifier.context_window() if hasattr(verifier, "context_window") else None
        units = load_units(conn, settings, ctx, paper=folder, profile=prep.profile)
        internal_stats = None
        if settings.internal.enabled or any(u.bib_key == "@corpus" for u in units):
            from texclaim.internal import select_units

            units, internal_stats = select_units(
                conn, units, settings.internal, None if opts.dry_run else verifier,
                profile=prep.profile, claim_types=settings.claim_types,
            )  # fmt: skip
            if internal_stats["candidates"]:
                notices.append(
                    f"internal checks: {internal_stats['kept']} of "
                    f"{internal_stats['candidates']} uncited statements selected for checking"
                )
        if prep.library is not None:
            notices.extend(_corpus_phase(conn, units, prep, settings, verifier, opts))
        if settings.against:
            units, n_against = against_units(units, prep.profile, settings.claim_types)
            if prep.reference:
                notices.append(
                    f"reference document: {prep.reference['name']}; {n_against} statement(s) "
                    "checked against it"
                )
        if ctx is not None and ctx - 4000 < settings.evidence.full_text_max_tokens:
            notices.append(
                f"model context window ({ctx} tokens) is smaller than full_text_max_tokens "
                f"+ 4000; the full-text budget was lowered for this run"
            )

        from texclaim.reporting.write import resolve_report_language

        opts.report_language = resolve_report_language(settings, [u.text_norm for u in units])
        selector = {"force": opts.force, "recheck": opts.recheck}
        epoch: str | None = None
        if opts.resume:
            prev = last_resumable(conn)
            if prev is None:
                raise ConfigError("no interrupted run to resume")
            saved = json.loads(prev["settings_json"]).get("selector", {})
            selector = {"force": saved.get("force", False), "recheck": saved.get("recheck")}
            epoch = prev["force_epoch"]
        elif opts.force or opts.recheck:
            epoch = datetime.now(UTC).isoformat()

        settings_json = json.dumps({**settings.public_dict(), "selector": selector})
        run_id = None if opts.dry_run else create_run(
            conn, settings_json, model, texclaim.__version__, epoch
        )  # fmt: skip
        if opts.since is not None:
            before = len(units)
            units = [u for u in units if (u.claim_hash, u.bib_key) not in opts.since]
            notices.append(
                f"since an earlier version: {len(units)} new or changed of {before} checks; "
                f"the {before - len(units)} unchanged ones were not checked again"
            )
        force: set[str] = set()
        if prior is not None:  # R22 b: statements resting on edited text are checked again
            deps, n_edited = rc.dependents_of_edits(prior, conn)
            force = {u.unit_key for u in units if u.bib_key == "@self"
                     and any(k in deps for k in u.claim_keys)}  # fmt: skip
            if force:
                notices.append(
                    f"{len(force)} statement(s) resting on {n_edited} edited statement(s) are "
                    "checked again with the new text"
                )
        vision_verifier, vision_name, no_vision = _vision(settings, verifier, units, opts)
        queue, reused = plan(
            conn, units, selector=selector, epoch=epoch, model=model,
            only_files=opts.only_files, only_keys=opts.only_keys, run_id=run_id,
            write=not opts.dry_run, human=human_set(folder), force_units=force,
            vision=vision_name, no_vision=no_vision,
        )  # fmt: skip
        notices.extend(_figure_notices(conn, units, queue, vision_name, no_vision))
        rekeyed = sum(1 for u in queue if u.legacy_key and current_result(conn, u.legacy_key))
        if rekeyed:
            notices.append(
                f"{rekeyed} internal check(s) from an earlier texclaim are checked once more: "
                "internal checks are now keyed by the sections and premises they use, so later "
                "edits re-check only the statements they touch"
            )
        stale = sum(
            1 for u in units
            if (r := current_result(conn, u.unit_key)) is not None
            and r["origin"] in ("llm", "table")
            and r["model"] != (vision_name if u.is_figure else model)
            and r["model"] != "demo"
        )  # fmt: skip
        if stale and selector.get("recheck") != "stale-model" and not selector.get("force"):
            notices.append(
                f"{stale} unit(s) were verified with another model and were kept; "
                "use --recheck stale-model to re-verify them"
            )
        outcome = CheckOutcome(
            run_id, "dry-run", prep, units, queue, reused, notices=notices, folder=folder
        )
        if opts.on_plan:
            opts.on_plan(len(queue), reused)
        if opts.dry_run:
            notices.extend(_link_check_notice(conn, folder, settings, opts.cache_dir))
            n, mine = rc.offer_counts(conn, folder)
            if n:
                runs = n if opts.recheck == "cascaded" else (
                    mine if settings.cascade.recheck == "auto" else 0)  # fmt: skip
                notices.append(
                    f"cascade: {n} statement(s) whose premises changed can be checked again "
                    f"({mine} after your verdicts or links); {runs} would run in this check"
                    + ("" if runs else "; add --recheck cascaded to run them")
                )
            return outcome

        qres = QueueOutcome()
        status = "completed"
        if opts.on_stage:
            opts.on_stage("verify")
        if queue:
            if verifier is None:
                raise ConfigError("no verifier configured")
            budget = CostBudget(
                opts.max_cost if opts.max_cost is not None else settings.budget.max_llm_usd_per_run
            )
            cache = GlobalCache(paths.global_cache_dir(opts.cache_dir))
            try:
                qres = asyncio.run(
                    _verify_phase(
                        queue, conn, verifier, settings, run_id, opts, budget,
                        stop or asyncio.Event(), cache, handle_signals, vision_verifier,
                    )
                )  # fmt: skip
            finally:
                cache.close()
            if qres.interrupted:
                status = "interrupted"
            elif qres.budget_exhausted:
                status = "budget_exhausted"
        if opts.on_stage:
            opts.on_stage("links")
        cap = opts.max_cost if opts.max_cost is not None else settings.budget.max_llm_usd_per_run
        link_notes, lstats = _refresh_links(
            conn, folder, settings, None if opts.dry_run else verifier, opts.cache_dir,
            None if cap is None else max(0.0, cap - qres.cost_usd), on_batch=opts.on_links,
        )  # fmt: skip
        notices.extend(link_notes)
        qres.llm_calls += lstats.get("model_calls", 0)
        qres.cost_usd += lstats.get("cost", 0.0)
        if status == "completed":
            cres = _cascade_phase(conn, folder, settings, verifier, opts, units, run_id, stop,
                                  handle_signals, notices, spent=qres.cost_usd)  # fmt: skip
            qres.verified += cres.verified
            qres.errors += cres.errors
            qres.llm_calls += cres.llm_calls
            qres.cost_usd += cres.cost_usd
            qres.skipped += cres.skipped
            if cres.interrupted:
                status, qres.interrupted = "interrupted", True
            elif cres.budget_exhausted:
                status, qres.budget_exhausted = "budget_exhausted", True
        finish_run(
            conn, run_id, status, qres.llm_calls, qres.cost_usd, prep.budget.openalex_spent
        )  # fmt: skip
        outcome.status, outcome.queue_result = status, qres
        return outcome
    finally:
        conn.close()
        if prep.library is not None:
            prep.library.close()
            prep.library = None


def _corpus_phase(conn, units, prep, settings, verifier, opts) -> list[str]:
    """Choose the folder passages of every `@corpus` unit (translated search terms when the
    folder is in another language) and say what the folders hold."""
    from texclaim.corpus import service as cs
    from texclaim.corpus.units import assign

    lib = prep.library
    notes = []
    folders = lib.has_folders
    cov = cs.coverage(lib)
    if cov["documents"]:
        n_ok = cov["documents"] - cov["unreadable_documents"]
        notes.append(
            f"folders: {n_ok} of {cov['documents']} documents read"
            + (
                f"; {cov['unreadable_documents']} could not be read (see Unreadable "
                "documents in the report)"
                if cov["unreadable_documents"]
                else ""
            )
        )
    if prep.corpus_matches is not None:
        m = prep.corpus_matches
        if m.matched:
            notes.append(f"folders: {len(m.matched)} cited source(s) read from the folders")
        if m.ties:
            keys = ", ".join(t["key"] for t in m.ties[:5])
            notes.append(
                f"folders: {len(m.ties)} cited source(s) match several documents "
                f"equally ({keys}); choose with `texclaim corpus match KEY DOCUMENT`"
            )
    if not any(u.bib_key == "@corpus" for u in units):
        return notes
    pages_only = not folders  # a multi-document project without folders of its own
    attributions = {r[0]: r[1] for r in conn.execute(
        "SELECT claim_key, attribution FROM claims WHERE attribution != ''")}  # fmt: skip
    cache = GlobalCache(paths.global_cache_dir(opts.cache_dir))
    try:
        st = assign(conn, units, lib, settings, verifier=None if opts.dry_run else verifier,
                    cache=cache, attributions=attributions)  # fmt: skip
    finally:
        cache.close()
    if not pages_only:
        notes.append(f"folders: {st['units']} uncited statement(s) checked against the folders"
                     + (f"; {st['empty']} have no passage there (not in the folder)"
                        if st["empty"] else ""))  # fmt: skip
    else:
        notes.append(f"documents: {st['units'] - st['empty']} statement(s) checked against "
                     "related passages of the other documents; "
                     f"{st['empty']} have no related passage there (no model call)")  # fmt: skip
    return notes


def _vision(settings: Settings, verifier, units: list[Unit], opts: CheckOptions):
    """The model that reads this run's figures. A llama.cpp server with LLAMACPP_VISION=auto is
    probed once (a tiny image) when figure checks are due; the answer is remembered."""
    from texclaim.verifier import vision
    from texclaim.verifier.local_server import is_llamacpp

    if not any(u.is_figure for u in units):
        return None, None, ""
    target = settings.vision_model or settings.model
    if (not opts.dry_run and target and is_llamacpp(target)
            and vision.supports_vision(target, opts.cache_dir) is None):  # fmt: skip
        asyncio.run(vision.probe(target, opts.cache_dir))
    v, name, why = make_vision_verifier(settings, verifier, None, opts.cache_dir)
    if opts.dry_run:
        return None, name, why
    return v, name, why


def _figure_notices(conn, units, queue, vision_name, why) -> list[str]:
    from texclaim.figures.service import figure_rows

    figs = [u for u in units if u.is_figure]
    if not figs:
        return []
    out = []
    failed = [r for r in figure_rows(conn) if r["used"] and r["status"] == "FIGURE_NOT_RENDERED"]
    if failed:
        shown = "; ".join(f"Figure {r['number'] or '?'}: {r['reason']}" for r in failed[:3])
        out.append(f"{len(failed)} figure(s) could not be rendered and their checks are "
                   f"UNCHECKABLE (FIGURE_NOT_RENDERED): {shown}")  # fmt: skip
    if vision_name is None:
        out.append(f"{len(figs)} figure check(s) are UNCHECKABLE (NO_VISION_MODEL): {why}")
    else:
        n = sum(1 for u in queue if u.is_figure)
        if n:
            out.append(f"{n} figure check(s) queued, read by {vision_name} "
                       "(about 1-2k input tokens per image)")  # fmt: skip
    return out
