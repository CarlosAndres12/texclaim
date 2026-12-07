"""`texclaim attribution …` (PLAN_V4 §8): the sources attributions name and transcript speakers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

attribution_app = typer.Typer(
    help="Attributions and quotations: list what the last check found, map an attribution to a "
    "source, name a transcript's speaker.",
    no_args_is_help=True,
)
PaperOpt = Annotated[Path, typer.Option("--paper", help="Project folder (default: current).")]


def _fail(msg: str, code: int = 2) -> typer.Exit:
    typer.echo(f"error: {msg}", err=True)
    return typer.Exit(code)


def _check(v: dict) -> str:
    out = f" → {v['verdict']}" if v.get("verdict") else ""
    if v.get("reason_code") and v["reason_code"] != "NONE":
        out += f" ({v['reason_code']})"
    return out


@attribution_app.command("list")
def attribution_list(
    paper: Annotated[Path, typer.Argument(help="Project folder.")] = Path("."),
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Attributions with the source each names (ties and candidates), quotations with where
    they were found, and the transcripts' speakers (as of the last check)."""
    from texclaim.quotes.mapping import view

    v = view(paper.resolve())
    if as_json:
        typer.echo(json.dumps(v, indent=2, ensure_ascii=False))
        return
    if not v["items"] and not v["quotes"] and not v["speakers"]:
        typer.echo("no attributions or quotations found (run `texclaim check` first)")
        return
    typer.echo("Attributions:")
    for a in v["items"]:
        src = a.get("label") or ""
        if a["status"] == "tie":
            src = "tie: " + " | ".join(c["target"] for c in a.get("candidates") or [])
        elif a["status"] in ("unresolved", "none_by_you"):
            src = "-"
        typer.echo(f"  {a['file']}:{a['line']}  \"{a['phrase']}\"  [{a['status']}] {src}"
                   + _check(a))  # fmt: skip
    typer.echo("Quotations:")
    for q in v["quotes"]:
        where = f"{q.get('name')} {q.get('timestamp') or ''}".strip() if q.get("name") else "-"
        who = q.get("person") or q.get("label") or ""
        typer.echo(f"  {q['file']}:{q['line']}  “{(q.get('quote') or '')[:70]}” "
                   f"({q.get('speaker') or '?'})  [{q['status']}] {where}"
                   + (f", said by {who}" if who else "") + _check(q))  # fmt: skip
    if v["speakers"]:
        typer.echo("Speakers:")
        for s in v["speakers"]:
            person = s.get("person") or "(not mapped)"
            mine = " (set by you)" if s.get("set_by_you") else ""
            typer.echo(f"  {s['name']}  {s['label']} → {person}{mine}  {s['turns']} turn(s)")


@attribution_app.command("map")
def attribution_map(
    phrase: Annotated[str, typer.Argument(help='The attribution as written ("the council").')],
    target: Annotated[
        str | None,
        typer.Argument(
            help="key:KEY, doc:DOCUMENT, speaker:NAME, a candidate's name, or none; "
            "omit to forget your choice."
        ),
    ] = None,
    paper: PaperOpt = Path("."),
) -> None:
    """Say which source an attribution names (remembered in .texclaim/verdicts.json and used
    for every statement with that attribution). Only when the user decides it."""
    from texclaim.config import ConfigError
    from texclaim.quotes.mapping import set_mapping

    try:
        rec = set_mapping(paper.resolve(), phrase, target)
    except ConfigError as e:
        raise _fail(str(e)) from e
    typer.echo(f'"{phrase}" -> {rec["target"]}' if rec else f'"{phrase}": choice forgotten')
    typer.echo("run `texclaim check` to check the statements against it")


@attribution_app.command("speaker")
def attribution_speaker(
    transcript: Annotated[str, typer.Argument(help="Transcript (as listed) or * for all.")],
    label: Annotated[str, typer.Argument(help='The speaker label ("Speaker 3", "REYES").')],
    name: Annotated[str | None, typer.Argument(help="The person; omit to forget.")] = None,
    paper: PaperOpt = Path("."),
) -> None:
    """Name the person behind a transcript's speaker label. Only when the user decides it."""
    from texclaim.config import ConfigError
    from texclaim.quotes.mapping import set_speaker

    try:
        set_speaker(paper.resolve(), transcript, label, name)
    except ConfigError as e:
        raise _fail(str(e)) from e
    typer.echo(f"{label} -> {name}" if name else f"{label}: name forgotten")
    typer.echo("run `texclaim check` to check the quotes again")
