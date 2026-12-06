"""Listing the models of agent CLIs, with fake CLIs on PATH (no real CLI or model is called)."""

import asyncio
import json
import stat

import pytest

from texclaim.verifier import cli_models
from texclaim.verifier.cli_agent import parse_model

PI_TABLE = """provider  model                    context  max-out  thinking  images
anthropic claude-haiku-5-5         1M       128K     yes       yes
omlx      Inkling-2-Mini-MLX-8bit  786.4K   32.8K    yes       yes
"""
AGY_OUT = "Fetching available models...\ngemini-4-carbon-low\tGemini 4 Carbon (Low)\n"
CODEX_JSON = json.dumps({"models": [
    {"slug": "gpt-b", "display_name": "B", "visibility": "list", "priority": 2},
    {"slug": "gpt-hidden", "visibility": "hide", "priority": 0},
    {"slug": "gpt-a", "display_name": "A", "visibility": "list", "priority": 1},
]})  # fmt: skip


def fake_cli(bin_dir, name, body):
    exe = bin_dir / name
    exe.write_text(f"#!/bin/sh\nPATH=/usr/bin:/bin\n{body}\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def bin_dir(tmp_path, monkeypatch):
    d = tmp_path / "bin"
    d.mkdir()
    monkeypatch.setenv("PATH", str(d))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    cli_models.clear_cache()
    yield d
    cli_models.clear_cache()


def run(agent, **kw):
    return asyncio.run(cli_models.list_agent_models(agent, **kw))


def test_parsers():
    assert cli_models.parse_pi(PI_TABLE) == [
        ("anthropic/claude-haiku-5-5", "1M context"),
        ("omlx/Inkling-2-Mini-MLX-8bit", "786.4K context"),
    ]
    assert cli_models.parse_pi("No models match\n") == []
    assert cli_models.parse_agy(AGY_OUT) == [("gemini-4-carbon-low", "Gemini 4 Carbon (Low)")]
    assert [m for m, _ in cli_models.parse_codex(CODEX_JSON)] == ["gpt-a", "gpt-b"]


def test_lists_from_each_cli(bin_dir):
    fake_cli(bin_dir, "pi", f"cat <<'X'\n{PI_TABLE}X")
    fake_cli(bin_dir, "agy", f"cat <<'X'\n{AGY_OUT}X")
    fake_cli(bin_dir, "codex", f"cat <<'X'\n{CODEX_JSON}\nX")
    fake_cli(bin_dir, "claude", "exit 1")
    pi = run("pi")
    assert pi["source"] == "cli" and pi["installed"]
    ids = [m["id"] for m in pi["models"]]
    assert "omlx/Inkling-2-Mini-MLX-8bit" in ids
    # the id after cli:pi/ keeps pi's provider/model form
    assert parse_model(f"cli:pi/{ids[1]}") == ("pi", "omlx/Inkling-2-Mini-MLX-8bit")
    assert [m["id"] for m in run("agy")["models"]] == ["gemini-4-carbon-low"]
    assert [m["id"] for m in run("codex")["models"]] == ["gpt-a", "gpt-b"]
    claude = run("claude")  # no list command: aliases and full names, the CLI is not run
    assert claude["source"] == "curated" and "haiku" in [m["id"] for m in claude["models"]]


def test_failures_fall_back_and_cache(bin_dir, tmp_path):
    fake_cli(bin_dir, "agy", "echo 'not logged in' >&2; exit 3")
    r = run("agy")
    assert r["source"] == "curated" and "not logged in" in r["error"] and r["models"]
    fake_cli(bin_dir, "pi", "sleep 5")
    r = run("pi", timeout=0.3)
    assert r["source"] == "curated" and "no answer" in r["error"]
    # codex: a failing command falls back to its own models cache
    fake_cli(bin_dir, "codex", "exit 1")
    (tmp_path / "codex").mkdir()
    (tmp_path / "codex" / "models_cache.json").write_text(CODEX_JSON)
    assert run("codex")["source"] == "cache"
    # cached until refresh
    calls = tmp_path / "calls"
    fake_cli(bin_dir, "agy", f"echo x >> {calls}; printf 'm1\\tM1\\n'")
    assert run("agy", refresh=True)["models"][0]["id"] == "m1"
    run("agy")
    assert calls.read_text().count("x") == 1


def test_not_installed_and_unknown(bin_dir):
    r = run("codex")
    assert not r["installed"] and r["source"] == "curated" and r["models"]
    with pytest.raises(ValueError):
        run("nope")
