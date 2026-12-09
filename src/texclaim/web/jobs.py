"""Background check runs for the web app, with an event log the browser follows over SSE."""

from __future__ import annotations

import asyncio
import threading
import time
import traceback
from dataclasses import dataclass, field

from texclaim.web.projects import Project, ProjectStore


class ThreadStop(asyncio.Event):
    """An asyncio.Event that another thread can set (polled; set() is not loop-bound)."""

    def __init__(self) -> None:
        super().__init__()
        self.flag = threading.Event()

    def is_set(self) -> bool:  # type: ignore[override]
        return self.flag.is_set()

    def set(self) -> None:  # type: ignore[override]
        self.flag.set()

    async def wait(self) -> bool:  # type: ignore[override]
        while not self.flag.is_set():
            await asyncio.sleep(0.2)
        return True


@dataclass
class Job:
    project_id: str
    kind: str = "check"
    state: str = "running"  # running | done | failed | cancelled
    events: list[dict] = field(default_factory=list)
    started: float = field(default_factory=time.time)
    stop: ThreadStop = field(default_factory=ThreadStop)
    total: int = 0
    done: int = 0
    cost: float = 0.0
    error: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def emit(self, type_: str, **data) -> None:
        with self.lock:
            self.events.append({"seq": len(self.events), "type": type_, "t": time.time(), **data})

    def snapshot(self) -> dict:
        return {
            "project_id": self.project_id, "kind": self.kind, "state": self.state,
            "total": self.total, "done": self.done, "cost": round(self.cost, 6),
            "error": self.error, "started": self.started, "events": len(self.events),
        }  # fmt: skip


class JobManager:
    def __init__(self, store: ProjectStore) -> None:
        self.store = store
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def current(self, pid: str) -> Job | None:
        return self.jobs.get(pid)

    def start(
        self,
        project: Project,
        *,
        force: bool = False,
        dry_run: bool = False,
        recheck: str | None = None,
        max_cost: float | None = None,
        kind: str = "check",
    ) -> Job:
        with self._lock:
            j = self.jobs.get(project.id)
            if j and j.state == "running":
                raise RuntimeError("a run is already in progress for this project")
            job = Job(project.id, kind=kind)
            self.jobs[project.id] = job
        t = threading.Thread(
            target=self._run, args=(project, job, force, dry_run, recheck, max_cost), daemon=True,
            name="texclaim-run",
        )  # fmt: skip
        t.start()
        return job

    def start_links(self, project: Project, *, model: str | None = None,
                    checks: int | None = None) -> Job:  # fmt: skip
        """ "Check links": the blind link checks as a background job (kind "links"), under the
        run lock, with a `batch` event per request; Stop ends it after the requests in flight
        (unchecked links stay suggested, answers so far are cached)."""
        with self._lock:
            j = self.jobs.get(project.id)
            if j and j.state == "running":
                raise RuntimeError("a run is already in progress for this project")
            job = Job(project.id, kind="links")
            self.jobs[project.id] = job
        t = threading.Thread(target=self._run_links, args=(project, job, model, checks),
                             daemon=True, name="texclaim-links")  # fmt: skip
        t.start()
        return job

    def start_index(self, project: Project) -> Job:
        """Index the project's folders of documents (kind "index"; `index` events with done,
        total and the file read; Stop ends it, what was read is kept)."""
        with self._lock:
            j = self.jobs.get(project.id)
            if j and j.state == "running":
                raise RuntimeError("a run is already in progress for this project")
            job = Job(project.id, kind="index")
            self.jobs[project.id] = job
        t = threading.Thread(target=self._run_index, args=(project, job), daemon=True,
                             name="texclaim-index")  # fmt: skip
        t.start()
        return job

    def _run_index(self, project: Project, job: Job) -> None:
        from texclaim.config import ConfigError, load_settings
        from texclaim.corpus.service import coverage, open_library

        try:
            settings = load_settings(project.path, cli=project.settings.overrides())
            job.emit("start", kind="index", model=None, dry_run=False)
            job.emit("stage", name="index folders")

            def on_progress(folder_name: str, p) -> None:
                job.total, job.done = p.total, p.done
                if p.done == p.total or p.done % 5 == 0:
                    job.emit("index", folder=folder_name, done=p.done, total=p.total,
                             path=p.path, status=p.status)  # fmt: skip

            lib = open_library(project.path, settings, index=True, on_progress=on_progress,
                               stop=job.stop.is_set)  # fmt: skip
            try:
                cov = coverage(lib)
            finally:
                lib.close()
            stopped = job.stop.is_set()
            job.state = "cancelled" if stopped else "done"
            job.emit("done", kind="index", status="interrupted" if stopped else "completed",
                     dry_run=False, **cov)  # fmt: skip
        except ConfigError as e:
            job.state, job.error = "failed", str(e)
            job.emit("error", message=str(e))
        except Exception as e:  # noqa: BLE001
            job.state, job.error = "failed", f"{type(e).__name__}: {e}"
            job.emit("error", message=job.error, trace=traceback.format_exc()[-2000:])

    def cancel(self, pid: str) -> bool:
        j = self.jobs.get(pid)
        if not j or j.state != "running":
            return False
        j.stop.set()
        j.emit("stage", name="cancelling")
        return True

    # ---- worker ---------------------------------------------------------------------------
    def _run(
        self,
        project: Project,
        job: Job,
        force: bool,
        dry_run: bool,
        recheck: str | None = None,
        max_cost: float | None = None,
    ) -> None:
        from texclaim.check import CheckOptions, make_verifier, run_check
        from texclaim.config import ConfigError, load_settings, resolve_secret
        from texclaim.db.state_store import RunLockedError
        from texclaim.reporting.write import write_reports

        folder = project.path
        try:
            settings = load_settings(folder, cli=project.settings.overrides())
            verifier = None if dry_run else make_verifier(settings)
            job.emit("start", model=settings.model, dry_run=dry_run, kind=job.kind,
                     recheck=recheck)  # fmt: skip

            def on_stage(name: str) -> None:
                job.emit("stage", name=name)

            def on_index(folder_name: str, p) -> None:
                if p.done == p.total or p.done % 10 == 0:
                    job.emit("index", folder=folder_name, done=p.done, total=p.total,
                             path=p.path, status=p.status)  # fmt: skip

            last = {"sources": -1.0}

            def on_sources(done: int, total: int) -> None:
                now = time.monotonic()  # at most ~4 events a second
                if done in (0, total) or now - last["sources"] > 0.25:
                    last["sources"] = now
                    job.emit("sources", done=done, total=total)

            def on_links(done: int, total: int) -> None:
                job.emit("batch", done=done, total=total)

            def on_plan(queued: int, reused: int) -> None:
                job.total = queued
                job.emit("plan", queued=queued, reused=reused)

            def on_result(unit, rec) -> None:
                job.done += 1
                job.cost += rec.cost_usd or 0.0
                job.emit(
                    "unit", done=job.done, total=job.total, bib_key=unit.bib_key,
                    verdict=rec.verdict, file=unit.file_path, line=unit.line_start,
                    text=_clean(unit.text_norm)[:160], cost=round(job.cost, 6),
                )  # fmt: skip

            opts = CheckOptions(
                force=force, dry_run=dry_run, recheck=recheck, max_cost=max_cost,
                on_stage=on_stage, on_result=on_result, on_index=on_index,
                on_plan=on_plan, on_sources=on_sources, on_links=on_links,
                openalex_key=resolve_secret("openalex_api_key"),
                concurrency=settings.budget.concurrency,
            )  # fmt: skip
            outcome = run_check(folder, settings, verifier, opts, stop=job.stop)
            for n in outcome.notices:
                job.emit("notice", message=n)
            if not dry_run:
                job.emit("stage", name="report")
                write_reports(folder, settings, outcome, report_language=opts.report_language)
                try:
                    job.emit("stage", name="graph")
                    from texclaim.graph.build import build_graph_for

                    build_graph_for(folder, settings, verifier, title=project.name)
                except Exception as e:  # noqa: BLE001 - the graph is optional
                    job.emit("notice", message=f"knowledge graph not built: {e}")
            q = outcome.queue_result
            summary = {
                "status": outcome.status, "verified": q.verified, "errors": q.errors,
                "reused": outcome.reused, "cost": round(q.cost_usd, 6),
                "units": len(outcome.units), "queued": len(outcome.queue),
                "cited": sum(1 for u in outcome.units if u.origin != "internal"),
                "dry_run": dry_run,
            }  # fmt: skip
            job.state = "cancelled" if outcome.status == "interrupted" else "done"
            project = self.store.get(project.id)
            project.last_run = {**summary, "finished": time.time(), "dry_run": dry_run}
            self.store.save(project)
            job.emit("done", **summary)
        except (ConfigError, RunLockedError) as e:
            job.state, job.error = "failed", str(e)
            job.emit("error", message=str(e))
        except Exception as e:  # noqa: BLE001
            job.state, job.error = "failed", f"{type(e).__name__}: {e}"
            job.emit("error", message=job.error, trace=traceback.format_exc()[-2000:])

    def _run_links(self, project: Project, job: Job, model: str | None,
                   checks: int | None) -> None:  # fmt: skip
        from texclaim.config import ConfigError, load_settings
        from texclaim.db.state_store import RunLockedError, run_lock
        from texclaim.deps import service as ls

        try:
            settings = ls.with_checks(load_settings(project.path, cli=project.settings.overrides()),
                                      model, checks)  # fmt: skip
            m = ls.usable_check_model(settings)
            job.emit("start", kind="links", model=m, dry_run=False)
            job.emit("stage", name="links")

            def on_batch(done: int, total: int) -> None:
                job.total, job.done = total, done
                job.emit("batch", done=done, total=total)

            with run_lock(project.path):
                st = ls.detect(project.path, settings, verify=True, on_batch=on_batch,
                               stop=job.stop)  # fmt: skip
            v = st.get("verify") or {}
            job.cost = float(st.get("cost") or 0.0)
            stopped = bool(v.get("stopped"))
            summary = {
                "kind": "links", "status": "interrupted" if stopped else "completed",
                "links": st["links"], "active": st["active"], "suggested": st["suggested"],
                "rejected": st["rejected"], "verified": v.get("verified", 0),
                "not_confirmed": v.get("rejected", 0), "unsure": v.get("unsure", 0),
                "unmeasured": v.get("unmeasured", 0),
                # every request of the job: the checks and the model links
                "calls": int(st.get("model_calls") or 0), "check_calls": v.get("calls", 0),
                "cached": v.get("cached", 0), "cost": round(job.cost, 6),
                "budget_exhausted": bool(v.get("budget_exhausted")), "model": v.get("model"),
                "dry_run": False,
            }  # fmt: skip
            job.state = "cancelled" if stopped else "done"
            job.emit("done", **summary)
        except (ConfigError, RunLockedError) as e:
            job.state, job.error = "failed", str(e)
            job.emit("error", message=str(e))
        except Exception as e:  # noqa: BLE001
            job.state, job.error = "failed", f"{type(e).__name__}: {e}"
            job.emit("error", message=job.error, trace=traceback.format_exc()[-2000:])


class Watchers:
    """ "Re-check when files change" for local-folder projects (PLAN_V4 §15.1): one polling
    thread per project; a run starts 5 s after the files stop changing, never while another run
    of the project is going, and the watch stops once the project's maximum cost is spent."""

    def __init__(self, jobs: JobManager) -> None:
        self.jobs = jobs
        self.threads: dict[str, tuple[threading.Thread, threading.Event]] = {}
        self.status: dict[str, dict] = {}
        self._lock = threading.Lock()

    def sync(self, project: Project) -> None:
        want = project.external and project.settings.watch
        with self._lock:
            cur = self.threads.get(project.id)
            if cur and (not want or not cur[0].is_alive()):
                cur[1].set()
                self.threads.pop(project.id, None)
                cur = None
            if want and cur is None:
                stop = threading.Event()
                t = threading.Thread(target=self._loop, args=(project.id, stop), daemon=True,
                                     name="texclaim-watch")  # fmt: skip
                self.threads[project.id] = (t, stop)
                self.status[project.id] = {"state": "watching", "spent": 0.0, "runs": 0}
                t.start()
            elif not want:
                self.status.pop(project.id, None)

    def stop_all(self) -> None:
        with self._lock:
            for _t, stop in self.threads.values():
                stop.set()
            self.threads.clear()

    def get(self, pid: str) -> dict:
        return dict(self.status.get(pid) or {"state": "off"})

    def _loop(self, pid: str, stop: threading.Event) -> None:
        from texclaim import watch as w

        try:
            project = self.jobs.store.get(pid)
            budget = w.Budget(project.settings.max_usd)
            snap = w.snapshot(project.path)
            while not stop.is_set():
                got = w.wait_for_change(project.path, snap, stop=stop)
                if got is None:
                    return
                while (j := self.jobs.current(pid)) and j.state == "running":
                    if stop.wait(1.0):
                        return
                project = self.jobs.store.get(pid)
                try:
                    job = self.jobs.start(project, max_cost=budget.remaining(), kind="watch")
                except RuntimeError:
                    continue  # a run started meanwhile; the next change is picked up later
                job.emit("notice", message="files changed: " + ", ".join(got[1][:5]))
                while job.state == "running" and not stop.wait(0.5):
                    pass
                budget.add(job.cost)
                st = self.status.setdefault(pid, {})
                st.update(spent=round(budget.spent, 6), runs=st.get("runs", 0) + 1)
                if budget.exhausted:
                    st["state"] = "budget"
                    return
                snap = w.snapshot(project.path)
        except Exception as e:  # noqa: BLE001 - shown in the settings, never crashes the server
            self.status[pid] = {"state": "error", "error": str(e)}


def _clean(text: str) -> str:
    import re

    return " ".join(re.sub(r"\s*\[@[^\]]*\]", "", text).split())
