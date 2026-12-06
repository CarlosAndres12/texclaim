"""The models each agent CLI offers, for the settings page. Never calls a model.

- pi: ``pi --offline --list-models`` (``provider/model`` ids, local providers such as oMLX included
  when their key is set);
- Codex: ``codex debug models`` (the catalog Codex itself uses), else
  ``~/.codex/models_cache.json``;
- Antigravity: ``agy models``;
- Claude Code: no list command; its ``--model`` aliases and current full names.

Results are cached in memory for a few minutes; a CLI that hangs or fails gives the curated list.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import tempfile
import time
from pathlib import Path

from texclaim.verifier.cli_agent import AGENTS

TIMEOUT = 15.0
TTL = 300.0  # seconds a successful listing is reused
ERROR_TTL = 30.0
CURATED: dict[str, list[tuple[str, str]]] = {
    "claude": [
        ("haiku", "Latest Haiku (alias)"), ("sonnet", "Latest Sonnet (alias)"),
        ("opus", "Latest Opus (alias)"), ("fable", "Latest Fable (alias)"),
        ("claude-haiku-5-5", "Claude Haiku 5.5"), ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
        ("claude-opus-5-5", "Claude Opus 5.5"),
    ],
    "codex": [("gpt-5-mini", "GPT-5 mini"), ("gpt-5", "GPT-5")],
    "pi": [
        ("anthropic/claude-haiku-5-5", ""), ("openai/gpt-5-mini", ""),
        ("google/gemini-2.5-flash", ""),
    ],
    "agy": [("gemini-4-carbon-low", "Gemini 4 Carbon (Low)")],
}  # fmt: skip
COMMANDS = {
    "pi": ["--offline", "--list-models"],
    "codex": ["debug", "models"],
    "agy": ["models"],
}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

_cache: dict[str, tuple[float, dict]] = {}


def _models(pairs: list[tuple[str, str]]) -> list[dict]:
    seen: set[str] = set()
    out = []
    for mid, label in pairs:
        if mid and mid not in seen:
            seen.add(mid)
            out.append({"id": mid, "label": label})
    return out


def parse_pi(text: str) -> list[tuple[str, str]]:
    """The table of ``pi --list-models``: provider, model, context, max-out, thinking, images."""
    out, table = [], False
    for line in ANSI.sub("", text).splitlines():
        cols = line.split()
        if cols[:2] == ["provider", "model"]:
            table = True
            continue
        if not table or len(cols) < 2 or "/" in cols[0]:
            continue
        label = f"{cols[2]} context" if len(cols) > 2 else ""
        out.append((f"{cols[0]}/{cols[1]}", label))
    return out


def parse_agy(text: str) -> list[tuple[str, str]]:
    """``agy models``: ``id<TAB>display name`` per line, after a "Fetching..." line."""
    out = []
    for line in ANSI.sub("", text).splitlines():
        mid, tab, label = line.strip().partition("\t")
        if tab and mid and " " not in mid:
            out.append((mid, label.strip()))
    return out


def parse_codex(text: str) -> list[tuple[str, str]]:
    """Codex's model catalog (``codex debug models`` or models_cache.json); hidden ones dropped."""
    data = json.loads(text)
    models = data.get("models", []) if isinstance(data, dict) else data
    shown = [m for m in models if isinstance(m, dict) and m.get("slug")]
    shown = [m for m in shown if m.get("visibility", "list") != "hide"]
    shown.sort(key=lambda m: m.get("priority", 1_000))
    return [(m["slug"], m.get("display_name") or "") for m in shown]


PARSERS = {"pi": parse_pi, "agy": parse_agy, "codex": parse_codex}


def _codex_cache() -> list[tuple[str, str]]:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        return parse_codex((home / "models_cache.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, AttributeError):
        return []


async def _run(exe: str, args: list[str], timeout: float) -> str:
    with tempfile.TemporaryDirectory(prefix="texclaim-models-") as tmp:
        proc = await asyncio.create_subprocess_exec(
            exe, *args, cwd=tmp, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True,  # a timeout kills the CLI and anything it started
        )  # fmt: skip
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError:
            try:
                if hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise TimeoutError(f"no answer in {timeout:.0f} s") from None
    if proc.returncode:
        msg = (err or out).decode(errors="replace").strip().splitlines()
        raise RuntimeError(msg[-1] if msg else f"exit code {proc.returncode}")
    return out.decode(errors="replace")


async def _list(agent: str, timeout: float) -> dict:
    exe = shutil.which(agent)
    result = {"agent": agent, "installed": bool(exe), "source": "curated", "error": None}
    found: list[tuple[str, str]] = []
    if exe and agent in COMMANDS:
        try:
            found = PARSERS[agent](await _run(exe, COMMANDS[agent], timeout))
            result["source"] = "cli"
        except Exception as e:  # noqa: BLE001 - any failure falls back to the curated list
            result["error"] = str(e) or type(e).__name__
        if not found and agent == "codex":
            found = _codex_cache()
            if found:
                result["source"] = "cache"
        if not found and result["source"] == "cli":
            result["source"], result["error"] = "curated", "the CLI listed no models"
    result["models"] = _models(found or CURATED.get(agent, []))
    return result


async def list_agent_models(agent: str, *, refresh: bool = False, timeout: float = TIMEOUT) -> dict:
    """{"agent", "installed", "source": cli|cache|curated, "error", "models": [{"id", "label"}]}."""
    if agent not in AGENTS:
        raise ValueError(f"unknown CLI agent '{agent}'; use one of: {', '.join(AGENTS)}")
    hit = _cache.get(agent)
    if hit and not refresh and time.monotonic() < hit[0]:
        return hit[1]
    result = await _list(agent, timeout)
    ttl = ERROR_TTL if result["error"] or not result["installed"] else TTL
    _cache[agent] = (time.monotonic() + ttl, result)
    return result


def clear_cache() -> None:
    _cache.clear()
