"""`texclaim corpus …` and `texclaim doc …` (PLAN_V4 §8)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

corpus_app = typer.Typer(
    help="Folders of documents checked against: index, status, search, forget, match.",
    no_args_is_help=True,
)
doc_app = typer.Typer(
    help="Documents of the attached folders: list, show (what a document supports or "
    "contradicts), set (date, version, precedence, exclude).",
    no_args_is_help=True,
)

DirArg = Annotated[Path, typer.Argument(help="The folder of documents.")]
PaperOpt = Annotated[Path, typer.Option("--paper", help="Project folder (default: current).")]


def _fail(msg: str, code: int = 2) -> typer.Exit:
    typer.echo(f"error: {msg}", err=True)
    return typer.Exit(code)


def _settings(paper: Path):
    from texclaim.config import ConfigError, load_settings
    from texclaim.corpus.service import with_recorded_folders

    try:
        return with_recorded_folders(paper.resolve(), load_settings(paper))
    except ConfigError as e:
        raise _fail(str(e)) from e


def _library(paper: Path):
    from texclaim.config import ConfigError
    from texclaim.corpus.service import open_library

    settings = _settings(paper)
    if not settings.corpus.folders:
        raise _fail("no folder of documents is attached to this project; use "
                    "`texclaim check PAPER --corpus DIR`")  # fmt: skip
    try:
        return open_library(paper.resolve(), settings)
    except ConfigError as e:
        raise _fail(str(e)) from e


@corpus_app.command("index")
def corpus_index(
    folder: DirArg,
    workers: Annotated[int | None, typer.Option("--workers", help="Reading processes.")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Read every document of a folder into its index (incremental: unchanged files are
    skipped). The index stores the documents' extracted text in the global cache."""
    from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn

    from texclaim.config import ConfigError
    from texclaim.corpus.index import Corpus

    try:
        c = Corpus(folder)
    except ConfigError as e:
        raise _fail(str(e)) from e
    try:
        with Progress(TextColumn("{task.description}"), BarColumn(), MofNCompleteColumn(),
                      transient=True, disable=as_json) as bar:  # fmt: skip
            task = bar.add_task("reading", total=None)

            def on(p) -> None:
                bar.update(task, total=p.total, completed=p.done,
                           description=f"reading {p.path[-50:]}")  # fmt: skip

            st = c.index(on_progress=on, workers=workers)
        status = c.status()
    except ConfigError as e:
        raise _fail(str(e)) from e
    finally:
        c.close()
    if as_json:
        typer.echo(json.dumps({"stats": st.to_json(), "status": status}, indent=2))
        return
    typer.echo(f"{status['files']} files: {st.read} read, {st.unchanged} unchanged, "
               f"{st.restamped} touched only, {st.removed} removed, {st.errors} errors "
               f"({st.seconds:.1f} s)")  # fmt: skip
    _print_status(status)


def _print_status(st: dict) -> None:
    bad = st["unreadable_files"]
    typer.echo(f"{st['documents']} documents readable; {bad} file(s) could not be read")
    typer.echo(f"index: {st['index']} ({st['index_bytes'] // 1024} KB)")
    typer.echo("the index stores the text extracted from the documents; "
               "`texclaim corpus forget DIR` deletes it")  # fmt: skip


@corpus_app.command("status")
def corpus_status(
    folder: DirArg,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    unreadable: Annotated[
        bool, typer.Option("--unreadable", help="List the files that could not be read.")
    ] = False,
) -> None:
    """Where a folder's index is, what it holds, and what could not be read."""
    from texclaim.config import ConfigError
    from texclaim.corpus.index import Corpus

    try:
        c = Corpus(folder, create=False)
    except ConfigError as e:
        raise _fail(str(e)) from e
    try:
        st = c.status()
        bad = c.unreadable()
    finally:
        c.close()
    if as_json:
        typer.echo(json.dumps({**st, "unreadable": bad}, indent=2))
        return
    typer.echo(f"{st['root']}: {st['files']} files, indexed {st['indexed_at'] or '-'}")
    _print_status(st)
    if unreadable:
        for x in bad:
            typer.echo(f"  {x['path']}: {x['status']} ({x['reason']})")


@corpus_app.command("search")
def corpus_search(
    folder: DirArg,
    query: Annotated[str, typer.Argument(help="Words to look for.")],
    limit: Annotated[int, typer.Option("--limit")] = 10,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Passages of an indexed folder that match a query (no model call)."""
    from texclaim.config import ConfigError
    from texclaim.corpus.index import Corpus

    try:
        c = Corpus(folder, create=False)
    except ConfigError as e:
        raise _fail(str(e)) from e
    try:
        out = search(c, query, limit)
    finally:
        c.close()
    if as_json:
        typer.echo(json.dumps(out, indent=2, ensure_ascii=False))
        return
    for h in out:
        where = h["page_label"] or f"p. {h['page']}"
        typer.echo(f"{h['path']} · {where} · {h['chunk_id']}")
        typer.echo("    " + " ".join(h["text"].split())[:300])


def search(c, query: str, limit: int = 10) -> list[dict]:
    """Search one folder's index: passages with document path, page and text."""
    from texclaim.corpus.retrieve import fts_match

    q = fts_match(query)
    if not q:
        return []
    rows = c.conn.execute(
        "SELECT f.chunk_id, bm25(chunk_fts) AS s, c.text, c.page_start, d.path, d.title,"
        " d.doc_id FROM chunk_fts f JOIN chunks c ON c.chunk_id = f.chunk_id"
        " JOIN documents d ON d.doc_id = c.doc_id WHERE chunk_fts MATCH ?"
        " ORDER BY s, f.chunk_id LIMIT ?",
        (q, limit),
    ).fetchall()
    out = []
    for r in rows:
        lab = c.conn.execute("SELECT label FROM pages WHERE doc_id=? AND page_index=?",
                             (r["doc_id"], r["page_start"])).fetchone()  # fmt: skip
        out.append({"path": r["path"], "title": r["title"], "page": r["page_start"],
                    "page_label": lab[0] if lab else None, "chunk_id": r["chunk_id"],
                    "score": round(-r["s"], 4), "text": r["text"]})  # fmt: skip
    return out


@corpus_app.command("forget")
def corpus_forget(folder: DirArg) -> None:
    """Delete a folder's index (the text extracted from its documents). The documents are not
    touched."""
    from texclaim.corpus.index import forget, index_dir

    d = index_dir(folder.resolve())
    if forget(folder):
        typer.echo(f"deleted {d}")
    else:
        typer.echo(f"no index for {folder.resolve()}")


@corpus_app.command("match")
def corpus_match(
    key: Annotated[str, typer.Argument(help="The cited key (bib key, lnk-…, fn-…).")],
    document: Annotated[
        str | None, typer.Argument(help="The folder document (as listed); omit to forget.")
    ] = None,
    paper: PaperOpt = Path("."),
) -> None:
    """Say which folder document a cited source is, when several match equally well
    (remembered in .texclaim/verdicts.json). Only when the user decides it."""
    from texclaim.config import ConfigError
    from texclaim.corpus.match import set_match

    with _library(paper) as lib:
        try:
            set_match(paper.resolve(), lib, key, document)
        except ConfigError as e:
            raise _fail(str(e)) from e
    typer.echo(f"{key} -> {document}" if document else f"{key}: choice forgotten")
    typer.echo("run `texclaim check` to read it from the folder")


# ---- documents ------------------------------------------------------------------------------
@doc_app.command("list")
def doc_list(
    paper: Annotated[Path, typer.Argument(help="Project folder.")] = Path("."),
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Documents of the attached folders, with date, version and precedence."""
    from texclaim.corpus.service import documents_json

    with _library(paper) as lib:
        docs = documents_json(lib)
    if as_json:
        typer.echo(json.dumps(docs, indent=2, ensure_ascii=False))
        return
    for d in docs:
        notes = [x for x in (d.get("date"), d.get("version"),
                             "authoritative" if d.get("authoritative") else None,
                             "amendment" if d.get("amendment") else None,
                             f"superseded by {d['superseded_by']}" if d.get("superseded_by")
                             else None, "excluded" if d.get("exclude") else None) if x]  # fmt: skip
        typer.echo(f"{d['ref']}" + (f"  ({', '.join(notes)})" if notes else ""))


@doc_app.command("set")
def doc_set(
    document: Annotated[str, typer.Argument(help="The document, as `doc list` shows it.")],
    paper: Annotated[Path, typer.Argument(help="Project folder.")] = Path("."),
    date: Annotated[str | None, typer.Option("--date", help="YYYY, YYYY-MM or YYYY-MM-DD")] = None,
    version: Annotated[str | None, typer.Option("--version", help="e.g. v2, final")] = None,
    authoritative: Annotated[
        bool | None, typer.Option("--authoritative/--not-authoritative")
    ] = None,
    exclude: Annotated[bool | None, typer.Option("--exclude/--include")] = None,
    supersedes: Annotated[
        list[str] | None, typer.Option("--supersedes", help="A document this one replaces.")
    ] = None,
    clear: Annotated[
        list[str] | None,
        typer.Option("--clear", help="Forget your value for a field (date, version, …)."),
    ] = None,
) -> None:
    """Set a document's date, version or precedence, or exclude it (kept in
    .texclaim/verdicts.json; used by the next check). Only when the user decides it."""
    from texclaim.config import ConfigError
    from texclaim.corpus.service import set_document

    changes: dict = {}
    for k, v in (("date", date), ("version", version), ("authoritative", authoritative),
                 ("exclude", exclude), ("supersedes", supersedes)):  # fmt: skip
        if v is not None:
            changes[k] = v
    for k in clear or []:
        changes[k] = None
    if not changes:
        raise _fail("nothing to set; see --help")
    with _library(paper) as lib:
        try:
            rec = set_document(paper.resolve(), lib, document, changes)
        except ConfigError as e:
            raise _fail(str(e)) from e
    typer.echo(f"{document}: {json.dumps(rec or {}, ensure_ascii=False)}")
    typer.echo("run `texclaim check` to use it")


@doc_app.command("show")
def doc_show(
    document: Annotated[str, typer.Argument(help="The document, as `doc list` shows it.")],
    paper: Annotated[Path, typer.Argument(help="Project folder.")] = Path("."),
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """What one document supports, partly supports or contradicts (from the last report)."""
    from texclaim.corpus.report import document_view
    from texclaim.reporting.write import REPORT_JSON

    js = paper / REPORT_JSON
    if not js.exists():
        raise _fail(f"{js} not found; run `texclaim check` first")
    rep = json.loads(js.read_text(encoding="utf-8"))
    view = document_view(rep, document)
    if as_json:
        typer.echo(json.dumps(view, indent=2, ensure_ascii=False))
        return
    total = sum(len(view[k]) for k in ("supports", "partial", "contradicts", "not_found", "other"))
    typer.echo(f"{document}: used by {total} check(s)")
    for k, title in (("supports", "supports"), ("partial", "partly supports"),
                     ("contradicts", "contradicts"), ("not_found", "does not settle"),
                     ("other", "other")):  # fmt: skip
        if not view[k]:
            continue
        typer.echo(f"\n{title} ({len(view[k])}):")
        for x in view[k]:
            typer.echo(f"  {x['file']}:{x['line']} {x['claim_key'] or ''}: {x['claim_text'][:150]}")
            for q in x["quotes"][:1]:
                where = q.get("timestamp") or q.get("cell") or f"p. {q.get('page')}"
                typer.echo(f'      "{" ".join(q["text"].split())[:200]}" ({where})')
