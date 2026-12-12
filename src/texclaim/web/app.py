"""FastAPI backend for the texclaim web app (`texclaim serve`)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import shutil
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)

import texclaim
from texclaim.web.jobs import JobManager, Watchers
from texclaim.web.projects import (
    MAX_UPLOAD_BYTES,
    Project,
    ProjectError,
    ProjectStore,
    WebSettings,
    add_file,
    list_files,
    safe_relpath,
)

STATIC = Path(__file__).parent / "static"
PROVIDER_KEYS = {
    "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY",
    "mistral": "MISTRAL_API_KEY", "deepseek": "DEEPSEEK_API_KEY", "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY", "azure": "AZURE_API_KEY",
}  # fmt: skip
SUGGESTED_MODELS = [
    "demo", "anthropic/claude-haiku-5-5", "anthropic/claude-sonnet-5-5",
    "anthropic/claude-opus-5-5", "openai/gpt-5", "openai/gpt-5-mini", "gemini/gemini-2.5-pro",
    "ollama/qwen3", "llamacpp/local",
]  # fmt: skip


def _cli_agents() -> list[str]:
    from texclaim.verifier.cli_agent import available_agents

    return available_agents()


def _suggested_models() -> list[str]:
    """demo, then logged-in agent CLIs (no API key needed), then API models."""
    return ["demo", *[f"cli:{a}" for a in _cli_agents()], *SUGGESTED_MODELS[1:]]


def _effective_model(p: Project) -> str | None:
    """The model a run of this project would use (same resolution as JobManager._run)."""
    from texclaim.config import load_settings

    try:
        return load_settings(p.path, cli=p.settings.overrides()).model
    except Exception:  # noqa: BLE001 - a broken paper config shows up when the run starts
        return p.settings.model


def create_app(
    store: ProjectStore | None = None,
    *,
    host: str | None = None,
    allow_hosts: list[str] | None = None,
) -> FastAPI:
    """`host` is the address the server binds (it decides which Host headers are accepted, see
    web/security.py); `allow_hosts` adds names such as a LAN hostname."""
    from texclaim.web.security import GuardMiddleware, HostPolicy

    store = store or ProjectStore()
    jobs = JobManager(store)
    watchers = Watchers(jobs)
    app = FastAPI(title="texclaim", version=texclaim.__version__, docs_url="/api/docs")
    app.state.store, app.state.jobs, app.state.watchers = store, jobs, watchers
    for _p in store.list():
        if _p.external and _p.settings.watch:
            watchers.sync(_p)
    app.add_middleware(GuardMiddleware, policy=HostPolicy(host, allow_hosts))

    def project(pid: str) -> Project:
        try:
            return store.get(pid)
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e

    def report(p: Project) -> dict | None:
        f = p.path / "texclaim_report.json"
        if not f.exists():
            return None
        from texclaim.reporting import review
        from texclaim.reporting.annotate import compiled_pdf

        r = json.loads(f.read_text(encoding="utf-8"))
        job = jobs.current(p.id)
        if "claims" not in r and not (job and job.state == "running"):
            # a report from texclaim 0.x before claims: rebuilt once from state.db (no model calls)
            from texclaim.reporting.write import rebuild_reports

            try:
                r = rebuild_reports(p.path) or r
            except Exception:  # noqa: BLE001 - the old report still shows
                pass
        r = review.apply(r, p.path)
        pdf = compiled_pdf(p.path, r)
        r["compiled_pdf"] = pdf.name if pdf else None
        return r

    # ---- health ---------------------------------------------------------------------------
    @app.get("/api/health")
    def health() -> dict:
        from texclaim.config import load_settings, resolve_secret

        model = load_settings(None).model
        return {
            "version": texclaim.__version__,
            "default_model": model,
            "model_configured": bool(model),
            "keys": {k: bool(os.environ.get(v)) for k, v in PROVIDER_KEYS.items()},
            "openalex_key": bool(resolve_secret("openalex_api_key")),
            "asta_key": bool(resolve_secret("asta_api_key")),
            "pandoc": bool(shutil.which("pandoc")),
            "suggested_models": _suggested_models(),
            "cli_agents": _cli_agents(),
        }

    # ---- global configuration (keys never leave the server) ------------------------------------
    @app.get("/api/config")
    def get_config() -> dict:
        from texclaim import envconfig
        from texclaim.config import Settings
        from texclaim.deps.detect import measured_models
        from texclaim.verifier.cli_agent import AGENTS

        d = envconfig.describe()
        defaults = Settings()
        return {
            **d,
            "cli_agents": [{"name": a, "installed": bool(shutil.which(a))} for a in AGENTS],
            "suggested_models": _suggested_models(),
            "defaults": {
                "source_order": defaults.sources.order,
                "evidence_strategy": defaults.evidence.strategy,
                "full_text_max_tokens": defaults.evidence.full_text_max_tokens,
                "passage_budget_tokens": defaults.evidence.passage_budget_tokens,
                "concurrency": defaults.budget.concurrency,
                "openalex_max_usd": defaults.sources.openalex_max_usd_per_run,
                "arxiv_max_downloads": defaults.sources.arxiv_max_downloads_per_run,
                "pdf_dirs": defaults.pdf_dirs,
                "internal_max_claims": defaults.internal.max_claims,
                "screening": defaults.internal.screening,
                "links_detect": defaults.dependencies.detect,
                "evidence_links": defaults.dependencies.evidence_links,
                "links_verify": defaults.dependencies.verify,
                "links_verify_checks": defaults.dependencies.verify_checks,
                "links_verify_tiebreak": defaults.dependencies.verify_tiebreak,
                "links_auto_cascade": defaults.dependencies.auto_cascade,
                "cascade_recheck": defaults.cascade.recheck,
                "figures_enabled": defaults.figures.enabled,
            },
            "measured_models": measured_models(),
            "vision": _vision_info(),
        }

    @app.put("/api/config")
    def put_config(body: Annotated[dict, Body()]) -> dict:
        """{"values": {"ANTHROPIC_API_KEY": "sk-...", "TEXCLAIM_MODEL": "cli:claude", "X": null}}"""
        from texclaim import envconfig

        values = body.get("values") or {}
        if not isinstance(values, dict):
            raise HTTPException(400, "values must be an object")
        try:
            envconfig.write({str(k): (None if v is None else str(v)) for k, v in values.items()})
        except envconfig.ConfigValueError as e:
            raise HTTPException(400, str(e)) from e
        return get_config()

    @app.get("/api/config/agents/{agent}/models")
    async def agent_models(agent: str, refresh: bool = False) -> dict:
        """The models an agent CLI offers (its own listing when it has one, else a curated list).
        Never calls a model; a CLI that hangs or fails still answers with the curated list."""
        from texclaim.verifier.cli_models import list_agent_models

        try:
            return await list_agent_models(agent, refresh=refresh)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/config/test")
    async def test_config(body: Annotated[dict, Body()]) -> dict:
        """Body: {"target": "model", "model": "cli:claude"}, {"target": "openalex"}, "asta", or
        "llamacpp" / "ollama" (lists the models the local server serves)."""
        from texclaim import model_test
        from texclaim.config import load_settings, resolve_secret

        target = body.get("target", "model")
        if target in ("llamacpp", "ollama"):
            from texclaim.verifier.local_server import probe

            return await probe(target)
        if target == "openalex":
            return await model_test.test_openalex(resolve_secret("openalex_api_key"))
        if target == "asta":
            return await model_test.test_asta(resolve_secret("asta_api_key"))
        if target == "vision":
            from texclaim.verifier import vision

            s = load_settings(None)
            model = body.get("model") or vision.resolve(s)[0] or s.vision_model or s.model
            if not model or str(model).lower() in vision.OFF:
                return {"ok": False, "seconds": 0, "error": "No vision model chosen"}
            return await vision.probe(str(model))
        model = body.get("model") or load_settings(None).model
        if not model:
            return {"ok": False, "seconds": 0, "error": "No model chosen"}
        return await model_test.test_model(str(model))

    # ---- projects ---------------------------------------------------------------------------
    @app.get("/api/projects")
    def projects() -> list[dict]:
        out = []
        for p in store.list():
            d = p.to_json()
            r = report(p)
            d["summary"] = _summary(r) if r else None
            job = jobs.current(p.id)
            d["running"] = bool(job and job.state == "running")
            out.append(d)
        return out

    @app.post("/api/projects")
    async def create_project(
        name: Annotated[str, Form()] = "",
        files: Annotated[list[UploadFile] | None, File()] = None,
    ) -> dict:
        if not files:
            raise HTTPException(400, "upload at least one file (.zip, .tex, .md or .docx)")
        p = store.create(name or Path(files[0].filename or "paper").stem)
        try:
            stored = await _store_uploads(p.path, files)
        except ProjectError as e:
            store.delete(p.id)
            raise HTTPException(400, str(e)) from e
        pdf = _single_pdf(p.path, stored)
        if pdf:  # only a PDF: it is the manuscript (a folder's PDFs are usually cited works)
            p.settings.main = pdf
            store.save(p)
        if not p.settings.main and _several(p.path):  # several manuscripts: check them all
            _set_documents(p, ["all"])
            store.save(p)
        problem = None if p.settings.documents else _manuscript_problem(p.path, p.settings.main)
        if problem:
            store.delete(p.id)
            raise HTTPException(400, problem)
        if not name:
            p.name = _guess_name(stored) or p.name
            store.save(p)
        return {**p.to_json(), "files": stored}

    @app.post("/api/projects/url")
    def create_from_url(body: Annotated[dict, Body()]) -> dict:
        """A web page as the manuscript (news): fetched once with the guards of PLAN_V4 §6.8,
        kept as an archived copy; the profile is decided as news."""
        from texclaim.formats.fetch import FetchError, fetch, is_url, save_page

        url = str(body.get("url", "")).strip()
        if not is_url(url):
            raise HTTPException(400, "Enter a web address that starts with http:// or https://")
        try:
            page = fetch(url)
        except FetchError as e:
            raise HTTPException(400, f"The page could not be fetched: {e}") from e
        p = store.create(str(body.get("name") or "") or _url_name(url))
        try:
            saved = save_page(p.path, page)
        except OSError as e:
            store.delete(p.id)
            raise HTTPException(500, f"the page could not be saved: {e}") from e
        problem = _manuscript_problem(p.path)
        if problem:
            store.delete(p.id)
            raise HTTPException(400, problem)
        return {**p.to_json(), "files": [saved]}

    @app.post("/api/projects/local")
    def open_local(body: Annotated[dict, Body()]) -> dict:
        path = Path(str(body.get("path", ""))).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise HTTPException(
                400, "Enter the full path of an existing folder, for example /home/me/paper."
            )
        several = _several(path)
        problem = None if several else _manuscript_problem(path)
        if problem:
            raise HTTPException(400, problem)
        p = store.create(body.get("name") or path.name, folder=path)
        if several:  # several manuscripts in the folder: a multi-document project (phase 30)
            _set_documents(p, ["all"])
            store.save(p)
        return p.to_json()

    @app.get("/api/projects/{pid}/profile")
    def get_profile(pid: str) -> dict:
        """The document profile: stored decision (profile, how, reason), the setting, the
        checked claim types and the verdict words of its label set."""
        from texclaim import profiles

        p = project(pid)
        d = profiles.info(p.path)
        shown = p.settings.profile or d["profile"]
        return {
            **d, "setting": p.settings.profile or "auto", "effective": shown,
            "label_set": profiles.label_set(shown),
            "claim_types": sorted(profiles.checked_types(shown or "report",
                                                         p.settings.claim_types)),
            "default_types": profiles.DEFAULT_TYPES.get(shown or "report", []),
            "types": list(profiles.TYPES), "profiles": list(profiles.PROFILES),
        }  # fmt: skip

    @app.get("/api/projects/{pid}")
    def get_project(pid: str) -> dict:
        p = project(pid)
        r = report(p)
        job = jobs.current(pid)
        from texclaim import profiles

        return {
            **p.to_json(),
            "summary": _summary(r) if r else None,
            "profile": p.settings.profile or (profiles.stored(p.path) or {}).get("profile"),
            "job": job.snapshot() if job else None,
            "has_graph": (p.path / ".texclaim" / "graph.json").exists(),
            "effective_model": _effective_model(p),
        }

    @app.patch("/api/projects/{pid}")
    def rename(pid: str, body: Annotated[dict, Body()]) -> dict:
        p = project(pid)
        if body.get("name"):
            p.name = str(body["name"])[:200]
        store.save(p)
        return p.to_json()

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str) -> dict:
        project(pid)
        jobs.cancel(pid)
        store.delete(pid)
        return {"ok": True}

    # ---- files ---------------------------------------------------------------------------------
    @app.get("/api/projects/{pid}/files")
    def files(pid: str) -> list[dict]:
        return list_files(project(pid).path)

    @app.post("/api/projects/{pid}/files")
    async def upload_files(pid: str, files: Annotated[list[UploadFile], File()]) -> dict:
        p = project(pid)
        try:
            return {"files": await _store_uploads(p.path, files)}
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/projects/{pid}/files/raw")
    def raw_file(pid: str, path: str) -> Response:
        p = project(pid)
        try:
            f = p.path / safe_relpath(path)
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        if not f.is_file():
            raise HTTPException(404, "file not found")
        media = "application/pdf" if f.suffix.lower() == ".pdf" else None
        return FileResponse(f, media_type=media, filename=f.name, content_disposition_type="inline")

    # ---- settings and outline --------------------------------------------------------------
    @app.get("/api/projects/{pid}/settings")
    def get_settings(pid: str) -> dict:
        return asdict(project(pid).settings)

    @app.put("/api/projects/{pid}/settings")
    def put_settings(pid: str, body: Annotated[dict, Body()]) -> dict:
        p = project(pid)
        current = asdict(p.settings)
        current.update({k: v for k, v in body.items() if k in current})
        try:
            ws = WebSettings(**current)
            if not isinstance(ws.max_usd, int | float) or not 0 <= ws.max_usd <= 1000:
                raise ValueError("the maximum cost must be between 0 and 1000 USD")
            from texclaim.config import Settings

            Settings.model_validate(_nest(ws.overrides()))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"invalid settings: {e}") from e
        if ws.model == "":
            ws.model = None
        if ws.links_verify_models is not None:  # one model per check: at most three
            ms = ws.links_verify_models
            if (
                not isinstance(ms, list)
                or len(ms) > 3
                or any(m is not None and not isinstance(m, str) for m in ms)
            ):
                raise HTTPException(400, "links_verify_models must list at most 3 model names")
            vals = [(m or "").strip() or None for m in ms]
            ws.links_verify_models = vals if any(vals) else None
        if ws.against == "":
            ws.against = None
        if ws.against:
            from texclaim.sources.docs import READABLE

            ref = (p.path / ws.against).resolve()
            if (not ref.is_relative_to(p.path.resolve()) or not ref.is_file()
                    or ref.suffix.lower() not in READABLE):  # fmt: skip
                raise HTTPException(
                    400,
                    "the reference document must be a readable file of the "
                    "project (PDF, Word, Markdown, text, HTML, spreadsheet)",
                )
            ws.against = ref.relative_to(p.path.resolve()).as_posix()
        if ws.corpus_folders is not None:
            ws.corpus_folders = _corpus_folders(p, ws.corpus_folders) or None
        if "documents" in body and (ws.documents or None) != (p.settings.documents or None):
            from texclaim.config import ConfigError

            try:
                _set_documents(p, ws.documents or None, ws)
            except ConfigError as e:
                raise HTTPException(400, str(e)) from e
        if ws.watch and not p.external:
            raise HTTPException(400, "re-checking when files change needs a local folder project")
        p.settings = ws
        store.save(p)
        watchers.sync(p)
        return asdict(ws)

    @app.get("/api/projects/{pid}/watch")
    def get_watch(pid: str) -> dict:
        """The "re-check when files change" watcher: state off | watching | budget | error,
        runs started and USD spent since it was turned on."""
        p = project(pid)
        return {**watchers.get(pid), "enabled": bool(p.settings.watch), "available": p.external}

    @app.get("/api/projects/{pid}/stale")
    def get_stale(pid: str) -> dict:
        """Files and statements changed since the last check (no model calls, nothing saved)."""
        from texclaim.stale import stale

        p = project(pid)
        job = jobs.current(p.id)
        if job and job.state == "running":
            return {"files_changed": [], "claims_changed": 0, "claims_removed": 0, "running": True}
        return stale(p.path)

    @app.get("/api/projects/{pid}/documents")
    def get_documents(pid: str) -> dict:
        """Multi-document projects (phase 30): the documents checked as manuscripts, the
        manuscript documents found in the folder, the choice, and each document's counts from
        the last report."""
        from texclaim import documents
        from texclaim.config import ConfigError, load_settings

        p = project(pid)
        try:
            settings = load_settings(p.path, cli=p.settings.overrides())
            chosen = documents.choice(p.path, settings)
            docs = documents.expand(p.path, chosen, settings) if chosen else []
            found = documents.discover(p.path, settings)
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        r = report(p) or {}
        rows = (r.get("documents") or {}).get("documents") or []
        return {
            "choice": chosen,
            "documents": docs,
            "found": found,
            "multi": len(docs) >= 2,
            "rows": rows,
            "contradictions": (r.get("documents") or {}).get("contradictions", 0),
            "cross_document_links": (r.get("documents") or {}).get("cross_document_links", 0),
        }

    @app.get("/api/projects/{pid}/outline")
    def outline(pid: str) -> dict:
        p = project(pid)
        try:
            return _outline(p)
        except Exception as e:  # noqa: BLE001 - config errors, pandoc missing, parse failures
            raise HTTPException(400, str(e)) from e

    # ---- runs ---------------------------------------------------------------------------------
    @app.post("/api/projects/{pid}/runs")
    def start_run(pid: str, body: Annotated[dict | None, Body()] = None) -> dict:
        p = project(pid)
        body = body or {}
        recheck = body.get("recheck") or None
        if recheck not in (None, "flagged", "stale-model", "cascaded"):
            raise HTTPException(422, "recheck must be flagged, stale-model or cascaded")
        try:
            job = jobs.start(p, force=bool(body.get("force")), dry_run=bool(body.get("dry_run")),
                             recheck=recheck)  # fmt: skip
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        return job.snapshot()

    @app.get("/api/projects/{pid}/runs/current")
    def current_run(pid: str) -> dict:
        project(pid)
        job = jobs.current(pid)
        if job is None:
            return {"state": "idle"}
        return {**job.snapshot(), "log": job.events[-200:]}

    @app.post("/api/projects/{pid}/runs/cancel")
    def cancel_run(pid: str) -> dict:
        project(pid)
        return {"cancelled": jobs.cancel(pid)}

    @app.get("/api/projects/{pid}/events")
    async def events(pid: str, after: int = -1) -> StreamingResponse:
        project(pid)

        async def stream():
            seq = after
            idle = 0
            while True:
                job = jobs.current(pid)
                if job is None:
                    yield "event: idle\ndata: {}\n\n"
                    return
                new = [e for e in job.events[seq + 1 :]]
                for e in new:
                    seq = e["seq"]
                    yield f"data: {json.dumps(e, ensure_ascii=False)}\n\n"
                if job.state != "running" and not new:
                    yield f"event: end\ndata: {json.dumps(job.snapshot())}\n\n"
                    return
                idle = 0 if new else idle + 1
                if idle and idle % 50 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )  # fmt: skip

    # ---- results ---------------------------------------------------------------------------------
    @app.get("/api/projects/{pid}/report")
    def get_report(pid: str) -> dict:
        r = report(project(pid))
        if r is None:
            raise HTTPException(404, "no report yet; run a check first")
        return r

    @app.get("/api/projects/{pid}/annotated.pdf")
    def download_annotated(pid: str) -> Response:
        """A copy of the compiled manuscript PDF with a margin note at each open finding."""
        import tempfile

        from texclaim.reporting.annotate import annotate_pdf, compiled_pdf

        p = project(pid)
        r = report(p)
        pdf = compiled_pdf(p.path, r) if r else None
        if pdf is None:
            raise HTTPException(404, "no compiled PDF of the manuscript in the project")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "annotated.pdf"
            annotate_pdf(pdf, r, out, (r.get("run") or {}).get("report_language") or "en")
            data = out.read_bytes()
        name = f"{pdf.stem}_texclaim.pdf"
        disposition = f'attachment; filename="{name}"'
        return Response(
            data, media_type="application/pdf", headers={"Content-Disposition": disposition}
        )

    @app.get("/api/projects/{pid}/comments.docx")
    def download_comments_docx(pid: str) -> Response:
        """A Word copy of the manuscript with a comment at each open finding and document check
        (the manuscript itself is not changed)."""
        import tempfile

        from texclaim.reporting.docx_comments import SUFFIX, export_comments_docx

        p = project(pid)
        r = report(p)
        if not r:
            raise HTTPException(404, "no report yet; run a check first")
        with tempfile.TemporaryDirectory() as tmp:
            try:
                out, _ = export_comments_docx(p.path, r, Path(tmp) / "comments.docx")
            except FileNotFoundError as e:
                raise HTTPException(404, str(e)) from e
            except RuntimeError as e:
                raise HTTPException(422, str(e)) from e
            data = out.read_bytes()
        from texclaim.reporting.docx_comments import manuscript_file

        src = manuscript_file(p.path, r)
        name = f"{src.stem if src else 'manuscript'}{SUFFIX}"
        return Response(
            data,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    # ---- fix plan ---------------------------------------------------------------------------
    def _fixplan_state(p: Project) -> dict:
        from texclaim.config import load_settings
        from texclaim.reporting import fixplan

        try:
            settings = load_settings(p.path, cli=p.settings.overrides())
            default = fixplan.resolve_fix_model(settings) or "none"
            default_effort = fixplan.resolve_fix_effort(settings)
        except Exception:  # noqa: BLE001 - a broken config.toml shows elsewhere
            default, default_effort = fixplan.DEFAULT_FIX_MODEL, fixplan.DEFAULT_FIX_EFFORT
        plan, probs = p.path / fixplan.PLAN_MD, p.path / fixplan.PROBLEMS_JSON
        if not plan.exists() or not probs.exists():
            return {"exists": False, "default_model": default, "default_effort": default_effort}
        try:
            doc = json.loads(probs.read_text(encoding="utf-8"))
        except ValueError:
            return {"exists": False, "default_model": default, "default_effort": default_effort}
        rep = p.path / "texclaim_report.json"
        return {
            "exists": True, "plan": plan.read_text(encoding="utf-8"),
            "counts": doc.get("counts"), "generated_at": doc.get("generated_at"),
            "drafted_by": doc.get("drafted_by"), "draft": doc.get("draft"),
            "folder": doc.get("folder"),
            "files": {"plan": str(plan), "problems": str(probs)},
            "outdated": rep.exists() and rep.stat().st_mtime > probs.stat().st_mtime,
            "id": fixplan.archive_current(p.path),
            "default_model": default,
            "default_effort": default_effort,
        }  # fmt: skip

    @app.get("/api/projects/{pid}/fixplan")
    def get_fixplan(pid: str) -> dict:
        """The last fix plan (texclaim_fix_plan.md) and its counts; `outdated` when a check ran
        after it was written."""
        return _fixplan_state(project(pid))

    @app.post("/api/projects/{pid}/fixplan")
    def post_fixplan(pid: str, body: Annotated[dict | None, Body()] = None) -> dict:
        """Write texclaim_fix_plan.md (a prompt for an AI agent) and texclaim_fix_problems.json
        into the project folder. `{"model": null}`: the fix model (project setting `fix_model`,
        TEXCLAIM_FIX_MODEL, else a strong default) drafts the questions with one call;
        `{"no_model": true}`: questions drafted in code only. The manuscript is not changed."""
        from texclaim.config import load_settings
        from texclaim.reporting import fixplan

        body = body or {}
        p = project(pid)
        r = report(p)
        if not r:
            raise HTTPException(404, "no report yet; run a check first")
        j = jobs.current(pid)
        if j and j.state == "running":
            raise HTTPException(409, "a run is in progress for this project")
        settings = load_settings(p.path, cli=p.settings.overrides())
        model = None if body.get("no_model") else fixplan.resolve_fix_model(
            settings, body.get("model") or None)  # fmt: skip
        try:
            effort = fixplan.resolve_fix_effort(settings, body.get("effort") or None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        fixplan.write(r, p.path, model=model, settings=settings, effort=effort)
        return _fixplan_state(p)

    @app.get("/api/projects/{pid}/fixplan/history")
    def fixplan_history(pid: str) -> dict:
        """Every fix plan written for the project, newest first, with how many of its problems
        are still open in the current report (`progress`)."""
        from texclaim.reporting import fixplan

        p = project(pid)
        return {"plans": fixplan.history(p.path, report(p))}

    @app.get("/api/projects/{pid}/fixplan/history/{hid}")
    def fixplan_past(pid: str, hid: str) -> dict:
        """One past fix plan: the prompt, the problems (each with `open`: still open now)."""
        from texclaim.reporting import fixplan

        p = project(pid)
        got = fixplan.load(p.path, hid)
        if got is None:
            raise HTTPException(404, "no such fix plan")
        plan, doc = got
        r = report(p)
        open_ids = fixplan.open_finding_ids(r) if r else None
        problems = [
            {**q, "open": None if open_ids is None else bool(fixplan.finding_ids(q) & open_ids)}
            for q in doc.get("problems") or []
        ]
        current = fixplan.archive_current(p.path)
        return {
            "id": hid, "plan": plan, "counts": doc.get("counts"),
            "generated_at": doc.get("generated_at"), "drafted_by": doc.get("drafted_by"),
            "draft": doc.get("draft"), "folder": doc.get("folder"), "current": hid == current,
            "progress": fixplan.progress(doc, r), "problems": problems,
        }  # fmt: skip

    @app.get("/api/projects/{pid}/fixplan/history/{hid}/download.{fmt}")
    def fixplan_past_download(pid: str, hid: str, fmt: str) -> Response:
        from texclaim.reporting import fixplan

        p = project(pid)
        got = fixplan.load(p.path, hid)
        if got is None:
            raise HTTPException(404, "no such fix plan")
        if fmt == "md":
            data, media, name = got[0], "text/markdown; charset=utf-8", f"fix_plan_{hid}.md"
        elif fmt == "json":
            data = json.dumps(got[1], indent=2, ensure_ascii=False) + "\n"
            media, name = "application/json", f"fix_problems_{hid}.json"
        else:
            raise HTTPException(400, "format must be md or json")
        return Response(
            data.encode("utf-8"), media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )  # fmt: skip

    @app.delete("/api/projects/{pid}/fixplan/history/{hid}")
    def fixplan_past_delete(pid: str, hid: str) -> dict:
        """Delete a past plan from the history (not the current one in the project folder)."""
        from texclaim.reporting import fixplan

        p = project(pid)
        if hid == fixplan.archive_current(p.path):
            raise HTTPException(409, "this is the current plan; make a new one first")
        if not fixplan.delete(p.path, hid):
            raise HTTPException(404, "no such fix plan")
        return {"deleted": hid}

    @app.get("/api/projects/{pid}/fixplan.{fmt}")
    def download_fixplan(pid: str, fmt: str) -> Response:
        from texclaim.reporting import fixplan

        p = project(pid)
        names = {"md": (fixplan.PLAN_MD, "text/markdown; charset=utf-8"),
                 "json": (fixplan.PROBLEMS_JSON, "application/json")}  # fmt: skip
        if fmt not in names:
            raise HTTPException(400, "format must be md or json")
        name, media = names[fmt]
        f = p.path / name
        if not f.exists():
            raise HTTPException(404, "no fix plan yet")
        disposition = f'attachment; filename="{name}"'
        return Response(
            f.read_bytes(), media_type=media, headers={"Content-Disposition": disposition}
        )

    @app.put("/api/projects/{pid}/review/{finding_id}")
    def put_review(pid: str, finding_id: str, body: Annotated[dict, Body()]) -> dict:
        """Mark a finding open, accepted, dismissed or fixed, with an optional note. Kept across
        re-runs while the claim is unchanged; dismissing also suppresses the finding."""
        from texclaim.reporting import review

        p = project(pid)
        u = next((u for u in (report(p) or {}).get("units", []) if u["id"] == finding_id), None)
        if u is None or not u.get("claim_hash"):
            raise HTTPException(404, "unknown finding (run a check first)")
        note = str(body.get("note") or "")[:2000]
        try:
            rec = review.set_status(p.path, u["claim_hash"], u["bib_key"],
                                    str(body.get("status", "open")), note)  # fmt: skip
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return {"id": finding_id, "review": rec}

    # ---- claims and your verdicts ---------------------------------------------------------
    def _verdict_error(e: Exception) -> HTTPException:
        from texclaim.verdicts.service import SelectorError

        if isinstance(e, SelectorError):
            detail = {"message": str(e), "candidates": [
                {"key": c.key, "file": c.file, "line": c.line, "text": c.text[:200]}
                for c in e.candidates[:20]
            ]}  # fmt: skip
            return HTTPException(409 if e.candidates else 404, detail)
        return HTTPException(422, str(e))

    @app.get("/api/projects/{pid}/claims")
    def get_claims(pid: str) -> dict:
        """Every claim (key, location, own / your / effective verdict), and verdicts whose claim
        was rewritten (`reanchor`: carried, suggested or orphaned)."""
        r = report(project(pid))
        if r is None:
            raise HTTPException(404, "no report yet; run a check first")
        return {"claims": r.get("claims") or [], "reanchor": r.get("reanchor") or []}

    @app.put("/api/projects/{pid}/verdicts")
    def put_verdict(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"claim": "K-..." | "L88" | "main.tex:88", "label": "true" | "partly" | "false" |
        "not-supported" | "cant-tell" | "not-applicable" | "clear", "source": null | "<bib key>",
        "note": "", "evidence": "DOC#PAGE"}. Set a verdict only when the user decides it. The
        report files are rewritten at once, without model calls."""
        from texclaim.config import ConfigError
        from texclaim.verdicts import service
        from texclaim.verdicts import store as vstore

        p = project(pid)
        try:
            out = service.set_verdict(
                p.path, str(body.get("claim") or ""), str(body.get("label") or ""),
                source=body.get("source") or None, note=str(body.get("note") or "")[:2000],
                evidence=body.get("evidence") or None,
            )  # fmt: skip
        except (service.SelectorError, vstore.VerdictError) as e:
            raise _verdict_error(e) from e
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e
        return {**out, **after_change(p)}

    def after_change(p: Project) -> dict:
        """After a verdict, kind or link change: the re-checks the cascade now offers (with an
        estimate) and, with `cascade_recheck` auto, a run that does those a person caused."""
        from texclaim.config import load_settings
        from texclaim.deps.explain import recheck_estimate

        try:
            settings = load_settings(p.path, cli=p.settings.overrides())
            est = recheck_estimate(p.path, settings)
        except Exception:  # noqa: BLE001 - the change itself is saved
            return {"cascade": None, "started": False}
        started = False
        if settings.cascade.recheck == "auto" and est["person"]:
            try:
                jobs.start(p)
                started = True
            except RuntimeError:
                started = False
        return {"cascade": est, "started": started}

    @app.get("/api/projects/{pid}/cascade/explain")
    def cascade_explain(pid: str, claim: str) -> dict:
        """Why a claim has its effective verdict: own checks, capping premises (`because`), the
        chain to the root (`chain_text`: "L90 ← L88 ← L52 (False, set by you)"), notes."""
        from texclaim.config import ConfigError
        from texclaim.deps.explain import explain
        from texclaim.verdicts import service

        try:
            return explain(project(pid).path, claim)
        except service.SelectorError as e:
            raise _verdict_error(e) from e
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/projects/{pid}/cascade/preview")
    def cascade_preview(pid: str, body: Annotated[dict, Body()]) -> dict:
        """What-if: {"claim": "K-...", "label": "false", "source": null}. The claims whose
        verdict would change (`count`, `affected[]`). Nothing is saved."""
        from texclaim.config import ConfigError
        from texclaim.deps.explain import preview
        from texclaim.verdicts import service
        from texclaim.verdicts import store as vstore

        try:
            return preview(
                project(pid).path, str(body.get("claim") or ""), str(body.get("label") or ""),
                source=body.get("source") or None,
            )  # fmt: skip
        except (service.SelectorError, vstore.VerdictError) as e:
            raise _verdict_error(e) from e
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/projects/{pid}/cascade/recheck")
    def cascade_recheck(pid: str) -> dict:
        """The statements whose premises changed and that a re-check is offered for (`count`,
        `person`: caused by your verdicts or links), with an estimate of the cost. Start them with
        POST /runs {"recheck": "cascaded"}."""
        from texclaim.config import ConfigError, load_settings
        from texclaim.deps.explain import recheck_estimate

        p = project(pid)
        try:
            return recheck_estimate(p.path, load_settings(p.path, cli=p.settings.overrides()))
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e

    @app.put("/api/projects/{pid}/kinds")
    def put_kind(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"claim": "K-...", "kind": "fact" | "result" | "assumption" | "definition" | "opinion" |
        "forecast" | "obligation" | "procedure" | "clear"}. Only when the user decides it."""
        from texclaim.config import ConfigError
        from texclaim.verdicts import service
        from texclaim.verdicts import store as vstore

        p = project(pid)
        try:
            out = service.set_kind(p.path, str(body.get("claim") or ""),
                                   str(body.get("kind") or ""))  # fmt: skip
        except (service.SelectorError, vstore.VerdictError) as e:
            raise _verdict_error(e) from e
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e
        return {**out, **after_change(p)}

    @app.get("/api/projects/{pid}/verdicts/orphans")
    def verdict_orphans(pid: str) -> list[dict]:
        """Verdicts whose claim text was rewritten, with the suggested new claim."""
        from texclaim.config import ConfigError
        from texclaim.verdicts import service

        try:
            return service.placements(project(pid).path)
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/projects/{pid}/verdicts/confirm")
    def verdict_confirm(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"target": "K-old", "action": "confirm" | "attach" | "delete", "claim": "K-new"}."""
        from texclaim.config import ConfigError
        from texclaim.verdicts import service
        from texclaim.verdicts import store as vstore

        p = project(pid)
        try:
            return service.resolve(
                p.path, str(body.get("target") or ""), str(body.get("action") or ""),
                body.get("claim") or None,
            )  # fmt: skip
        except (service.SelectorError, vstore.VerdictError) as e:
            raise _verdict_error(e) from e
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e

    # ---- dependency links ----------------------------------------------------------------------
    @app.get("/api/projects/{pid}/links")
    def get_links(pid: str) -> dict:
        """Links between claims (`dependent` rests on `premise`): automatic ones (active or
        suggested) with your edits applied, rejected pairs, and edits whose claims were rewritten
        (`orphans`)."""
        r = report(project(pid))
        if r is None:
            raise HTTPException(404, "no report yet; run a check first")
        return {"links": r.get("links") or [], "orphans": r.get("link_orphans") or []}

    @app.put("/api/projects/{pid}/links")
    def put_link(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"action": "add" | "confirm" | "reject" | "clear", "dependent": "K-..." | "L88",
        "premise": "K-...", "kind": "repeats" | "restates" | "derives" | null, "group": null,
        "note": ""}. Record a link only when the user decides it. The reports are rewritten at
        once, without model calls; the response has `previous` for Undo and `warning` when the
        link closes a cycle."""
        from texclaim.config import ConfigError
        from texclaim.deps import service as ls
        from texclaim.verdicts import service
        from texclaim.verdicts import store as vstore

        p = project(pid)
        try:
            out = ls.edit(
                p.path, str(body.get("action") or ""), str(body.get("dependent") or ""),
                str(body.get("premise") or ""), kind=body.get("kind") or None,
                group=body.get("group") or None, note=str(body.get("note") or "")[:2000],
            )  # fmt: skip
        except (service.SelectorError, vstore.VerdictError, ls.LinkError) as e:
            raise _verdict_error(e) from e
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e
        return {**out, **after_change(p)}

    @app.post("/api/projects/{pid}/links/detect")
    def detect_links(pid: str, body: Annotated[dict | None, Body()] = None) -> dict:
        """Recompute the automatic links from the last check (free). {"llm": true} also asks
        the project's model (calls it; answers are cached)."""
        from texclaim.config import ConfigError, load_settings
        from texclaim.deps import service as ls

        p = project(pid)
        job = jobs.current(p.id)
        if job and job.state == "running":
            raise HTTPException(409, "a check is running")
        try:
            settings = load_settings(p.path, cli=p.settings.overrides())
            return ls.detect(p.path, settings, llm=bool((body or {}).get("llm")))
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/projects/{pid}/links/verify")
    def verify_links(pid: str, body: Annotated[dict | None, Body()] = None) -> dict:
        """Check the automatic links blind with the project's model (or {"model": "..."}),
        {"checks": 1-3} independent checks per link (default 2), {"models": ["check 1", "check 2",
        "tie-break or check 3"]} one model per check ("" = the check model) and {"tiebreak":
        true|false} (the project's settings otherwise). Calls the model; answers are
        cached, so unchanged links cost nothing. Verified links cascade when the check model is
        measured (else they stay suggested, `unmeasured`), links every check rejects get status
        rejected (origin auto), the rest stay suggested. Waits for the checks; the web app uses
        POST /links/check (a background job). Returns counts and `verify` (verified, rejected,
        unsure, unmeasured, calls, cached, cost)."""
        from texclaim.config import ConfigError, load_settings
        from texclaim.deps import service as ls

        p = project(pid)
        job = jobs.current(p.id)
        if job and job.state == "running":
            raise HTTPException(409, "a check is running")
        body = body or {}
        checks = body.get("checks")
        models = body.get("models")
        if models is not None and (not isinstance(models, list) or len(models) > 3 or any(
                m is not None and not isinstance(m, str) for m in models)):  # fmt: skip
            raise HTTPException(422, "models must list at most 3 model names")
        tiebreak = body.get("tiebreak")
        try:
            settings = load_settings(p.path, cli=p.settings.overrides())
            out = ls.detect(p.path, settings, verify=True, model=body.get("model") or None,
                            checks=int(checks) if checks is not None else None,
                            models=None if models is None else [m or "" for m in models],
                            tiebreak=None if tiebreak is None else bool(tiebreak))  # fmt: skip
        except (TypeError, ValueError) as e:
            raise HTTPException(422, "checks must be 1, 2 or 3") from e
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        return {**out, **after_change(p)}

    @app.get("/api/projects/{pid}/links/estimate")
    def links_estimate(pid: str, model: str | None = None, checks: int | None = None) -> dict:
        """What "Check links" would do now, without model calls: `links`, `calls` (requests),
        `cached`, `cost_usd`/`billing`, `minutes`, `agent` (for subscriptions), `model`,
        `usable` (false with no model or the demo) and `measured` (whether links the checks
        verify will pass verdicts on, or wait for you to confirm them)."""
        from texclaim.config import ConfigError, load_settings
        from texclaim.deps import service as ls

        p = project(pid)
        try:
            settings = ls.with_checks(load_settings(p.path, cli=p.settings.overrides()),
                                      model, checks)  # fmt: skip
            return ls.links_estimate(p.path, settings)
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/projects/{pid}/links/check")
    def check_links(pid: str, body: Annotated[dict | None, Body()] = None) -> dict:
        """ "Check links": the blind link checks as a background job (`kind` "links"; follow it
        with GET /events, stop it with POST /runs/cancel). {"model": null, "checks": null}.
        409 while another run is going; 400 with no model or the demo."""
        from texclaim.config import ConfigError, load_settings
        from texclaim.deps import service as ls

        p = project(pid)
        body = body or {}
        try:
            checks = int(body["checks"]) if body.get("checks") is not None else None
        except (TypeError, ValueError) as e:
            raise HTTPException(422, "checks must be 1, 2 or 3") from e
        try:
            settings = ls.with_checks(load_settings(p.path, cli=p.settings.overrides()),
                                      body.get("model") or None, checks)  # fmt: skip
            ls.usable_check_model(settings)
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        try:
            job = jobs.start_links(p, model=body.get("model") or None, checks=checks)
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        return job.snapshot()

    # ---- folders of documents (phase 27) -----------------------------------------------------
    def corpus_settings(p: Project):
        from texclaim.config import load_settings
        from texclaim.corpus.service import with_recorded_folders

        return with_recorded_folders(p.path, load_settings(p.path, cli=p.settings.overrides()))

    def library(p: Project):
        from texclaim.config import ConfigError
        from texclaim.corpus.service import open_library

        settings = corpus_settings(p)
        if not settings.corpus.folders:
            raise HTTPException(404, "no folder of documents is attached to this project")
        try:
            return settings, open_library(p.path, settings)
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/projects/{pid}/corpus")
    def get_corpus(pid: str) -> dict:
        """The attached folders: index location (it stores extracted text), coverage, the
        documents with date, version and precedence, unreadable files, ties to settle."""
        from texclaim.corpus import privacy
        from texclaim.corpus.match import load_state
        from texclaim.corpus.service import coverage, documents_json, folders_json

        p = project(pid)
        settings = corpus_settings(p)
        out = {"folders": [], "documents": [], "coverage": {}, "ties": [], "stores_text": True,
               "allowed_providers": settings.privacy.allowed_providers,
               "tool_cli_consent": settings.privacy.tool_cli_consent}  # fmt: skip
        if not settings.corpus.folders:
            return out
        try:
            _s, lib = library(p)
        except HTTPException as e:
            return {**out, "error": e.detail,
                    "folders": [f.model_dump() for f in settings.corpus.folders]}  # fmt: skip
        try:
            out.update(folders=folders_json(lib, settings) + [
                {"path": m, "indexed": False} for m in lib.missing],
                documents=documents_json(lib), coverage=coverage(lib),
                ties=load_state(p.path).get("ties", []))  # fmt: skip
        finally:
            lib.close()
        try:
            out["privacy_notice"] = privacy.check(settings)
        except Exception as e:  # noqa: BLE001 - shown, the run refuses later
            out["privacy_error"] = str(e)
        return out

    @app.post("/api/projects/{pid}/corpus/index")
    def index_corpus(pid: str) -> dict:
        """Index the attached folders now, as a background job (kind "index"; follow /events:
        `index` events carry done, total and the file read)."""
        p = project(pid)
        if not corpus_settings(p).corpus.folders:
            raise HTTPException(400, "no folder of documents is attached to this project")
        try:
            return jobs.start_index(p).snapshot()
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

    @app.put("/api/projects/{pid}/corpus/documents")
    def put_document(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"document": "evidence/x.pdf", "changes": {"date": "2024-03", "version": null,
        "authoritative": true, "exclude": false, "supersedes": ["evidence/old.pdf"]}}; null
        removes your value. Only when the user decides it."""
        from texclaim.config import ConfigError
        from texclaim.corpus.service import set_document

        p = project(pid)
        _s, lib = library(p)
        try:
            rec = set_document(p.path, lib, str(body.get("document") or ""),
                               dict(body.get("changes") or {}))  # fmt: skip
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        finally:
            lib.close()
        return {"document": body.get("document"), "record": rec}

    @app.put("/api/projects/{pid}/corpus/matches")
    def put_match(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"key": "smith2020", "document": "evidence/x.pdf"} (null forgets the choice)."""
        from texclaim.config import ConfigError
        from texclaim.corpus.match import set_match

        p = project(pid)
        _s, lib = library(p)
        try:
            set_match(p.path, lib, str(body.get("key") or ""), body.get("document") or None)
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        finally:
            lib.close()
        return {"key": body.get("key"), "document": body.get("document")}

    @app.get("/api/projects/{pid}/attributions")
    def get_attributions(pid: str) -> dict:
        """What the last check found (phase 28): attributions with the source each names (ties
        and candidates), quotations with where they were said, the transcripts' speakers, the
        targets one can choose, and your attribution map and speaker names."""
        from texclaim.quotes.mapping import view

        return view(project(pid).path)

    @app.put("/api/projects/{pid}/attributions/map")
    def put_attribution(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"phrase": "the council", "target": "key:lnk-ab12cd" | "doc:sources/x.pdf" |
        "speaker:Ana Ruiz" | "none"}; a null target forgets the choice. Used by the next check.
        Only when the user decides it."""
        from texclaim.config import ConfigError
        from texclaim.quotes.mapping import set_mapping

        p = project(pid)
        try:
            rec = set_mapping(p.path, str(body.get("phrase") or ""), body.get("target"))
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        return {"phrase": body.get("phrase"), "record": rec}

    @app.put("/api/projects/{pid}/attributions/speakers")
    def put_speaker(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"transcript": "sources/x.vtt" (or "*"), "label": "Speaker 3", "name": "Ana Ruiz"};
        a null name forgets it. Used by the next check. Only when the user decides it."""
        from texclaim.config import ConfigError
        from texclaim.quotes.mapping import set_speaker

        p = project(pid)
        try:
            ref = set_speaker(p.path, str(body.get("transcript") or ""),
                              str(body.get("label") or ""), body.get("name") or None)  # fmt: skip
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        return {"transcript": ref, "label": body.get("label"), "name": body.get("name")}

    @app.get("/api/projects/{pid}/corpus/search")
    def search_corpus(pid: str, q: str, limit: int = 20) -> list[dict]:
        from texclaim.corpus.cli import search
        from texclaim.corpus.service import ref_of

        p = project(pid)
        _s, lib = library(p)
        try:
            out = []
            for f in lib.folders:
                for h in search(f.corpus, q, min(max(limit, 1), 100)):
                    out.append({**h, "ref": ref_of(f.path, h["path"]), "folder": f.path})
        finally:
            lib.close()
        out.sort(key=lambda h: (-h["score"], h["chunk_id"]))
        return out[:limit]

    @app.get("/api/projects/{pid}/corpus/view")
    def document_view(pid: str, document: str) -> dict:
        """What one document supports, partly supports or contradicts (from the last report)."""
        from texclaim.corpus.report import document_view as view

        r = report(project(pid))
        if r is None:
            raise HTTPException(404, "no report yet; run a check first")
        return view(r, document)

    @app.post("/api/projects/{pid}/corpus/forget")
    def forget_corpus(pid: str, body: Annotated[dict, Body()]) -> dict:
        """{"path": "evidence"}: delete that folder's index (its extracted text)."""
        from texclaim.corpus.index import forget
        from texclaim.corpus.service import folder_root

        p = project(pid)
        path = str(body.get("path") or "")
        if path not in {f.path for f in corpus_settings(p).corpus.folders}:
            raise HTTPException(404, "no such attached folder")
        j = jobs.current(pid)
        if j and j.state == "running":
            raise HTTPException(409, "a run is in progress for this project")
        return {"deleted": forget(folder_root(p.path, path))}

    @app.get("/api/projects/{pid}/matrix.{fmt}")
    def download_matrix(pid: str, fmt: str) -> Response:
        """The evidence matrix: claim, verdict, document, location, quote, reviewer, date."""
        from texclaim.corpus.report import matrix_csv, matrix_xlsx

        p = project(pid)
        r = report(p)
        if r is None:
            raise HTTPException(404, "no report yet; run a check first")
        lang = (r.get("run") or {}).get("report_language") or "en"
        name = f"{_slug(p.name)}_evidence_matrix.{fmt}"
        if fmt == "xlsx":
            body, media = (
                matrix_xlsx(r, lang),
                ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            )
        elif fmt == "csv":
            body, media = matrix_csv(r, lang), "text/csv; charset=utf-8"
        else:
            raise HTTPException(400, "format must be xlsx or csv")
        return Response(
            body,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/projects/{pid}/corrections.bib")
    def download_corrections(pid: str) -> Response:
        """Suggested .bib corrections from the last check; the user's .bib is never changed."""
        from texclaim.reporting.integrity import corrections_bib

        p = project(pid)
        items = (report(p) or {}).get("bib_corrections") or []
        if not items:
            raise HTTPException(404, "no corrections to suggest")
        name = f"{_slug(p.name)}_corrections.bib"
        return Response(
            corrections_bib(items),
            media_type="application/x-bibtex; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/projects/{pid}/report.{fmt}")
    def download_report(pid: str, fmt: str) -> Response:
        from texclaim.reporting.write import REPORT_JSON, REPORT_MD, convert_report

        p = project(pid)
        md = p.path / REPORT_MD
        if not md.exists():
            raise HTTPException(404, "no report yet; run a check first")
        name = f"{_slug(p.name)}_texclaim_report.{fmt}"
        if fmt == "md":
            from texclaim.reporting.write import strip_local_links

            return Response(
                strip_local_links(md.read_text(encoding="utf-8")),
                media_type="text/markdown",
                headers={"Content-Disposition": f'attachment; filename="{name}"'},
            )
        if fmt == "json":
            return FileResponse(p.path / REPORT_JSON, media_type="application/json", filename=name)
        if fmt in ("html", "docx"):
            try:
                out = convert_report(md, fmt)
            except Exception as e:  # noqa: BLE001
                raise HTTPException(500, f"conversion failed: {e}") from e
            media = (
                "text/html"
                if fmt == "html"
                else ("application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            )
            return FileResponse(out, media_type=media, filename=name)
        raise HTTPException(400, "format must be md, json, html or docx")

    @app.get("/api/projects/{pid}/document")
    def document(pid: str) -> dict:
        p = project(pid)
        try:
            return _document(p)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, str(e)) from e

    @app.get("/api/projects/{pid}/figures")
    def figures(pid: str) -> list[dict]:
        """The manuscript's figures from the last check (number, caption, render status)."""
        p = project(pid)
        if not (p.path / ".texclaim" / "state.db").exists():
            return []
        from texclaim.figures.service import figure_info, figure_rows

        with _state(p) as (conn, _cache):
            return [figure_info(r) for r in figure_rows(conn)]

    @app.get("/api/projects/{pid}/figures/{sha}.png")
    def figure_image(pid: str, sha: str) -> Response:
        """A rendered figure: only a PNG this project's figures table names, read from the
        project's render folder (.texclaim/figures), never another path."""
        import re as _re

        p = project(pid)
        if not _re.fullmatch(r"[0-9a-f]{64}", sha):
            raise HTTPException(404, "no such figure")
        if not (p.path / ".texclaim" / "state.db").exists():
            raise HTTPException(404, "no such figure")
        from texclaim.figures.service import figure_rows, png_path

        with _state(p) as (conn, _cache):
            row = next((r for r in figure_rows(conn) if r["png_sha"] == sha), None)
        f = png_path(p.path, row) if row is not None else None
        if f is None:
            raise HTTPException(404, "no such figure")
        return FileResponse(f, media_type="image/png",
                            headers={"Cache-Control": "private, max-age=86400"})  # fmt: skip

    @app.get("/api/projects/{pid}/graph")
    def graph(pid: str, rebuild: bool = False) -> dict:
        from texclaim.graph.build import build_graph_for, load_graph

        p = project(pid)
        g = None if rebuild else load_graph(p.path)
        if g is None:
            if not (p.path / ".texclaim" / "state.db").exists():
                raise HTTPException(404, "no results yet; run a check first")
            g = build_graph_for(p.path, title=p.name)
        return g

    # ---- sources -----------------------------------------------------------------------------
    @app.get("/api/projects/{pid}/sources")
    def sources(pid: str) -> list[dict]:
        p = project(pid)
        r = report(p)
        if r is None:
            return []
        counts: dict[str, dict[str, int]] = {}
        for u in r["units"]:
            c = counts.setdefault(u["bib_key"], {})
            v = u.get("effective_verdict") or u["verdict"]
            c[v] = c.get(v, 0) + 1
        out = []
        with _state(p) as (conn, cache):
            from texclaim.sources.files import source_file

            for s in r["sources"]:
                if s["bib_key"].startswith("@"):
                    continue
                try:
                    info = source_file(conn, cache, s["bib_key"])
                    kind, landing, doi = info.kind, info.landing_page, info.doi_url
                except KeyError:
                    kind, landing, doi = "none", None, None
                row = conn.execute(
                    "SELECT title, year, authors_json FROM references_catalog WHERE bib_key=?",
                    (s["bib_key"],),
                ).fetchone()
                authors = json.loads(row["authors_json"] or "[]") if row else []
                out.append({
                    **s, "file_kind": kind, "landing_page": landing, "doi_url": doi,
                    "title": row["title"] if row else None, "year": row["year"] if row else None,
                    "authors": [a.get("last") or a.get("first") for a in authors][:6],
                    "verdicts": counts.get(s["bib_key"], {}),
                })  # fmt: skip
        return out

    @app.get("/api/projects/{pid}/sources/{key}/file")
    def source_download(pid: str, key: str, download: bool = Query(False)) -> Response:
        p = project(pid)
        with _state(p) as (conn, cache):
            from texclaim.sources.files import source_file

            try:
                info = source_file(conn, cache, key)
            except KeyError as e:
                raise HTTPException(404, "unknown key") from e
        disp = "attachment" if download else "inline"
        if info.kind == "pdf" and info.path:
            return FileResponse(
                info.path, media_type="application/pdf", filename=info.filename,
                content_disposition_type=disp,
            )  # fmt: skip
        if info.text is not None:
            return PlainTextResponse(
                info.text,
                headers={"Content-Disposition": f'{disp}; filename="{info.filename}"'},
            )
        raise HTTPException(404, "no file for this work; upload its PDF")

    @app.post("/api/projects/{pid}/sources/{key}/pdf")
    async def source_upload(pid: str, key: str, file: Annotated[UploadFile, File()]) -> dict:
        from texclaim.sources.files import safe_name

        p = project(pid)
        data = await file.read()
        if not data.startswith(b"%PDF-"):
            raise HTTPException(400, "the file is not a PDF")
        try:
            import io as _io

            from pypdf import PdfReader

            reader = PdfReader(_io.BytesIO(data))
            text = "".join((p.extract_text() or "") for p in reader.pages[:5])
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, "the PDF could not be read; it may be damaged") from e
        if len(text.strip()) < 200:
            raise HTTPException(
                400, "the PDF has no extractable text (scanned?); texclaim cannot read it"
            )
        from texclaim.config import load_settings

        d = p.path / (load_settings(p.path).pdf_dirs or ["papers"])[0]
        d.mkdir(parents=True, exist_ok=True)
        dest = d / f"{safe_name(key)}.pdf"
        dest.write_bytes(data)
        return {"saved": dest.relative_to(p.path).as_posix(), "hint": "run the check again"}

    @app.get("/api/projects/{pid}/sources.zip")
    def sources_zip(pid: str) -> Response:
        p = project(pid)
        buf = io.BytesIO()
        with _state(p) as (conn, cache):
            from texclaim.sources.files import source_file

            keys = [r[0] for r in conn.execute("SELECT bib_key FROM references_catalog")]
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for k in keys:
                    if k.startswith("@"):  # the manuscript and its figures
                        continue
                    info = source_file(conn, cache, k)
                    if info.kind == "pdf" and info.path:
                        zf.write(info.path, info.filename)
                    elif info.text is not None and info.filename:
                        zf.writestr(info.filename, info.text)
        return Response(
            buf.getvalue(), media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{_slug(p.name)}_sources.zip"'},
        )  # fmt: skip

    # ---- SPA -----------------------------------------------------------------------------
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Response:
        if path.startswith("api/"):
            raise HTTPException(404, "not found")
        f = (STATIC / path).resolve()
        if path and f.is_file() and STATIC.resolve() in f.parents:
            return FileResponse(f)
        index = STATIC / "index.html"
        if index.exists():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return HTMLResponse(
            "<h1>texclaim</h1><p>The web UI is not built. Run <code>make web</code>.</p>"
        )

    @app.exception_handler(ProjectError)
    async def project_error(_req, exc: ProjectError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    return app


# ---- helpers ---------------------------------------------------------------------------------
async def _store_uploads(folder: Path, files: list[UploadFile]) -> list[str]:
    stored: list[str] = []
    total = 0
    for f in files:
        data = await f.read()
        total += len(data)
        if total > MAX_UPLOAD_BYTES:
            raise ProjectError("upload too large (200 MB max)")
        stored += add_file(folder, f.filename or "upload", data)
    return stored


NO_MANUSCRIPT = (
    "No manuscript found. Upload a LaTeX file with \\documentclass (plus its .bib), "
    "a Markdown (.md), Word (.docx), OpenDocument (.odt), RTF, EPUB, HTML or text (.txt) file, "
    "or a PDF with a text layer on its own."
)


def _corpus_folders(p: Project, folders: list) -> list[dict]:
    """Validate the attached folders: an existing directory (absolute, or relative to the
    project), not the project folder itself, privacy confidential or public."""
    out = []
    for f in folders or []:
        if isinstance(f, str):
            f = {"path": f}
        path = str((f or {}).get("path") or "").strip()
        if not path:
            continue
        privacy = (f or {}).get("privacy") or "public"
        if privacy not in ("confidential", "public"):
            raise HTTPException(400, "privacy must be confidential or public")
        root = Path(path).expanduser()
        root = (root if root.is_absolute() else p.path / root).resolve()
        if not root.is_dir():
            raise HTTPException(400, f"folder not found: {path}")
        if root == p.path.resolve():
            raise HTTPException(400, "the folder of documents cannot be the project folder "
                                "itself; use a subfolder")  # fmt: skip
        out.append({"path": path, "privacy": privacy})
    return out


def _single_pdf(folder: Path, stored: list[str]) -> str | None:
    """The one top-level PDF of an upload that has no other manuscript."""
    from texclaim import formats

    pdfs = [s for s in stored if s.lower().endswith(".pdf") and "/" not in s]
    if len(pdfs) != 1:
        return None
    try:
        kind, doc = formats.detect(folder, None)
        if kind != "latex" or doc is not None:
            return None
        from texclaim.parser.root_finder import tex_files

        return None if tex_files(folder) else pdfs[0]
    except Exception:  # noqa: BLE001 - several candidates etc.: not a lone PDF
        return None


def _url_name(url: str) -> str:
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    tail = [s for s in parts.path.split("/") if s]
    return (tail[-1] if tail else parts.hostname or "article")[:80]


def _several(folder: Path) -> bool:
    """Whether the folder holds several manuscript documents and no single one is the main file
    (phase 30: such a project checks them all)."""
    from texclaim import documents, formats
    from texclaim.config import ConfigError
    from texclaim.parser.root_finder import find_root

    try:
        kind, _doc = formats.detect(folder, None)
        if kind == "latex":
            find_root(folder, None)
        return False
    except ConfigError as e:
        if "several candidate" not in str(e):
            return False
    try:
        return len(documents.discover(folder)) >= 2
    except ConfigError:
        return False


def _set_documents(p: Project, value: list[str] | None, ws=None) -> None:
    """The documents of a project, in its web settings and in .texclaim/documents.json (so the
    CLI, rebuilt reports and the stale marker read the same documents)."""
    from texclaim import documents

    value = [str(x) for x in value] if value else None
    if value:
        documents.expand(p.path, value)
    (ws or p.settings).documents = value
    documents.save_choice(p.path, value)


def _manuscript_problem(folder: Path, main: str | None = None) -> str | None:
    from texclaim import formats
    from texclaim.config import ConfigError
    from texclaim.parser.root_finder import find_root

    try:
        kind, doc = formats.detect(folder, main)
        if kind == "latex":
            find_root(folder, main)
        elif doc is None:
            return NO_MANUSCRIPT
        else:
            formats.prepare(folder, main)  # converts with pandoc: catches damaged files
    except ConfigError as e:
        msg = str(e)
        if "pandoc failed" in msg:
            return (
                "The manuscript file could not be read; it may be damaged. "
                "Open and save it again in its editor and upload it again."
            )
        if "no text layer" in msg or "PDF could not be read" in msg:
            return f"The PDF cannot be used as the manuscript: {msg}."
        if "no root .tex" in msg:
            return NO_MANUSCRIPT
        if "several candidate" in msg:
            return (
                "Several possible main files: "
                + msg.split(":", 1)[-1].strip()
                + ". Check them all as one project (Settings → Documents), or set the main file "
                "in Settings."
            )
        return msg
    return None


def _guess_name(stored: list[str]) -> str | None:
    for ext in (".tex", ".md", ".docx", ".odt", ".rtf", ".epub", ".html", ".htm", ".txt", ".pdf"):
        for s in stored:
            if s.lower().endswith(ext) and "/" not in s:
                return Path(s).stem
    return None


def _slug(name: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")[:60] or "paper"


def _nest(flat: dict) -> dict:
    out: dict = {}
    for k, v in flat.items():
        if v is None:
            continue
        cur = out
        *parents, leaf = k.split(".")
        for x in parents:
            cur = cur.setdefault(x, {})
        cur[leaf] = v
    return out


def _summary(r: dict) -> dict:
    from collections import Counter

    def shown(u: dict) -> str:  # a person's verdict when set, else the model's
        return u.get("effective_verdict") or u["verdict"]

    verdicts = Counter(shown(u) for u in r["units"])
    internal = Counter(shown(u) for u in r["units"] if u.get("claim_origin") == "internal")
    run = r["run"]
    return {
        "verdicts": dict(verdicts),
        "internal": dict(internal),
        "findings": sum(
            1 for f in r["findings"] if f.get("kind") == "unit" and not f.get("suppressed")
        ),
        "finding_verdicts": dict(
            Counter(
                shown(f)
                for f in r["findings"]
                if f.get("kind") == "unit" and not f.get("suppressed")
            )
        ),
        "units": len(r["units"]),
        "contradictions": sum(
            1 for f in r["findings"] if f.get("kind") == "contradiction" and not f.get("suppressed")
        ),
        "claims": run["counts"]["claims"],
        "cost": run["llm_cost_usd"],
        "models": run["models"],
        "finished": run["finished_at"],
        "sources": run["source_coverage"],
    }


class _state:
    def __init__(self, p: Project) -> None:
        self.p = p

    def __enter__(self):
        from texclaim import paths
        from texclaim.db.state_store import open_db
        from texclaim.sources.global_cache import GlobalCache

        if not paths.paper_db_path(self.p.path).exists():
            raise HTTPException(404, "no results yet; run a check first")
        self.conn = open_db(self.p.path)
        self.cache = GlobalCache(paths.global_cache_dir())
        return self.conn, self.cache

    def __exit__(self, *exc) -> None:
        self.cache.close()
        self.conn.close()


def _outline(p: Project) -> dict:
    from collections import Counter

    from texclaim import formats
    from texclaim.config import load_settings

    settings = load_settings(p.path, cli=p.settings.overrides())
    fmt, parsed, profile = formats.parse(p.path, settings, write_profile=False)
    formats.remap(fmt, parsed)
    sections: dict[str, dict] = {}
    roles = Counter()
    for c in parsed.claims:
        if c.origin == "uncited":  # inventory only (table rows): never checked
            continue
        top = (c.section_path or "").split(" > ")[0] or ("Abstract" if c.role == "abstract" else "")
        if not top:
            top = "Front matter"
        if c.document:  # a multi-document project: sections of each document
            top = f"{c.document} \u203a {top}"
        s = sections.setdefault(top, {"title": top, "cited": 0, "internal": 0, "role": c.role})
        s["cited" if c.origin == "cited" else "internal"] += 1
        if c.role:
            roles[c.role] += 1
    keys = sorted({k.bib_key for c in parsed.claims for k in c.citations
                   if not k.bib_key.startswith("@")})  # fmt: skip
    multi = fmt.kind == "multi"
    return {
        "kind": fmt.kind,
        "profile": profile,
        "main": None if multi else (fmt.original or parsed.root),
        "documents": [
            {"document": d.document, "kind": d.kind, "unit_label": d.unit_label} for d in fmt.docs
        ]
        if multi
        else [],
        "unit_label": fmt.unit_label,
        "sections": list(sections.values()),
        "roles": dict(roles),
        "cited_claims": sum(1 for c in parsed.claims if c.origin == "cited"),
        "internal_candidates": sum(1 for c in parsed.claims if c.origin == "internal"),
        "keys": keys,
        "diagnostics": [
            {"code": d.code, "detail": d.detail, "file": d.file, "line": d.line}
            for d in parsed.diagnostics[:50]
        ],
    }


def _document(p: Project) -> dict:
    """Manuscript text for the document view: one entry per file, with lines or paragraphs (in a
    multi-document project, every document's files)."""
    from texclaim import documents
    from texclaim.config import load_settings

    settings = load_settings(p.path, cli=p.settings.overrides())
    docs = documents.resolve(p.path, settings)
    if docs:
        files = []
        for d in docs:
            files += _document_files(p, d)["files"]
        return {"kind": "multi", "files": files, "documents": docs}
    return _document_files(p, p.settings.main)


def _document_files(p: Project, main: str | None) -> dict:
    from texclaim import formats
    from texclaim.parser.root_finder import find_root

    kind, doc = formats.detect(p.path, main)
    files = []
    if kind == "docx" and doc is not None:
        md = formats.docx_to_markdown(doc)
        files.append({
            "path": doc.relative_to(p.path).as_posix(), "unit": "paragraph",
            "lines": [re.sub(r"^#{1,6}\s+", "", p) for p in formats._paragraphs(md)],
        })  # fmt: skip
    elif kind in ("odt", "rtf", "epub", "html", "txt", "pdf") and doc is not None:
        prep = formats.prepare(p.path, main)  # the same units the locations use
        files.append({
            "path": doc.relative_to(p.path).as_posix(), "unit": prep.unit_label,
            "lines": prep.units, "meta": prep.meta,
        })  # fmt: skip
    elif kind == "markdown" and doc is not None:
        text = doc.read_text(encoding="utf-8-sig", errors="replace")
        files.append({
            "path": doc.relative_to(p.path).as_posix(), "unit": "line",
            "lines": text.splitlines(),
        })  # fmt: skip
    else:
        from texclaim.parser.latex_graph import build_graph

        root = find_root(p.path, main)
        for f in build_graph(p.path, root).files:
            files.append({"path": f.path, "unit": "line", "lines": f.text.splitlines()})
    return {"kind": kind, "files": files}


def _vision_info() -> dict:
    """Which model reads figures by default, and why none does (Settings page)."""
    from texclaim.config import load_settings
    from texclaim.verifier import vision

    try:
        s = load_settings(None)
        name, why = vision.resolve(s)
    except Exception as e:  # noqa: BLE001 - shown, never fatal
        return {"model": None, "why": str(e)[:200]}
    return {"model": name, "why": why}
