"""Typer command-line interface (PLAN §12)."""

from __future__ import annotations

import contextlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Annotated

import typer

import texclaim

app = typer.Typer(
    name="texclaim",
    help="Check that cited statements in a LaTeX manuscript are supported by their sources.",
    no_args_is_help=True,
    add_completion=False,
)
cache_app = typer.Typer(help="Inspect or shrink the global cache.", no_args_is_help=True)
app.add_typer(cache_app, name="cache")
sources_app = typer.Typer(help="Cited works' files.", no_args_is_help=True)
config_app = typer.Typer(
    help="Keys, default model and other global settings (the .env file).", no_args_is_help=True
)
links_app = typer.Typer(
    help="Dependency links between claims: list, add, confirm, reject, kind, reverse, detect, "
    "verify.",
    no_args_is_help=True,
)
app.add_typer(config_app, name="config")
app.add_typer(sources_app, name="sources")
app.add_typer(links_app, name="links")

OFFLINE_HELP = (
    "Don't look up sources or bibliography online. Your text is still sent to the model you "
    "chose; to keep everything on this computer, use a local model."
)
cascade_app = typer.Typer(
    help="How verdicts pass from a statement to those that rest on it: explain, preview.",
    no_args_is_help=True,
)
app.add_typer(cascade_app, name="cascade")
from texclaim.corpus.cli import corpus_app, doc_app  # noqa: E402

app.add_typer(corpus_app, name="corpus")
app.add_typer(doc_app, name="doc")
from texclaim.quotes.cli import attribution_app  # noqa: E402

app.add_typer(attribution_app, name="attribution")

FolderArg = Annotated[Path, typer.Argument(help="Paper folder (default: current directory).")]


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(texclaim.__version__)
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True, help="Show version."),
    ] = False,
) -> None:
    """texclaim."""
    import os

    if not os.environ.get("TEXCLAIM_NO_DOTENV"):
        from texclaim import dotenv

        dotenv.load()


def _fail(msg: str, code: int = 2) -> typer.Exit:
    typer.echo(f"error: {msg}", err=True)
    return typer.Exit(code)


def _open_state(folder: Path):
    from texclaim import paths
    from texclaim.db.state_store import open_db

    if not paths.paper_db_path(folder).exists():
        raise _fail(f"no state in {folder}; run `texclaim check` first")
    return open_db(folder)


# ---- init ---------------------------------------------------------------------------------
def request_openalex_key(email: str) -> str | None:
    """POST /api-keys. The key works once the user clicks the emailed link."""
    import httpx

    r = httpx.post("https://api.openalex.org/api-keys", json={"email": email}, timeout=30)
    if r.status_code // 100 != 2:
        return None
    return r.json().get("api_key") or r.json().get("key")


def store_global_secret(name: str, value: str) -> str:
    """Keyring when available, else the global config at mode 0600. Returns where it went."""
    import tomllib

    import tomli_w

    from texclaim import paths
    from texclaim.config import KEYRING_SERVICE

    try:
        import keyring

        keyring.set_password(KEYRING_SERVICE, name, value)
        return "the OS keyring"
    except Exception:  # noqa: BLE001 - no keyring installed or no backend
        pass
    p = paths.global_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = tomllib.loads(p.read_text()) if p.exists() else {}
    data.setdefault("secrets", {})[name] = value
    p.write_text(tomli_w.dumps(data), encoding="utf-8")
    p.chmod(0o600)
    return str(p)


@app.command()
def init(
    folder: FolderArg = Path("."),
    openalex_key: Annotated[
        bool | None,
        typer.Option("--openalex-key/--no-openalex-key", help="Request a free OpenAlex key."),
    ] = None,
) -> None:
    """Create .texclaim/ with config and .gitignore, detect the root file."""
    from texclaim.config import ConfigError, resolve_secret
    from texclaim.init_project import init_paper
    from texclaim.parser.root_finder import find_root

    if not folder.is_dir():
        raise _fail(f"not a directory: {folder}")
    created = init_paper(folder)
    for f in created:
        typer.echo(f"created {f}")
    if not created:
        typer.echo("already initialised")
    try:
        typer.echo(f"root file: {find_root(folder).relative_to(folder.resolve())}")
    except ConfigError as e:
        typer.echo(f"note: {e}")
    ask = openalex_key
    if ask is None:
        ask = sys.stdin.isatty() and not resolve_secret("openalex_api_key")
        ask = ask and typer.confirm("Request a free OpenAlex API key (raises daily limits)?")
    if ask:
        email = typer.prompt("Your email (OpenAlex sends an activation link)")
        key = request_openalex_key(email)
        if key is None:
            typer.echo("could not obtain a key; texclaim works without one", err=True)
        else:
            where = store_global_secret("openalex_api_key", key)
            typer.echo(f"key stored in {where}; click the emailed link to activate it")


# ---- check --------------------------------------------------------------------------------
@app.command()
def check(
    folder: FolderArg = Path("."),
    main_file: Annotated[
        str | None,
        typer.Option(
            "--main",
            help="The manuscript: root .tex, a .md/.docx/.odt/.rtf/.epub/.html/.txt/.pdf file, "
            "or a web page's https:// address (fetched once; the copy is kept).",
        ),
    ] = None,
    all_documents: Annotated[
        bool,
        typer.Option(
            "--all",
            help="A multi-document project: check every manuscript document of the folder, each "
            "against its own text and the others' best passages (remembered for the project).",
        ),
    ] = False,
    document: Annotated[
        list[str] | None,
        typer.Option(
            "--document",
            help="A multi-document project: check these documents (repeat; glob patterns "
            "allowed); remembered for the project.",
        ),
    ] = None,
    model: Annotated[str | None, typer.Option("--model", help="LiteLLM model string.")] = None,
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Prefer the environment.")
    ] = None,
    openalex_api_key: Annotated[str | None, typer.Option("--openalex-api-key")] = None,
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            help="auto | academic | report | compliance | contract | news | statistics "
            "(remembered for the project).",
        ),
    ] = None,
    against: Annotated[
        str | None,
        typer.Option(
            "--against",
            help="A reference document (contract.pdf, a .docx, .md, .txt, .html …): every "
            "statement is checked against it.",
        ),
    ] = None,
    corpus: Annotated[
        list[str] | None,
        typer.Option(
            "--corpus",
            help="A folder of documents (evidence) to check the statements against; repeat for "
            "several. Indexed first (incremental).",
        ),
    ] = None,
    corpus_privacy: Annotated[
        str | None,
        typer.Option(
            "--corpus-privacy",
            help="confidential (only allowed providers read it; no web fetching) | public",
        ),
    ] = None,
    allow_tool_cli: Annotated[
        bool,
        typer.Option(
            "--allow-tool-cli",
            help="Let cli:codex or cli:agy (which cannot turn their tools off) read folder "
            "passages.",
        ),
    ] = False,
    fetch_links: Annotated[
        bool | None,
        typer.Option(
            "--fetch-links/--no-fetch-links",
            help="Fetch linked web pages to check the statements that link to them (default: "
            "on for news articles only).",
        ),
    ] = None,
    claim_types: Annotated[
        str | None,
        typer.Option(
            "--claim-types",
            help="Comma-separated claim types to check outside the academic profile: fact, "
            "number, date, quote, entity, definition, obligation, procedure, opinion.",
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Re-verify every unit in scope.")] = False,
    recheck: Annotated[
        str | None,
        typer.Option(
            "--recheck",
            help="flagged | stale-model | cascaded (statements whose premises changed)",
        ),
    ] = None,
    resume: Annotated[
        bool, typer.Option("--resume", help="Continue the last interrupted run.")
    ] = False,
    only_file: Annotated[list[str] | None, typer.Option("--only-file")] = None,
    only_key: Annotated[list[str] | None, typer.Option("--only-key")] = None,
    since: Annotated[
        Path | None,
        typer.Option(
            "--since",
            help="An earlier version's texclaim_report.json (or its folder): check only the "
            "claims that are new or rewritten since then.",
        ),
    ] = None,
    evidence: Annotated[
        str | None, typer.Option("--evidence", help="auto | full | passages")
    ] = None,
    concurrency: Annotated[int | None, typer.Option("--concurrency")] = None,
    max_cost: Annotated[float | None, typer.Option("--max-cost", help="LLM budget in USD.")] = None,
    offline: Annotated[bool, typer.Option("--offline", help=OFFLINE_HELP)] = False,
    pdf_dir: Annotated[list[str] | None, typer.Option("--pdf-dir")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Plan only; no LLM calls.")] = False,
    fail_on: Annotated[
        str | None, typer.Option("--fail-on", help="Comma-separated finding kinds.")
    ] = None,
    report_dir: Annotated[Path | None, typer.Option("--report-dir")] = None,
    report_language: Annotated[
        str | None, typer.Option("--report-language", help="en | es")
    ] = None,
    claim_scope: Annotated[
        str | None,
        typer.Option("--claim-scope", help="auto (model decides) | sentence | two | paragraph"),
    ] = None,
    internal: Annotated[
        bool | None,
        typer.Option(
            "--internal/--no-internal", help="Also check uncited claims against the document."
        ),
    ] = None,
    internal_section: Annotated[
        list[str] | None,
        typer.Option("--internal-section", help="Limit internal checks to these sections."),
    ] = None,
    cache_dir: Annotated[Path | None, typer.Option("--cache-dir")] = None,
    list_uncited: Annotated[bool, typer.Option("--list-uncited")] = False,
    verbose: Annotated[
        bool, typer.Option("-v", "--verbose", help="Debug log in .texclaim/logs/.")
    ] = False,
    watch: Annotated[
        bool,
        typer.Option(
            "--watch",
            help="After the check, keep watching the files and re-check 5 s after each change "
            "(stops at the budget; Ctrl+C to stop).",
        ),
    ] = False,
) -> None:
    """Run the full verification pipeline and write reports."""
    from rich.console import Console

    from texclaim.check import CheckOptions, make_verifier, run_check
    from texclaim.config import ConfigError, load_settings, resolve_secret
    from texclaim.db.state_store import RunLockedError
    from texclaim.logs import setup_logging
    from texclaim.reporting.json_report import fail_matches
    from texclaim.reporting.write import write_reports

    for opt, allowed, name in (
        (recheck, (None, "flagged", "stale-model", "cascaded"), "--recheck"),
        (evidence, (None, "auto", "full", "passages"), "--evidence"),
        (report_language, (None, "en", "es"), "--report-language"),
        (claim_scope, (None, "auto", "sentence", "two", "paragraph"), "--claim-scope"),
        (profile, (None, *PROFILE_CHOICES), "--profile"),
        (corpus_privacy, (None, "confidential", "public"), "--corpus-privacy"),
    ):
        if opt not in allowed:
            raise _fail(f"invalid value for {name}: {opt}")
    if watch and (dry_run or resume or since):
        raise _fail("--watch cannot be combined with --dry-run, --resume or --since")
    if main_file and (all_documents or document):
        raise _fail("--main checks one document; it cannot be combined with --all or --document")
    if all_documents and document:
        raise _fail("use --all or --document, not both")
    docs_choice = ["all"] if all_documents else (list(document) if document else None)
    if api_key or openalex_api_key:
        typer.echo("warning: keys on the command line end up in shell history", err=True)
    setup_logging(folder, verbose)
    console = Console(stderr=True)
    try:
        settings = load_settings(
            folder,
            cli={
                "main": main_file, "model": model, "evidence.strategy": evidence,
                "budget.concurrency": concurrency, "offline": offline or None,
                "pdf_dirs": pdf_dir or None, "report_language": report_language,
                "claim_scope": claim_scope, "internal.enabled": internal,
                "internal.sections": internal_section or None,
                "fail_on": [x.strip() for x in fail_on.split(",")] if fail_on else None,
                "profile": profile,
                "claim_types": [x.strip() for x in claim_types.split(",") if x.strip()]
                if claim_types else None,
                "against": against,
                "links.web_fetch": None if fetch_links is None else (
                    "on" if fetch_links else "off"),
                "corpus.folders": [{"path": d, "privacy": corpus_privacy or "public"}
                                   for d in corpus] if corpus else None,
                "privacy.tool_cli_consent": True if allow_tool_cli else None,
                "documents": docs_choice,
            },
        )  # fmt: skip
        if docs_choice:  # remembered: reports, the stale marker and the web app read it
            from texclaim import documents

            documents.expand(folder, docs_choice, settings)  # a missing file fails here
            documents.save_choice(folder.resolve(), docs_choice)
        if corpus_privacy and not corpus:
            settings = settings.model_copy(update={"corpus": settings.corpus.model_copy(update={
                "folders": [f.model_copy(update={"privacy": corpus_privacy})
                            for f in settings.corpus.folders]})})  # fmt: skip
        privacy_notes: list[str] = []
        if settings.corpus.folders:  # said before any passage leaves the machine
            from texclaim.corpus.privacy import check as privacy_check

            privacy_notes = privacy_check(settings)
            for n in privacy_notes:
                typer.echo(f"warning: {n}", err=True)
        verifier = None if dry_run else make_verifier(settings, api_key)
    except ConfigError as e:
        raise _fail(str(e)) from e

    def once(cost_cap: float | None, first: bool) -> tuple[int, float]:
        """One check and its reports. Returns (exit code, cost)."""
        bar = _ProgressBar(console) if console.is_terminal else None
        if bar:
            bar.start()

        def on_stage(name: str) -> None:
            if bar:
                bar.stage(name)

        def on_index(folder_name: str, p) -> None:
            if bar:
                bar.count(p.done, p.total, f"indexing {folder_name}")

        def on_sources(done: int, total: int) -> None:
            if bar:
                bar.count(done, total)

        def on_plan(queued: int, reused: int) -> None:
            if bar:
                bar.plan(queued, reused)

        def on_result(unit, rec) -> None:
            if bar:
                bar.result(rec.cost_usd or 0.0)

        opts = CheckOptions(
            force=force and first, recheck=recheck if first else None, resume=resume,
            only_files=only_file or [], only_keys=only_key or [],
            since=_since_pairs(since) if since else None,
            concurrency=settings.budget.concurrency, max_cost=cost_cap,
            dry_run=dry_run, cache_dir=cache_dir, on_stage=on_stage, on_index=on_index,
            on_sources=on_sources, on_plan=on_plan, on_result=on_result, on_links=on_sources,
            openalex_key=openalex_api_key or resolve_secret("openalex_api_key"),
        )  # fmt: skip
        try:
            try:
                outcome = run_check(folder, settings, verifier, opts, handle_signals=not watch)
            finally:
                if bar:
                    bar.stop()
        except (ConfigError, RunLockedError) as e:
            if watch and not first:
                typer.echo(f"error: {e}", err=True)
                return 2, 0.0
            raise _fail(str(e)) from e
        parsed = outcome.prepared.parsed
        for d in parsed.diagnostics:
            where = f"{d.file}:{d.line} " if d.file and d.line else ""
            typer.echo(f"{d.severity}: {where}{d.code}: {d.detail}", err=True)
        for n in outcome.notices:
            if n not in privacy_notes:
                typer.echo(f"notice: {n}", err=True)
        if dry_run:
            _dry_run_output(outcome, settings, verifier)
            return 0, 0.0
        q = outcome.queue_result
        typer.echo(
            f"{q.verified} of {len(outcome.queue)} queued units verified "
            f"({outcome.reused} reused, {q.errors} errors, ${q.cost_usd:.4f})"
        )
        md, js, rep = write_reports(
            folder, settings, outcome, report_dir=report_dir, cache_dir=cache_dir,
            list_uncited=list_uncited, report_language=opts.report_language,
        )  # fmt: skip
        typer.echo(f"report: {md}\nreport: {js}")
        if outcome.status == "interrupted":
            typer.echo(
                f"interrupted: {q.verified} of {len(outcome.queue)} units verified; "
                "run the same command to continue",
                err=True,
            )
        if outcome.status == "budget_exhausted":
            typer.echo("budget exhausted; raise --max-cost and run again (or --resume)", err=True)
        if outcome.incomplete:
            return 3, q.cost_usd
        hits = fail_matches(rep, settings.fail_on)
        if hits:
            typer.echo(f"{len(hits)} finding(s) match --fail-on ({', '.join(hits[:5])}...)",
                       err=True)  # fmt: skip
            return 1, q.cost_usd
        return 0, q.cost_usd

    cap = max_cost if max_cost is not None else settings.budget.max_llm_usd_per_run
    code, spent = once(max_cost, True)
    if not watch:
        if code:
            raise typer.Exit(code)
        return
    _watch_loop(folder.resolve(), once, cap, spent)


class _ProgressBar:
    """One line on the terminal: the stage, a bar when the stage has a count, and the cost."""

    def __init__(self, console) -> None:
        from rich.progress import (
            BarColumn,
            MofNCompleteColumn,
            Progress,
            SpinnerColumn,
            TextColumn,
            TimeElapsedColumn,
        )  # fmt: skip

        self.p = Progress(
            SpinnerColumn(), TextColumn("{task.description}"), BarColumn(),
            MofNCompleteColumn(), TextColumn("{task.fields[extra]}"), TimeElapsedColumn(),
            console=console, transient=True,
        )  # fmt: skip
        self.task = self.p.add_task("starting", total=None, extra="")
        self.name = "starting"
        self.cost = 0.0

    def start(self) -> None:
        self.p.start()

    def stop(self) -> None:
        self.p.stop()

    def stage(self, name: str) -> None:
        self.name = name
        if name == "verify" and self.p.tasks[0].total:  # the plan already set the count
            self.p.update(self.task, description=name)
            return
        self.p.remove_task(self.task)  # rich keeps an old total on update(total=None)
        self.task = self.p.add_task(name, total=None, extra="")

    def count(self, done: int, total: int, label: str | None = None) -> None:
        self.p.update(self.task, description=label or self.name, total=total, completed=done)

    def plan(self, queued: int, reused: int) -> None:
        self.cost = 0.0
        self.p.update(self.task, total=queued or None, completed=0,
                      extra=f"{reused} reused" if reused else "")  # fmt: skip

    def result(self, cost: float) -> None:
        self.cost += cost
        self.p.update(self.task, advance=1, extra=f"${self.cost:.4f}")


def _watch_loop(folder: Path, once, cap: float | None, spent: float) -> None:
    """--watch: re-check 5 s after the files stop changing, until the budget is spent."""
    from texclaim import watch as w

    budget = w.Budget(cap)
    budget.add(spent)
    snap = w.snapshot(folder)
    typer.echo(f"watching {len(snap)} files in {folder} (Ctrl+C to stop)", err=True)
    try:
        while not budget.exhausted:
            got = w.wait_for_change(folder, snap)
            if got is None:
                break
            snap, paths_changed = got
            shown = ", ".join(paths_changed[:5]) + ("…" if len(paths_changed) > 5 else "")
            typer.echo(f"changed: {shown}; checking again", err=True)
            _code, cost = once(budget.remaining(), False)
            budget.add(cost)
            snap = w.snapshot(folder)
        if budget.exhausted:
            typer.echo(f"budget of ${budget.max_usd:.2f} spent (${budget.spent:.4f}); "
                       "stopped watching", err=True)  # fmt: skip
    except KeyboardInterrupt:
        typer.echo("stopped watching", err=True)


def _dry_run_output(outcome, settings, verifier) -> None:
    from texclaim.verifier.evidence import estimate_tokens

    parsed = outcome.prepared.parsed
    for c in parsed.claims:
        if not c.citations:  # inventory only: nothing is checked
            continue
        keys = ", ".join(dict.fromkeys(k.bib_key for k in c.citations))
        typer.echo(f"{c.file_path}:{c.line_start} [{c.unit_kind}] {keys}: {c.text_norm}")
    tokens = 0
    for u in outcome.queue:
        tokens += estimate_tokens(u.text_norm) + 600
        if u.is_figure:  # the image (PLAN_V4 §15.2: about 1-2k tokens)
            from texclaim.figures import IMAGE_TOKENS

            tokens += IMAGE_TOKENS
        if u.strategy == "full":
            from texclaim.db.state_store import open_db
            from texclaim.verifier.evidence import source_chars

            conn = open_db(outcome.folder)
            try:
                tokens += estimate_tokens(source_chars(conn, u.text_sha256))
            finally:
                conn.close()
        elif u.bib_key == "@corpus" and u.corpus_evidence is not None:  # the chosen passages
            tokens += sum(estimate_tokens(b.text) for b in u.corpus_evidence.blocks)
        elif u.strategy == "passages":
            tokens += settings.evidence.passage_budget_tokens
    per_doc: dict[str, int] = {}
    for u in outcome.queue:
        if u.document:
            per_doc[u.document] = per_doc.get(u.document, 0) + 1
    if per_doc:  # a multi-document project: where the checks go
        typer.echo("checks per document: "
                   + ", ".join(f"{d} {n}" for d, n in sorted(per_doc.items())))  # fmt: skip
    from texclaim.verifier import local_server

    cost = ""
    if settings.model and settings.model.startswith("cli:"):
        cost = ", billed to your agent CLI's subscription (no per-call cost)"
    elif settings.model and local_server.is_local(settings.model):
        cost = ", local model (no per-call cost)"
    elif settings.model:
        try:
            import litellm

            p, c_ = litellm.cost_per_token(
                model=settings.model,
                prompt_tokens=tokens,
                completion_tokens=400 * len(outcome.queue),
            )
            cost = f", estimated cost ${p + c_:.2f}"
        except Exception:  # noqa: BLE001 - unknown model price
            cost = ", cost unknown for this model"
    typer.echo(
        f"{len(outcome.units)} units, {len(outcome.queue)} would be verified, "
        f"{outcome.reused} reused; about {tokens} input tokens{cost}"
    )


# ---- fetch --------------------------------------------------------------------------------
@app.command()
def fetch(
    folder: FolderArg = Path("."),
    main_file: Annotated[str | None, typer.Option("--main", help="Root .tex file.")] = None,
    offline: Annotated[bool, typer.Option("--offline", help=OFFLINE_HELP)] = False,
    openalex_api_key: Annotated[
        str | None, typer.Option("--openalex-api-key", help="Prefer the environment or keyring.")
    ] = None,
    cache_dir: Annotated[Path | None, typer.Option("--cache-dir")] = None,
    pdf_dir: Annotated[list[str] | None, typer.Option("--pdf-dir")] = None,
) -> None:
    """Resolve and download sources; print the missing-source checklist."""
    from texclaim.config import ConfigError, load_settings
    from texclaim.db.state_store import RunLockedError, run_lock
    from texclaim.pipeline import prepare
    from texclaim.sources.catalog import missing_source_checklist

    if openalex_api_key:
        typer.echo("warning: keys on the command line end up in shell history", err=True)
    try:
        settings = load_settings(
            folder,
            cli={"main": main_file, "offline": offline or None, "pdf_dirs": pdf_dir or None},
        )
        with run_lock(folder):
            prep = prepare(folder, settings, cache_dir=cache_dir, openalex_key=openalex_api_key)
    except (ConfigError, RunLockedError) as e:
        raise _fail(str(e)) from e
    total = len(prep.results)
    full = sum(r.status == "FULL_TEXT" for r in prep.results.values())
    typer.echo(f"{full} of {total} cited works have full text")
    for row in missing_source_checklist(prep.bibdb, prep.results, settings.pdf_dirs[0]):
        typer.echo(f"\n{row['key']}  [{row['status']}]  {row['title'] or ''}")
        for label, k in (("DOI", "doi_url"), ("page", "landing_page")):
            if row[k]:
                typer.echo(f"  {label}: {row[k]}")
        typer.echo(f"  drop a PDF at: {row['drop_path']}")


# ---- status / show ------------------------------------------------------------------------
@app.command()
def status(folder: FolderArg = Path(".")) -> None:
    """Counts by verdict and source status, read from the database."""
    conn = _open_state(folder)
    try:
        run = conn.execute("SELECT * FROM runs ORDER BY run_id DESC LIMIT 1").fetchone()
        if run:
            typer.echo(f"last run {run['run_id']}: {run['status']} ({run['started_at']})")
        typer.echo("verdicts:")
        rows = conn.execute(
            "SELECT res.verdict, COUNT(*) n FROM (SELECT DISTINCT unit_key FROM citations) u"
            " JOIN current_results res ON res.unit_key = u.unit_key GROUP BY res.verdict"
            " ORDER BY n DESC"
        ).fetchall()
        for r in rows or []:
            typer.echo(f"  {r['verdict']}: {r['n']}")
        total = conn.execute("SELECT COUNT(DISTINCT unit_key) FROM citations").fetchone()[0]
        done = sum(r["n"] for r in rows)
        typer.echo(f"  (not yet verified: {total - done})")
        typer.echo("sources:")
        for r in conn.execute(
            "SELECT source_status, COUNT(*) n FROM references_catalog GROUP BY source_status"
            " ORDER BY n DESC"
        ):
            typer.echo(f"  {r['source_status']}: {r['n']}")
    finally:
        conn.close()


def _print_unit(u: dict) -> None:
    typer.echo(f"{u['id']} · {u['verdict']} · {u['file']}:{u['line']} · [{u['bib_key']}]")
    typer.echo(f"  claim: {u['claim_latex']}")
    typer.echo(f"  citation: {u['cite_command']}")
    for label, k in (
        ("reason", "reason_code"), ("scope", "evidence_scope"), ("analysis", "analysis"),
        ("what is wrong", "what_is_wrong"), ("source says", "what_source_says"),
        ("suggested fix", "suggested_fix"), ("confidence", "confidence"), ("model", "model"),
    ):  # fmt: skip
        if u[k] and u[k] != "NONE":
            typer.echo(f"  {label}: {u[k]}")
    for q in u["quotes"]:
        page = f"PDF page {q['page']}" + (
            f" (printed {q['page_label']})" if q.get("page_label") else ""
        )
        typer.echo(
            f'  quote: "{q["text"]}"\n         {page}'
            + (f" · {q['link']}" if q.get("link") else "")
        )


@app.command()
def show(
    folder: FolderArg = Path("."),
    at: Annotated[str | None, typer.Option("--at", help="FILE:LINE")] = None,
    key: Annotated[str | None, typer.Option("--key", help="Cited key.")] = None,
    finding: Annotated[
        str | None, typer.Option("--finding", help="Finding id, e.g. F-3a9c71e2.")
    ] = None,
    cache_dir: Annotated[Path | None, typer.Option("--cache-dir")] = None,
) -> None:
    """One unit in full: claim, evidence, quotes with page links."""
    from texclaim import paths
    from texclaim.config import load_settings
    from texclaim.reporting.json_report import build_report
    from texclaim.sources.global_cache import GlobalCache

    if sum(x is not None for x in (at, key, finding)) != 1:
        raise _fail("give exactly one of --at, --key, --finding")
    conn = _open_state(folder)
    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    try:
        rep = build_report(conn, folder.resolve(), load_settings(folder), cache=cache)
    finally:
        cache.close()
        conn.close()
    if at:
        f, _, ln = at.rpartition(":")
        hits = [u for u in rep["units"] if u["file"] == f and u["line"] <= int(ln) <= u["line_end"]]
    elif key:
        hits = [u for u in rep["units"] if u["bib_key"] == key]
    else:
        hits = [u for u in rep["units"] if u["id"] == finding]
    if not hits:
        raise _fail("no matching unit", 1)
    for u in hits:
        _print_unit(u)


# ---- ignore / unignore --------------------------------------------------------------------
def _since_pairs(path: Path) -> set[tuple[str, str]]:
    import json

    from texclaim.reporting.write import REPORT_JSON

    f = path / REPORT_JSON if path.is_dir() else path
    try:
        units = json.loads(f.read_text(encoding="utf-8")).get("units", [])
    except (OSError, ValueError) as e:
        raise _fail(f"--since: cannot read {f}: {e}") from e
    pairs = {(u["claim_hash"], u["bib_key"]) for u in units if u.get("claim_hash")}
    if units and not pairs:
        raise _fail(f"--since: {f} was written by an older texclaim; check that version again")
    return pairs


def _resolve_finding(folder: Path, finding_id: str) -> dict:
    conn = _open_state(folder)
    try:
        if finding_id.startswith("I-"):
            return {"issue": finding_id}
        row = conn.execute(
            "SELECT c.bib_key, cl.claim_hash FROM citations c JOIN claims cl"
            " ON cl.claim_pk = c.claim_pk WHERE c.unit_key LIKE ? LIMIT 1",
            (finding_id.removeprefix("F-") + "%",),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise _fail(f"unknown finding {finding_id}")
    return {"claim_hash": row["claim_hash"], "bib_key": row["bib_key"]}


@app.command()
def ignore(
    finding_id: str,
    folder: FolderArg = Path("."),
    reason: Annotated[str, typer.Option("--reason", help="Why this is not a problem.")] = "",
) -> None:
    """Suppress a finding (written to .texclaim/suppressions.toml)."""
    from texclaim.reporting import suppressions

    if not reason.strip():
        raise _fail("--reason is required")
    suppressions.add(folder, reason, **_resolve_finding(folder, finding_id))
    typer.echo(f"suppressed {finding_id}")


@app.command()
def unignore(finding_id: str, folder: FolderArg = Path(".")) -> None:
    """Reverse `ignore`."""
    from texclaim.reporting import suppressions

    if not suppressions.remove(folder, **_resolve_finding(folder, finding_id)):
        raise _fail(f"{finding_id} was not suppressed", 1)
    typer.echo(f"restored {finding_id}")


@app.command()
def review(
    finding_id: str,
    status: Annotated[str, typer.Argument(help="open, accepted, dismissed or fixed")],
    folder: FolderArg = Path("."),
    note: Annotated[str, typer.Option("--note", help="Why, or what you changed.")] = "",
) -> None:
    """Record your decision on a finding (kept in .texclaim/review.json across re-runs)."""
    from texclaim.reporting import review as rv

    target = _resolve_finding(folder, finding_id)
    if "issue" in target:
        raise _fail("review applies to claim findings (F-...); use `ignore` for I-... issues")
    try:
        rv.set_status(folder, target["claim_hash"], target["bib_key"], status, note)
    except ValueError as e:
        raise _fail(str(e)) from e
    typer.echo(f"{finding_id}: {status}")


# ---- verdicts and claims --------------------------------------------------------------------
def _selector_error(e) -> typer.Exit:
    for c in getattr(e, "candidates", [])[:20]:
        typer.echo(f"  {c.key}  {c.file}:{c.line}  {c.text[:90]}", err=True)
    return _fail(str(e))


@app.command()
def verdict(
    selector: Annotated[str, typer.Argument(help="K-... claim key, L88, or file.tex:88")],
    label: Annotated[
        str,
        typer.Argument(
            help="true, partly, false, not-supported, cant-tell, not-applicable or clear"
        ),
    ],
    folder: FolderArg = Path("."),
    source: Annotated[
        str | None,
        typer.Option("--source", help="Judge one cited source of the claim (bib key)."),
    ] = None,
    note: Annotated[str, typer.Option("--note", help="Why.")] = "",
    evidence: Annotated[
        str | None, typer.Option("--evidence", help="Supporting document, as DOC#PAGE.")
    ] = None,
) -> None:
    """Set your own verdict on a claim (kept in .texclaim/verdicts.json; the model never
    overrides it). The report files are rewritten at once, without model calls."""
    from texclaim.config import ConfigError
    from texclaim.verdicts import service, store

    label = label.strip().lower()
    if label not in store.ALL_LABELS:
        raise _fail(f"label must be one of {', '.join(store.ALL_LABELS)}")
    try:
        r = service.set_verdict(
            folder.resolve(), selector, label, source=source, note=note, evidence=evidence
        )
    except service.SelectorError as e:
        raise _selector_error(e) from e
    except (ConfigError, store.VerdictError) as e:
        raise _fail(str(e)) from e
    before = (r["previous"] or {}).get("label") or "-"
    words = _profile_words(folder.resolve())
    shown = f" ({words[label]})" if words and label in words else ""
    typer.echo(f"{r['target']}: {before} -> {label}{shown}")
    _cascade_hint(folder.resolve())


PROFILE_CHOICES = ("auto", "academic", "report", "compliance", "contract", "news", "statistics")


def _profile_words(folder: Path) -> dict[str, str] | None:
    """The verdict picker's words in this project's profile (compliance: Compliant, …)."""
    from texclaim import profiles

    return profiles.human_words((profiles.stored(folder) or {}).get("profile"))


@app.command("documents")
def documents_cmd(
    folder: FolderArg = Path("."),
    names: Annotated[
        list[str] | None,
        typer.Argument(help='Set them: "all", or document files (glob patterns allowed).'),
    ] = None,
    clear: Annotated[
        bool, typer.Option("--clear", help="One manuscript again (forget the choice).")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Show (or set) the documents of a multi-document project: each is checked as a
    manuscript and the others are its folder of evidence. Kept in .texclaim/documents.json."""
    import json as _json

    from texclaim import documents
    from texclaim.config import ConfigError, load_settings

    folder = folder.resolve()
    try:
        settings = load_settings(folder)
        if clear:
            documents.save_choice(folder, None)
        elif names:
            documents.expand(folder, names, settings)
            documents.save_choice(folder, list(names))
        chosen = documents.choice(folder, settings)
        docs = documents.expand(folder, chosen, settings) if chosen else []
        found = documents.discover(folder, settings)
    except ConfigError as e:
        raise _fail(str(e)) from e
    if as_json:
        typer.echo(_json.dumps({"choice": chosen, "documents": docs, "found": found}, indent=2))
        return
    if len(docs) >= 2:
        typer.echo(f"{len(docs)} documents, each checked as a manuscript:")
        for d in docs:
            typer.echo(f"  {d}")
        return
    typer.echo("one manuscript (not a multi-document project)")
    if len(found) >= 2:
        typer.echo(f"{len(found)} manuscript documents found; check them all with "
                   "`texclaim check --all` or `texclaim documents all`")  # fmt: skip


@app.command("profile")
def profile_cmd(
    folder: FolderArg = Path("."),
    name: Annotated[
        str | None,
        typer.Argument(help="Set it: academic, report, compliance, contract, news, statistics."),
    ] = None,
) -> None:
    """Show (or set) the project's document profile. It is decided once, on the first check, and
    kept in .texclaim/profile.json so later checks keep their results."""
    from texclaim import profiles

    folder = folder.resolve()
    if name is not None:
        if name not in profiles.PROFILES:
            raise _fail(f"profile must be one of {', '.join(profiles.PROFILES)}")
        profiles.save(folder, name, "set", "set with texclaim profile")
    d = profiles.info(folder)
    if d["profile"] is None:
        typer.echo("not decided yet: the first check decides it (or pass --profile)")
        return
    how = "set by you" if d["how"] == "set" else f"decided automatically: {d['reason']}"
    typer.echo(f"{d['profile']} ({how})")


def _cascade_hint(folder: Path) -> None:
    """After a verdict, kind or link change: what the cascade now offers to re-check."""
    from texclaim.config import load_settings
    from texclaim.deps.explain import recheck_estimate

    try:
        settings = load_settings(folder)
        est = recheck_estimate(folder, settings)
    except Exception:  # noqa: BLE001 - a hint only
        return
    if not est["count"] or settings.cascade.recheck == "never" and est["count"] == est["person"]:
        return
    cost = _cost_text(est)
    when = (
        "they run with the next `texclaim check`"
        if settings.cascade.recheck == "auto"
        else "run `texclaim check --recheck cascaded`"
    )
    typer.echo(f"{est['count']} statement(s) whose premises changed can be checked again "
               f"({cost}); {when}", err=True)  # fmt: skip


def _cost_text(est: dict) -> str:
    if est["billing"] == "subscription":
        return "billed to your agent CLI's subscription"
    if est["billing"] in ("local", "demo"):
        return "no per-call cost"
    if est["cost_usd"] is None:
        return "cost unknown for this model"
    return f"about ${est['cost_usd']:.2f}"


@app.command()
def kind(
    selector: Annotated[str, typer.Argument(help="K-... claim key, L88, or file.tex:88")],
    kind_name: Annotated[
        str,
        typer.Argument(
            metavar="KIND",
            help="fact, result, assumption, definition, opinion, forecast, obligation, "
            "procedure, or clear",
        ),
    ],
    folder: FolderArg = Path("."),
) -> None:
    """Say what kind of statement a claim is (kept in .texclaim/verdicts.json). Assumptions,
    opinions and forecasts are not checked as facts, and the statements resting on them get a
    note; the other kinds change the rules the model is given for that claim."""
    from texclaim.config import ConfigError
    from texclaim.verdicts import service, store

    try:
        r = service.set_kind(folder.resolve(), selector, kind_name)
    except service.SelectorError as e:
        raise _selector_error(e) from e
    except (ConfigError, store.VerdictError) as e:
        raise _fail(str(e)) from e
    before = (r["previous"] or {}).get("kind") or "-"
    typer.echo(f"{r['claim']}: {before} -> {kind_name.strip().lower()}")


@cascade_app.command("explain")
def cascade_explain(
    selector: Annotated[str, typer.Argument(help="K-... claim key, L88, or file.tex:88")],
    folder: FolderArg = Path("."),
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Why a claim has its verdict: its own checks, the premises that cap it, the chain to the
    statement it comes from, notes, and whether a re-check is offered."""
    import json

    from texclaim.config import ConfigError
    from texclaim.deps.explain import explain
    from texclaim.verdicts import service

    try:
        x = explain(folder.resolve(), selector)
    except service.SelectorError as e:
        raise _selector_error(e) from e
    except ConfigError as e:
        raise _fail(str(e)) from e
    if as_json:
        typer.echo(json.dumps(x, indent=2, ensure_ascii=False))
        return
    word = {"SUPPORTED": "true", "PARTIALLY_SUPPORTED": "partly true", "NOT_FOUND":
            "not supported", "CONTRADICTED": "false", "UNCHECKABLE": "can't tell"}  # fmt: skip
    typer.echo(f"{x['label']} {x['key']}: {x['text'][:100]}")
    src = {"human": "your verdict", "model": "its own checks", "cascade": "inherited"}
    typer.echo(f"  effective: {word.get(x['effective'] or '', '-')} "
               f"({src.get(x['source'] or '', 'not checked')})")  # fmt: skip
    typer.echo(f"  own checks: {word.get(x['own_plain'] or '', 'not checked')}")
    if x["kind"]:
        typer.echo(f"  kind: {x['kind']}")
    for b in x["because"]:
        mark = "*" if b["binding"] else " "
        typer.echo(f"  {mark} {b['kind']} {b['label']}: {word.get(b['value'] or '', '-')} "
                   f"-> at most {word.get(b['cap'] or '', '-')}  {b['text'][:70]}")  # fmt: skip
    for line in x["chain_text"]:
        typer.echo(f"  why: {line}")
    for n in x["notes"]:
        about = ", ".join(n["about"])
        typer.echo(f"  note: {n['code']}" + (f" ({about})" if about else ""))
    if x["recheck"]:
        typer.echo("  a re-check is offered: texclaim check --recheck cascaded")


@cascade_app.command("preview")
def cascade_preview(
    selector: Annotated[str, typer.Argument(help="K-... claim key, L88, or file.tex:88")],
    label: Annotated[
        str,
        typer.Argument(
            help="true, partly, false, not-supported, cant-tell, not-applicable or clear"
        ),
    ],
    folder: FolderArg = Path("."),
    source: Annotated[
        str | None, typer.Option("--source", help="A cited source of the claim (bib key).")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """What would change if you set this verdict (nothing is saved)."""
    import json

    from texclaim.config import ConfigError
    from texclaim.deps.explain import preview
    from texclaim.verdicts import service, store

    try:
        x = preview(folder.resolve(), selector, label, source=source)
    except service.SelectorError as e:
        raise _selector_error(e) from e
    except (ConfigError, store.VerdictError) as e:
        raise _fail(str(e)) from e
    if as_json:
        typer.echo(json.dumps(x, indent=2, ensure_ascii=False))
        return
    typer.echo(f"{x['claim']} {label}: will affect {x['count']} claim(s)")
    for a in x["affected"]:
        typer.echo(f"  {a['label']}: {a['before'] or '-'} -> {a['after'] or '-'}  {a['text'][:80]}")
    if x["offers"] != x["offers_before"]:
        typer.echo(f"  re-checks offered: {x['offers_before']} -> {x['offers']}")
    if x.get("may_rest"):
        typer.echo(f"{len(x['may_rest'])} more may rest on this; they are not affected until you "
                   "confirm the link (`texclaim links confirm DEPENDENT PREMISE`):")  # fmt: skip
        for m in x["may_rest"]:
            typer.echo(f"  {m['label']} <- {m['premise_label']}  {m['text'][:80]}")


@app.command()
def claims(
    folder: FolderArg = Path("."),
    mine: Annotated[bool, typer.Option("--mine", help="Only claims with your verdict.")] = False,
    flagged: Annotated[
        bool, typer.Option("--flagged", help="Only claims whose verdict is not Supported.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """List the claims with their keys and verdicts (own, yours, effective), from the last
    report, plus verdicts waiting to be placed on rewritten text."""
    import json

    from texclaim.reporting.write import REPORT_JSON, rebuild_reports

    folder = folder.resolve()
    rep = None
    if (folder / REPORT_JSON).exists():
        rep = json.loads((folder / REPORT_JSON).read_text(encoding="utf-8"))
    if rep is None or "claims" not in rep:  # first check, or a report from an older texclaim
        try:
            rep = rebuild_reports(folder)
        except Exception as e:  # noqa: BLE001
            raise _fail(str(e)) from e
    if rep is None:
        raise _fail(f"no state in {folder}; run `texclaim check` first")
    items = rep["claims"]
    if mine:
        items = [c for c in items if c["human"] or c["source_verdicts"]]
    if flagged:
        items = [c for c in items if c["effective_verdict"] not in (None, "SUPPORTED")]
    if as_json:
        typer.echo(json.dumps({"claims": items, "reanchor": rep.get("reanchor", [])}, indent=2,
                              ensure_ascii=False))  # fmt: skip
        return
    short = {"SUPPORTED": "S", "PARTIALLY_SUPPORTED": "P", "NOT_FOUND": "N",
             "CONTRADICTED": "C", "UNCHECKABLE": "U", None: "-"}  # fmt: skip
    typer.echo("key                own you eff  location  text")
    for c in items:
        you = short.get((c["human"] or {}).get("verdict"), "-")
        typer.echo(
            f"{c['key']:<18} {short.get(c['own_verdict'], '?'):>3} {you:>3} "
            f"{short.get(c['effective_verdict'], '?'):>3}  {c['file']}:{c['line']}  "
            f"{c['text'][:80]}"
        )
    for p in rep.get("reanchor", []):
        new = f" -> {p['candidate']}" if p["candidate"] else ""
        typer.echo(f"rewritten: {p['target']} ({p['label']}) {p['status']}{new}: "
                   f"{p['old_text'][:70]}", err=True)  # fmt: skip
    if rep.get("reanchor"):
        typer.echo("confirm with `texclaim reanchor TARGET confirm` (or attach / delete)", err=True)


@app.command()
def reanchor(
    target: Annotated[str, typer.Argument(help="The old target, e.g. K-3fa9c2e1b0")],
    action: Annotated[str, typer.Argument(help="confirm, attach or delete")],
    folder: FolderArg = Path("."),
    to: Annotated[
        str | None, typer.Option("--to", help="For attach: the claim (K-..., L88, file:88).")
    ] = None,
) -> None:
    """Place a verdict whose claim was rewritten: confirm the suggested claim, attach it to
    another claim, or delete it. Nothing moves until you decide."""
    from texclaim.config import ConfigError
    from texclaim.verdicts import service, store

    folder = folder.resolve()
    try:
        key = None
        if to:
            key = service.one(service.load_rows(folder), to).key
        r = service.resolve(folder, target, action, key)
    except service.SelectorError as e:
        raise _selector_error(e) from e
    except (ConfigError, store.VerdictError) as e:
        raise _fail(str(e)) from e
    typer.echo(f"{target}: {action}" + (f" -> {r['new_target']}" if r["new_target"] else ""))


# ---- dependency links ----------------------------------------------------------------------
_KIND = {"repeats": "=", "restates": "~", "derives": "<", "basis": "?"}


CHECK_OUTCOME = {
    "verified": "Confirmed by {n} separate model checks",
    "unmeasured": "The checks agree; confirm to apply (this model is not on the measured list)",
    "rejected": "Not confirmed by the model's checks",
    "reversed": "The checks think it runs the other way (`texclaim links reverse` turns it round)",
    "split": "The model's checks disagree; your call",
    "incomplete": "Not checked by a model yet (no model that checks links, or the budget ran out)",
}
DIRECTION = {"forward": "rests on it", "reverse": "the other way round", "none": "no link"}
STATUS = {"active": "passes verdicts on", "suggested": "suggested", "rejected": "REJECTED"}


def check_lines(checks: dict | None) -> list[str]:
    """The blind link checks of a link, for `links list`."""
    if not checks:
        return []
    items = checks.get("items") or []
    n = len(items)
    outcome = checks.get("outcome") or ""
    if outcome == "verified" and checks.get("unmeasured"):
        outcome = "unmeasured"
    if outcome == "verified" and checks.get("tiebreak"):
        out = ["2 of 3 model checks agree (a tie-break check decided)"]
    elif outcome == "verified" and n == 1:
        out = ["Confirmed by the model's check"]
    else:
        out = [CHECK_OUTCOME.get(outcome, outcome).format(n=n)]
    if checks.get("overstates_premise") and checks.get("outcome") == "verified":
        out.append("  note: claims more than the statement it rests on shows")
    for i, c in enumerate(items, start=1):
        name = "tie-break" if c and c.get("tiebreak") else f"check {i}"
        if c is None:
            out.append(f"  {name}: no answer")
            continue
        kind = f", {c['kind']}" if c.get("kind") else ""
        more = " (claims more than it)" if c.get("overstates") else ""
        out.append(
            f"  {name} ({c.get('model')}, {c.get('framing')}): "
            f"{DIRECTION.get(c['direction'], c['direction'])}{kind}{more} - {c.get('reason')}"
        )
    return out


def _link_line(x: dict) -> str:
    d, p = x["dependent_at"], x["premise_at"]
    st = STATUS[x["status"]]
    if x["status"] == "rejected" and x["origin"] != "human":
        st = "NOT CONFIRMED BY THE MODEL'S CHECKS"
    who = "you" if x["origin"] == "human" else x["method"]
    if x.get("human") == "kind":
        who += ", kind set by you"
    group = f" group {x['group']}" if x.get("group") else ""
    checks = "".join(f"\n    {ln}" for ln in check_lines(x.get("checks")))
    return (
        f"{d.get('file')}:{d.get('line')} <- {p.get('file')}:{p.get('line')}  {x['kind']}"
        f"{group}  {st} ({who})\n    {d.get('text', '')[:80]}\n  <- {p.get('text', '')[:80]}"
        f"{checks}"
    )


def _link_edit(action: str, dependent: str, premise: str, folder: Path, **kw) -> None:
    from texclaim.config import ConfigError
    from texclaim.deps import service as ls
    from texclaim.verdicts import service as vs
    from texclaim.verdicts import store

    try:
        r = ls.edit(folder.resolve(), action, dependent, premise, **kw)
    except vs.SelectorError as e:
        raise _selector_error(e) from e
    except (ConfigError, ls.LinkError, store.VerdictError) as e:
        raise _fail(str(e)) from e
    if r["warning"]:
        typer.echo(f"warning: {r['warning']}", err=True)
    typer.echo(f"{r['target']}: {action}" + (f" ({r['link']['kind']})" if r["link"] and
                                              action != "reject" else ""))  # fmt: skip


@links_app.command("list")
def links_list(
    folder: FolderArg = Path("."),
    claim: Annotated[
        str | None, typer.Option("--claim", help="Only links of this claim (K-..., L88).")
    ] = None,
    status: Annotated[
        str | None,
        typer.Option(
            "--status",
            help="active, suggested or rejected (by you, or not confirmed by the model's checks).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Links from the last report: `dependent <- premise`, their kind and who made them."""
    import json

    from texclaim.config import ConfigError
    from texclaim.deps import service as ls
    from texclaim.verdicts import service as vs

    folder = folder.resolve()
    try:
        items = ls.list_links(folder)
        if claim:
            key = vs.one(vs.load_rows(folder), claim).key
            items = [x for x in items if key in (x["dependent"], x["premise"])]
    except vs.SelectorError as e:
        raise _selector_error(e) from e
    except ConfigError as e:
        raise _fail(str(e)) from e
    if status:
        items = [x for x in items if x["status"] == status]
    if as_json:
        typer.echo(json.dumps(items, indent=2, ensure_ascii=False))
        return
    for x in items:
        typer.echo(_link_line(x))
    if not items:
        typer.echo("no links")


@links_app.command("add")
def links_add(
    dependent: Annotated[str, typer.Argument(help="The claim that rests on the other.")],
    premise: Annotated[str, typer.Argument(help="The claim it rests on.")],
    folder: FolderArg = Path("."),
    kind: Annotated[str, typer.Option("--kind", help="repeats, restates or derives.")] = "derives",
    group: Annotated[
        str | None,
        typer.Option(
            "--group",
            help="derives only: premises with the same group are alternatives (any one is enough).",
        ),  # fmt: skip
    ] = None,
    note: Annotated[str, typer.Option("--note")] = "",
) -> None:
    """Add a link by hand (kept in .texclaim/verdicts.json). Only when the user decides it."""
    _link_edit("add", dependent, premise, folder, kind=kind, group=group, note=note)


@links_app.command("confirm")
def links_confirm(
    dependent: Annotated[str, typer.Argument()],
    premise: Annotated[str, typer.Argument()],
    folder: FolderArg = Path("."),
    kind: Annotated[str | None, typer.Option("--kind", help="Change its kind.")] = None,
    group: Annotated[str | None, typer.Option("--group", help="Change its group.")] = None,
    note: Annotated[str, typer.Option("--note")] = "",
) -> None:
    """Confirm a suggested link (optionally with another kind or group): it becomes active."""
    _link_edit("confirm", dependent, premise, folder, kind=kind, group=group, note=note)


@links_app.command("reject")
def links_reject(
    dependent: Annotated[str, typer.Argument()],
    premise: Annotated[str, typer.Argument()],
    folder: FolderArg = Path("."),
    note: Annotated[str, typer.Option("--note")] = "",
) -> None:
    """Reject a link: that pair is never linked automatically again."""
    _link_edit("reject", dependent, premise, folder, note=note)


@links_app.command("kind")
def links_kind(
    dependent: Annotated[str, typer.Argument()],
    premise: Annotated[str, typer.Argument()],
    kind: Annotated[str, typer.Argument(help="repeats, restates or derives.")],
    folder: FolderArg = Path("."),
) -> None:
    """Change only the kind of an automatic link: a suggested link stays suggested (confirm it
    separately)."""
    _link_edit("kind", dependent, premise, folder, kind=kind)


@links_app.command("reverse")
def links_reverse(
    dependent: Annotated[str, typer.Argument()],
    premise: Annotated[str, typer.Argument()],
    folder: FolderArg = Path("."),
) -> None:
    """Turn a link round (when the checks say it runs the other way): rejects `dependent <-
    premise` and adds `premise <- dependent`. Only when the user decides it."""
    _link_edit("reverse", dependent, premise, folder)


@links_app.command("clear")
def links_clear(
    dependent: Annotated[str, typer.Argument()],
    premise: Annotated[str, typer.Argument()],
    folder: FolderArg = Path("."),
) -> None:
    """Forget your edit of a link (added, confirmed or rejected): back to what was detected."""
    _link_edit("clear", dependent, premise, folder)


@links_app.command("detect")
def links_detect(
    folder: FolderArg = Path("."),
    llm: Annotated[
        bool,
        typer.Option(
            "--llm", help="Also ask the model for links (calls the model; answers are cached)."
        ),  # fmt: skip
    ] = False,
) -> None:
    """Recompute the automatic links from the last check and rewrite the reports. The links are
    checked blind when `dependencies.verify` is model (uncached checks call the model); --llm
    also asks the model for links. Your added, confirmed and rejected links are kept."""
    from texclaim.config import ConfigError
    from texclaim.deps import service as ls

    try:
        with _links_bar() as on_batch:
            st = ls.detect(folder.resolve(), llm=llm, on_batch=on_batch)
    except ConfigError as e:
        raise _fail(str(e)) from e
    _links_summary(st)


@contextlib.contextmanager
def _links_bar():
    """A progress bar for the link checks on a terminal; yields the `on_batch` callback."""
    from rich.console import Console

    console = Console(stderr=True)
    if not console.is_terminal:
        yield None
        return
    bar = _ProgressBar(console)
    bar.stage("link checks")
    bar.start()
    try:
        yield bar.count
    finally:
        bar.stop()


def _links_summary(st: dict) -> None:
    calls = f", {st['model_calls']} model call(s)" if st["model_calls"] else ""
    rejected = (f", {st['rejected']} not confirmed by the model's checks"
                if st.get("rejected") else "")  # fmt: skip
    typer.echo(f"{st['links']} links: {st['active']} active, {st['suggested']} suggested"
               f"{rejected}{calls}")  # fmt: skip
    v = st.get("verify")
    if v and v["links"]:
        rule = f"{v['checks']} per link" + (" + tie-break" if v.get("tiebreak") else "")
        models = ", ".join(v.get("models") or [str(v["model"] or "no model")])
        typer.echo(f"link checks ({rule}, {models}): {v['verified']} verified, "
                   f"{v['rejected']} rejected, {v['unsure']} left as suggestions; "
                   f"{v['calls']} model call(s), {v['cached']} cached")  # fmt: skip
        if v.get("tiebreaks"):
            typer.echo(f"{v['tiebreaks']} link(s) had two checks that disagreed; a tie-break "
                       "check decided them")  # fmt: skip
        if v.get("unmeasured"):
            typer.echo(f"{v['unmeasured']} verified link(s) stay suggested: {v['model']} is not on "
                       "the measured list, so the checks agree but you confirm them "
                       "(`texclaim links confirm`)")  # fmt: skip
        if v["budget_exhausted"]:
            typer.echo("stopped at the maximum cost; the rest stay suggested", err=True)


@links_app.command("verify")
def links_verify(
    folder: FolderArg = Path("."),
    model: Annotated[
        str | None, typer.Option("--model", help="Model for the checks (default: the main one).")
    ] = None,
    checks: Annotated[
        int | None, typer.Option("--checks", min=1, max=3, help="Independent checks per link.")
    ] = None,
    models: Annotated[
        str | None,
        typer.Option(
            "--models",
            help="One model per check, comma-separated: check 1, check 2, tie-break or check 3 "
            "(empty = the check model), e.g. 'cli:codex/gpt-6-luna,cli:claude'.",
        ),
    ] = None,
    tiebreak: Annotated[
        bool | None,
        typer.Option(
            "--tiebreak/--no-tiebreak",
            help="With two checks that disagree, let a third check decide (default: on).",
        ),
    ] = None,
) -> None:
    """Check the automatic links of the last check blind (calls the model; answers are cached,
    so unchanged links cost nothing). Verified links cascade when every check model is on the
    measured list (otherwise they wait for you to confirm them); links every check rejects are
    shown as not confirmed by the model's checks; the rest stay suggested."""
    from texclaim.config import ConfigError
    from texclaim.deps import service as ls

    try:
        with _links_bar() as on_batch:
            st = ls.detect(folder.resolve(), verify=True, model=model, checks=checks,
                           models=None if models is None else models.split(","),
                           tiebreak=tiebreak, on_batch=on_batch)  # fmt: skip
    except ConfigError as e:
        raise _fail(str(e)) from e
    _links_summary(st)


# ---- clean --------------------------------------------------------------------------------
@app.command()
def clean(folder: FolderArg = Path(".")) -> None:
    """Delete state.db, logs and the run lock; keep config, suppressions and your verdicts."""
    from texclaim import paths

    state = paths.paper_state_dir(folder)
    removed = []
    for name in ("state.db", "state.db-wal", "state.db-shm", "run.lock"):
        p = state / name
        if p.exists():
            p.unlink()
            removed.append(name)
    logs = paths.paper_logs_dir(folder)
    if logs.exists():
        shutil.rmtree(logs)
        removed.append("logs/")
    typer.echo("removed: " + (", ".join(removed) or "nothing"))


# ---- cache --------------------------------------------------------------------------------
def _cache(cache_dir: Path | None):
    from texclaim import paths
    from texclaim.sources.global_cache import GlobalCache

    return GlobalCache(paths.global_cache_dir(cache_dir))


@cache_app.command("info")
def cache_info(cache_dir: Annotated[Path | None, typer.Option("--cache-dir")] = None) -> None:
    """Size and contents of the global cache."""
    c = _cache(cache_dir)
    try:
        for k, v in c.info().items():
            typer.echo(f"{k}: {v}")
    finally:
        c.close()


@cache_app.command("path")
def cache_path(cache_dir: Annotated[Path | None, typer.Option("--cache-dir")] = None) -> None:
    """Where the global cache lives."""
    from texclaim import paths

    typer.echo(paths.global_cache_dir(cache_dir))


@cache_app.command("prune")
def cache_prune(
    older_than: Annotated[str | None, typer.Option("--older-than", help="e.g. 180d")] = None,
    max_size: Annotated[str | None, typer.Option("--max-size", help="e.g. 5GB")] = None,
    cache_dir: Annotated[Path | None, typer.Option("--cache-dir")] = None,
) -> None:
    """Delete the oldest cached files."""
    from texclaim.sources.global_cache import parse_age, parse_size

    if not older_than and not max_size:
        raise _fail("give --older-than and/or --max-size")
    c = _cache(cache_dir)
    try:
        n = c.prune(
            parse_age(older_than) if older_than else None,
            parse_size(max_size) if max_size else None,
        )
    finally:
        c.close()
    typer.echo(f"removed {n} file(s)")


# ---- doctor -------------------------------------------------------------------------------
@app.command()
def doctor(
    folder: FolderArg = Path("."),
    offline: Annotated[bool, typer.Option("--offline", help="Skip network checks.")] = False,
) -> None:
    """Check the install, FTS5, key presence (never printed), OpenAlex and the model."""
    import os

    from texclaim.config import load_settings, resolve_secret
    from texclaim.db.state_store import fts5_available

    bad = 0

    def line(ok: bool | None, text: str) -> None:
        nonlocal bad
        mark = {True: "ok  ", False: "FAIL", None: "info"}[ok]
        bad += ok is False
        typer.echo(f"[{mark}] {text}")

    root = Path(texclaim.__file__).resolve().parents[2]
    line((root / "pyproject.toml").is_file() or None, f"editable install at {root}")
    line(shutil.which("texclaim") is not None, "`texclaim` is on PATH")
    line(
        fts5_available(),
        "SQLite FTS5 available" if fts5_available() else "FTS5 missing: BM25 fallback",
    )
    present = [
        v for v in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY") if os.environ.get(v)
    ]
    line(bool(present) or None, "provider key in environment: " + (", ".join(present) or "none"))
    from texclaim.verifier.cli_agent import AGENTS, available_agents

    agents = available_agents()
    line(
        bool(agents) or None,
        "agent CLIs (no API key needed): "
        + (
            ", ".join(f"cli:{a}" for a in agents)
            if agents
            else "none found (" + ", ".join(AGENTS) + ")"
        ),
    )
    line(
        None,
        "OpenAlex key: " + ("set" if resolve_secret("openalex_api_key") else "not set (keyless)"),
    )
    settings = load_settings(folder if folder.is_dir() else None)
    if settings.model and settings.model.startswith("cli:"):
        agent = settings.model.split(":", 1)[1].split("/")[0]
        line(agent in agents, f"model {settings.model}: runs the logged-in '{agent}' CLI")
    elif settings.model:
        try:
            import litellm

            ok = bool(litellm.supports_response_schema(model=settings.model))
            line(
                None,
                f"model {settings.model}: " + ("structured output" if ok else "JSON-mode fallback"),
            )
        except Exception:  # noqa: BLE001
            line(None, f"model {settings.model}: capabilities unknown")
    else:
        line(None, "no model configured (set TEXCLAIM_MODEL)")
    if not offline:
        import httpx

        try:
            r = httpx.get(
                "https://api.openalex.org/works", params={"per_page": 1, "select": "id"}, timeout=15
            )
            line(r.status_code == 200, f"OpenAlex reachable (HTTP {r.status_code})")
        except httpx.HTTPError as e:
            line(False, f"OpenAlex unreachable ({type(e).__name__})")
    raise typer.Exit(1 if bad else 0)


# ---- self-install -------------------------------------------------------------------------
def repo_root() -> Path:
    return Path(texclaim.__file__).resolve().parents[2]


@app.command("self-install")
def self_install() -> None:
    """Re-run the editable pipx install from the repository."""
    root = repo_root()
    if not (root / "pyproject.toml").is_file():
        raise _fail(
            f"texclaim is not an editable install (no pyproject.toml at {root}); "
            "run `pipx install --editable <repo>` manually."
        )
    cmd = ["pipx", "install", "--editable", str(root), "--force"]
    constraints = root / "constraints.txt"
    if constraints.is_file():
        cmd.append(f"--pip-args=-c {constraints}")
    raise typer.Exit(subprocess.call(cmd))


# ---- sources export / report export ---------------------------------------------------------
@sources_app.command("export")
def sources_export(
    folder: FolderArg = Path("."),
    out: Annotated[
        Path | None, typer.Option("--out", help="Default: <paper>/sources_export")
    ] = None,
    cache_dir: Annotated[Path | None, typer.Option("--cache-dir")] = None,
) -> None:
    """Copy each cited work's PDF (or its extracted text/abstract) into a folder."""
    from texclaim import paths
    from texclaim.sources.files import export_all
    from texclaim.sources.global_cache import GlobalCache

    conn = _open_state(folder)
    cache = GlobalCache(paths.global_cache_dir(cache_dir))
    dest = out or (folder / "sources_export")
    try:
        infos = export_all(conn, cache, dest)
    finally:
        cache.close()
        conn.close()
    for i in infos:
        where = i.filename or (i.landing_page or i.doi_url or "-")
        typer.echo(f"{i.bib_key:24} {i.kind:8} {where}")
    typer.echo(f"exported to {dest}")


@app.command("fix-plan")
def fix_plan(
    folder: FolderArg = Path("."),
    model: Annotated[
        str | None,
        typer.Option(
            "--model",
            help="Model that writes the work order and the questions (default "
            "TEXCLAIM_FIX_MODEL, else cli:claude/opus).",
        ),
    ] = None,
    no_model: Annotated[
        bool,
        typer.Option("--no-model", help="No model call: the questions drafted in code only."),
    ] = False,
    effort: Annotated[
        str | None,
        typer.Option(
            "--effort",
            help="Thinking effort of that model: low, medium, high, xhigh, max (default "
            "TEXCLAIM_FIX_EFFORT, else high).",
        ),
    ] = None,
    show_plan: Annotated[
        bool, typer.Option("--print", help="Also print the plan (the prompt) to stdout.")
    ] = False,
    list_history: Annotated[
        bool,
        typer.Option(
            "--history",
            help="List the plans written before (kept in .texclaim/fixplans/) and how many of "
            "their problems are still open; writes nothing.",
        ),
    ] = False,
    show_id: Annotated[
        str | None,
        typer.Option("--show", help="Print a past plan (an id from --history); writes nothing."),
    ] = None,
) -> None:
    """Write a plan to fix every open problem: texclaim_fix_plan.md (a prompt for an AI agent:
    ask the author clear questions, fix, test with a blind agent, re-check with texclaim) and
    texclaim_fix_problems.json (the problems). A strong model writes the work order and the
    questions (one call); --no-model uses the questions drafted in code."""
    import json

    from texclaim.config import load_settings
    from texclaim.reporting import fixplan, review
    from texclaim.reporting.write import REPORT_JSON

    folder = folder.resolve()
    js = folder / REPORT_JSON
    if show_id:
        got = fixplan.load(folder, show_id)
        if got is None:
            raise _fail(f"no fix plan {show_id}; see `texclaim fix-plan --history`")
        typer.echo(got[0])
        return
    if list_history:
        cur = (
            review.apply(json.loads(js.read_text(encoding="utf-8")), folder)
            if js.exists()
            else None
        )
        plans = fixplan.history(folder, cur)
        if not plans:
            typer.echo("no fix plans yet")
        for h in plans:
            c, pr = h.get("counts") or {}, h.get("progress")
            done = f"{pr['resolved']}/{pr['total']} resolved now" if pr else ""
            who = h.get("drafted_by") or "no model"
            eff = f" ({h['effort']})" if h.get("drafted_by") and h.get("effort") else ""
            mark = " *current" if h.get("current") else ""
            typer.echo(
                f"{h['id']}  {h.get('generated_at') or ''}  {c.get('problems', 0)} problems  "
                f"{done}  {who}{eff}{mark}"
            )
        return
    if not js.exists():
        raise _fail(f"{js} not found; run `texclaim check` first")
    rep = review.apply(json.loads(js.read_text(encoding="utf-8")), folder)
    settings = load_settings(folder)
    fix_model = None if no_model else fixplan.resolve_fix_model(settings, model)
    try:
        fix_effort = fixplan.resolve_fix_effort(settings, effort)
    except ValueError as e:
        raise _fail(str(e)) from e
    plan_path, problems_path, doc = fixplan.write(
        rep, folder, model=fix_model, settings=settings,
        effort=fix_effort,
        on_drafting=lambda m: typer.echo(f"{m} ({fix_effort} effort) is writing the questions…",
                                         err=True),
    )  # fmt: skip
    c = doc["counts"]
    draft = doc.get("draft") or {}
    if draft.get("error"):
        typer.echo(f"{draft['model']}: {draft['error']}; using the questions drafted in code",
                   err=True)  # fmt: skip
    if show_plan:
        typer.echo(plan_path.read_text(encoding="utf-8"))
    typer.echo(
        f"{c['problems']} open problems ({c['high']} high, {c['medium']} medium, {c['low']} low;"
        f" {c['decisions']} need a decision)",
        err=show_plan,
    )
    typer.echo(f"plan:     {plan_path}", err=show_plan)
    typer.echo(f"problems: {problems_path}", err=show_plan)
    if not show_plan:
        typer.echo('Give the plan to your agent, e.g. `claude "$(cat texclaim_fix_plan.md)"`.')


@app.command("export")
def export_report(
    folder: FolderArg = Path("."),
    fmt: Annotated[
        str,
        typer.Option(
            "--format",
            help="html | docx | pdf | docx-comments | matrix (evidence matrix, XLSX) | matrix-csv",
        ),
    ] = "html",
    pdf: Annotated[
        Path | None,
        typer.Option("--pdf", help="Compiled manuscript PDF to annotate (default <main>.pdf)"),
    ] = None,
) -> None:
    """Convert texclaim_report.md to HTML or Word, annotate a copy of the compiled PDF, or write
    a Word copy of the manuscript with a comment at each finding (docx-comments)."""
    import json

    from texclaim.reporting.write import REPORT_JSON, REPORT_MD, convert_report

    md = folder / REPORT_MD
    if not md.exists():
        raise _fail(f"{md} not found; run `texclaim check` first")
    if fmt not in ("html", "docx", "pdf", "docx-comments", "matrix", "matrix-csv"):
        raise _fail("--format must be html, docx, pdf, docx-comments, matrix or matrix-csv")
    if fmt in ("matrix", "matrix-csv"):
        from texclaim.corpus.report import matrix_csv, matrix_xlsx
        from texclaim.reporting import review

        rep = review.apply(json.loads((folder / REPORT_JSON).read_text(encoding="utf-8")), folder)
        lang = (rep.get("run") or {}).get("report_language") or "en"
        out = folder / ("texclaim_evidence_matrix." + ("xlsx" if fmt == "matrix" else "csv"))
        out.write_bytes(matrix_xlsx(rep, lang) if fmt == "matrix" else matrix_csv(rep, lang))
        typer.echo(str(out))
        return
    if fmt == "docx-comments":
        from texclaim.reporting import review
        from texclaim.reporting.docx_comments import export_comments_docx

        rep = review.apply(json.loads((folder / REPORT_JSON).read_text(encoding="utf-8")), folder)
        try:
            out, res = export_comments_docx(folder, rep)
        except (FileNotFoundError, RuntimeError) as e:
            raise _fail(str(e)) from e
        if res["unplaced"]:
            typer.echo(f"{res['unplaced']} findings not located; listed in a comment on the first"
                       " paragraph", err=True)  # fmt: skip
        typer.echo(str(out))
        return
    if fmt != "pdf":
        typer.echo(str(convert_report(md, fmt)))
        return
    from texclaim.reporting import review
    from texclaim.reporting.annotate import ANNOTATED_PDF, annotate_pdf, compiled_pdf

    rep = review.apply(json.loads((folder / REPORT_JSON).read_text(encoding="utf-8")), folder)
    src = pdf or compiled_pdf(folder, rep)
    if src is None or not src.is_file():
        raise _fail("no compiled PDF found; compile the paper or pass --pdf PATH")
    lang = (rep.get("run") or {}).get("report_language") or "en"
    res = annotate_pdf(src, rep, folder / ANNOTATED_PDF, lang)
    if res["unplaced"]:
        typer.echo(f"{len(res['unplaced'])} findings not located; listed in a note on page 1",
                   err=True)  # fmt: skip
    typer.echo(str(folder / ANNOTATED_PDF))


# ---- web app, knowledge graph, MCP -------------------------------------------------------------
@app.command()
def serve(
    host: Annotated[str | None, typer.Option("--host", help="Default 127.0.0.1")] = None,
    port: Annotated[int | None, typer.Option("--port", help="Default 8765")] = None,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = False,
    allow_host: Annotated[
        list[str] | None,
        typer.Option(
            "--allow-host",
            help="Another name this app may be reached by (e.g. a LAN hostname). Loopback, IP "
            "addresses and, with --host 0.0.0.0, this machine's own names are always allowed.",
        ),
    ] = None,
) -> None:
    """Start the web app (English/Spanish UI) on this machine."""
    import os

    import uvicorn

    from texclaim.web.app import create_app

    host = host or os.environ.get("TEXCLAIM_HOST") or "127.0.0.1"
    port = port or int(os.environ.get("TEXCLAIM_PORT") or 8765)
    if host not in ("127.0.0.1", "localhost", "::1"):
        typer.echo(
            "warning: the web app has no login; anyone who can reach this address can use "
            "your API keys",
            err=True,
        )
    url = f"http://{host}:{port}"
    typer.echo(f"texclaim web app: {url}")
    if open_browser:
        import threading
        import webbrowser

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app_ = create_app(host=host, allow_hosts=allow_host or [])
    uvicorn.run(app_, host=host, port=port, log_level="warning")


@app.command()
def graph(
    folder: FolderArg = Path("."),
    llm: Annotated[
        bool, typer.Option("--llm/--heuristic", help="Extract entities with the model.")
    ] = False,
) -> None:
    """Build the knowledge graph (.texclaim/graph.json) from the latest results."""
    from texclaim.check import make_verifier
    from texclaim.config import ConfigError, load_settings
    from texclaim.graph.build import build_graph_for, graph_path

    _open_state(folder).close()
    verifier = None
    if llm:
        try:
            verifier = make_verifier(load_settings(folder))
        except ConfigError as e:
            raise _fail(str(e)) from e
    g = build_graph_for(folder.resolve(), verifier=verifier)
    c = g["stats"]["counts"]
    typer.echo(
        f"{len(g['nodes'])} nodes ({', '.join(f'{v} {k}' for k, v in c.items())}), "
        f"{len(g['edges'])} edges -> {graph_path(folder.resolve())}"
    )


@app.command()
def mcp(folder: FolderArg = Path(".")) -> None:
    """Serve the paper's knowledge graph to agents over MCP (stdio)."""
    from texclaim.graph.mcp_server import serve_stdio

    serve_stdio(folder)


# ---- config ---------------------------------------------------------------------------------
@config_app.command("show")
def config_show(as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Show which keys are set (never their values) and the global defaults."""
    import json

    from texclaim import envconfig
    from texclaim.verifier.cli_agent import available_agents

    d = envconfig.describe()
    d["cli_agents"] = available_agents()
    if as_json:
        typer.echo(json.dumps(d, indent=2))
        return
    typer.echo(f"file: {d['file']}")
    typer.echo("keys:")
    for k, v in d["secrets"].items():
        src = " (from environment)" if v["from_environment"] else ""
        typer.echo(f"  {k:22} {'set' if v['set'] else '-'}{src}   {v['label']}")
    typer.echo("settings:")
    for k, v in d["settings"].items():
        typer.echo(f"  {k:26} {v['value'] or '-'}")
    agents = ", ".join(f"cli:{a}" for a in d["cli_agents"]) or "none"
    typer.echo(f"agent CLIs (no API key needed): {agents}")


@config_app.command("set")
def config_set(
    assignments: Annotated[list[str], typer.Argument(help="NAME=VALUE pairs")],
) -> None:
    """Set keys or defaults, e.g. `texclaim config set TEXCLAIM_MODEL=cli:claude`.

    Prefer `texclaim config set ANTHROPIC_API_KEY` (no value): it asks without echoing."""
    from texclaim import envconfig

    updates: dict[str, str | None] = {}
    for a in assignments:
        name, sep, value = a.partition("=")
        name = name.strip().upper()
        if not sep:
            if name not in envconfig.SECRETS:
                raise _fail(f"use NAME=VALUE for {name}")
            value = typer.prompt(name, hide_input=True)
        updates[name] = value
    try:
        path = envconfig.write(updates)
    except envconfig.ConfigValueError as e:
        raise _fail(str(e)) from e
    typer.echo(f"saved {', '.join(updates)} to {path}")


@config_app.command("unset")
def config_unset(names: Annotated[list[str], typer.Argument()]) -> None:
    """Remove keys or defaults from the .env file."""
    from texclaim import envconfig

    try:
        path = envconfig.write({n.upper(): None for n in names})
    except envconfig.ConfigValueError as e:
        raise _fail(str(e)) from e
    typer.echo(f"removed {', '.join(n.upper() for n in names)} from {path}")


@config_app.command("test")
def config_test(
    model: Annotated[
        str | None, typer.Option("--model", help="Default: the configured model")
    ] = None,
    openalex: Annotated[bool, typer.Option("--openalex")] = False,
    asta: Annotated[bool, typer.Option("--asta")] = False,
    vision: Annotated[
        bool,
        typer.Option(
            "--vision",
            help="Send a tiny image to the model that reads figures (TEXCLAIM_VISION_MODEL, else "
            "the default model); a llama.cpp server's answer is remembered (LLAMACPP_VISION=auto).",
        ),
    ] = False,
) -> None:
    """Send a tiny request to the model (or OpenAlex/Asta) and report whether it works."""
    import asyncio

    from texclaim import model_test
    from texclaim.config import load_settings, resolve_secret

    checks = []
    if vision:
        from texclaim.verifier import vision as vis

        s = load_settings(None)
        m = model or (s.vision_model if (s.vision_model or "").lower() not in vis.OFF else None)
        m = m or s.model
        if not m:
            raise _fail("no model configured; pass --model or set TEXCLAIM_VISION_MODEL")
        checks.append((f"{m} (image)", vis.probe(m)))
    if openalex:
        checks.append(("OpenAlex", model_test.test_openalex(resolve_secret("openalex_api_key"))))
    if asta:
        checks.append(("Asta", model_test.test_asta(resolve_secret("asta_api_key"))))
    if (model and not vision) or not checks:
        m = model or load_settings(None).model
        if not m:
            raise _fail("no model configured; pass --model or set TEXCLAIM_MODEL")
        checks.append((m, model_test.test_model(m)))
    failed = False
    for name, coro in checks:
        r = asyncio.run(coro)
        failed |= not r["ok"]
        detail = r.get("reply") if r["ok"] else r.get("error")
        typer.echo(f"[{'ok  ' if r['ok'] else 'FAIL'}] {name} ({r['seconds']} s): {detail}")
    if failed:
        raise typer.Exit(1)


@config_app.command("path")
def config_path() -> None:
    """Print the .env file texclaim reads and writes."""
    from texclaim import envconfig

    typer.echo(str(envconfig.env_file()))
