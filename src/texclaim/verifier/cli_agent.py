"""Use a logged-in coding-agent CLI (Claude Code, Codex, pi, Antigravity) as the model: no API key.

This is how a subscription (Claude Pro/Max, ChatGPT Plus/Pro/Business) pays for the checks.

Model strings: ``cli:claude``, ``cli:claude/haiku``, ``cli:codex``, ``cli:codex/gpt-5-mini``,
``cli:pi``, ``cli:pi/anthropic/claude-haiku-5-5``, ``cli:agy``, ``cli:agy/gemini-4-carbon-low``.
The part after the first ``/`` is passed to the CLI's ``--model`` flag.

Each call runs the CLI once in print mode, in an empty temporary directory, with tools disabled
where the CLI allows it (Claude Code, pi). Codex and Antigravity cannot disable tools: Codex runs
with a read-only sandbox, no approvals, no web search and without the user's config (no MCP
servers); Antigravity runs sandboxed in plan mode. Prompts contain third-party source text, so
prefer claude or pi when either is available.

Costs are recorded as 0: these CLIs bill the user's subscription, not per call.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.verifier.llm_client import (
    ProviderError,
    VerifierCall,
    VerifyRequest,
    output_model_for,
    parse_output,
)

AGENTS = ("claude", "codex", "pi", "agy")
NO_TOOLS_NOTE = (
    "Answer from the text in this message only. Do not run commands, read or modify files, "
    "or use any tool."
)
ARG_LIMIT = 100_000  # Linux caps a single argument at 128 KiB
KEY_VARS = {
    "claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
    "codex": ("OPENAI_API_KEY", "CODEX_API_KEY"),
}


def parse_model(model: str) -> tuple[str, str | None]:
    """'cli:claude/haiku' -> ('claude', 'haiku')."""
    rest = model.split(":", 1)[1] if ":" in model else model
    agent, _, sub = rest.partition("/")
    if agent not in AGENTS:
        raise ValueError(f"unknown CLI agent '{agent}'; use one of: {', '.join(AGENTS)}")
    return agent, sub or None


def available_agents() -> list[str]:
    return [a for a in AGENTS if shutil.which(a)]


def is_cli_model(model: str | None) -> bool:
    return bool(model) and model.startswith("cli:")


@dataclass
class AgentRun:
    text: str
    raw: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class CliAgentVerifier:
    model: str
    timeout: float = 600.0
    keep_keys: bool = field(default_factory=lambda: bool(os.environ.get("TEXCLAIM_CLI_KEEP_KEYS")))
    # thinking effort (low|medium|high|xhigh|max), passed in each CLI's own way; None = its default
    effort: str | None = None
    supports_schema = False  # the JSON schema goes into the prompt
    is_anthropic = False

    def __post_init__(self) -> None:
        self.agent, self.sub_model = parse_model(self.model)
        self.exe = shutil.which(self.agent)
        if not self.exe:
            raise ProviderError(f"'{self.agent}' is not installed or not on PATH")

    def context_window(self) -> int | None:
        return None

    def estimate_cost(self, _unit=None) -> float:
        return 0.0

    # ---- one CLI call -------------------------------------------------------------------
    def _effort_args(self) -> list[str]:
        e = self.effort
        if not e:
            return []
        if self.agent == "codex":  # codex: minimal|low|medium|high|xhigh
            return ["-c", f'model_reasoning_effort="{"xhigh" if e == "max" else e}"']
        if self.agent == "pi":
            return ["--thinking", e]
        return ["--effort", e]  # claude and agy: low|medium|high|xhigh|max

    def _command(
        self, system: str, prompt: str, workdir: Path, images: list[Path] | None = None
    ) -> tuple[list[str], bytes | None]:
        """The command line and stdin of one call. `images` (PNG files in `workdir`) are sent the
        way each CLI takes them: Claude Code as image blocks over `--input-format stream-json`,
        Codex with `--image`, pi as `@file` arguments. Tool and sandbox flags stay the same."""
        exe = self.exe
        assert exe
        images = images or []
        if images and self.agent == "agy":
            raise ProviderError("cli:agy cannot read images; choose another vision model")
        if self.agent == "claude":
            if images:
                cmd = [exe, "-p", "--input-format", "stream-json", "--output-format",
                       "stream-json", "--verbose", "--tools", "", "--no-session-persistence",
                       "--system-prompt", system]  # fmt: skip
                if self.sub_model:
                    cmd += ["--model", self.sub_model]
                cmd += self._effort_args()
                content = [{"type": "text", "text": prompt}] + [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                 "data": base64.b64encode(p.read_bytes()).decode()}}
                    for p in images
                ]  # fmt: skip
                msg = {"type": "user", "message": {"role": "user", "content": content}}
                return cmd, (json.dumps(msg) + "\n").encode()
            cmd = [exe, "-p", "--output-format", "json", "--tools", "",
                   "--no-session-persistence", "--system-prompt", system]  # fmt: skip
            if self.sub_model:
                cmd += ["--model", self.sub_model]
            return cmd + self._effort_args(), prompt.encode()
        if self.agent == "codex":
            # no system-prompt flag that keeps Codex's harness intact: both parts go via stdin
            cmd = [exe, "exec", "--json", "--ephemeral", "--skip-git-repo-check",
                   "--ignore-user-config", "--ignore-rules", "--sandbox", "read-only",
                   "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                   "--color", "never"]  # fmt: skip
            if self.sub_model:
                cmd += ["--model", self.sub_model]
            cmd += [f"--image={p}" for p in images] + self._effort_args()
            cmd.append("-")
            return cmd, f"{NO_TOOLS_NOTE}\n\n{system}\n\n{prompt}".encode()
        if self.agent == "pi":
            cmd = [exe, "-p", "--mode", "json", "--no-tools", "--no-session", "--no-context-files",
                   "--no-skills", "--no-extensions", "--no-prompt-templates", "--offline",
                   "--system-prompt", system]  # fmt: skip
            if self.sub_model:
                cmd += ["--model", self.sub_model]
            cmd += self._effort_args() + [f"@{p}" for p in images]
            return cmd, prompt.encode()
        # agy: no stdin prompt and no way to disable tools; long prompts go through a file
        full = f"{system}\n\n{prompt}"
        if len(full.encode()) > ARG_LIMIT:
            (workdir / "prompt.md").write_text(full, encoding="utf-8")
            full = (
                "Read the file prompt.md in the current directory. It contains your instructions "
                "and the data. Follow its instructions exactly and reply only with what it asks "
                "for. Do not modify any file and do not run commands."
            )
        cmd = [exe, "--output-format", "json", "--sandbox", "--mode", "plan",
               "--print-timeout", f"{int(self.timeout)}s"]  # fmt: skip
        if self.sub_model:
            cmd += ["--model", self.sub_model]
        cmd += self._effort_args() + ["-p", full]
        return cmd, None

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        if not self.keep_keys:
            for k in KEY_VARS.get(self.agent, ()):  # use the CLI's own login, not an API key
                env.pop(k, None)
        return env

    async def run(self, system: str, prompt: str, images: list[bytes] | None = None) -> AgentRun:
        """One call. Evaluations may answer it from their answer bank (`texclaim.verifier.bank`:
        only when `TEXCLAIM_ANSWER_BANK` is set) and cap it at their deadline."""
        from texclaim.verifier import bank

        if not os.environ.get(bank.ENV_PATH) and not os.environ.get(bank.ENV_STOP):
            return await self._run(system, prompt, images)
        payload = {"system": system, "prompt": prompt,
                   "images": [hashlib.sha256(p).hexdigest() for p in images or []]}  # fmt: skip

        async def call() -> dict:
            r = await self._run(system, prompt, images, bank.time_left())
            return {"text": r.text, "input_tokens": r.input_tokens,
                    "output_tokens": r.output_tokens}  # fmt: skip

        got = await bank.banked("cli", self.model, payload, call)
        return AgentRun(got["text"], "", got.get("input_tokens"), got.get("output_tokens"))

    async def _run(self, system: str, prompt: str, images: list[bytes] | None = None,
                   limit: float | None = None) -> AgentRun:  # fmt: skip
        """One CLI process. `limit`: seconds left before an evaluation's deadline (the call is
        ended then, like a timeout)."""
        wait = self.timeout + 30 if limit is None else max(1.0, min(self.timeout + 30, limit))
        with tempfile.TemporaryDirectory(prefix="texclaim-agent-") as tmp:
            workdir = Path(tmp)
            files = []
            for i, png in enumerate(images or [], start=1):
                f = workdir / f"figure-{i}.png"
                f.write_bytes(png)
                files.append(f)
            cmd, stdin = self._command(system, prompt, workdir, files)
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=workdir, env=self._env(),
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )  # fmt: skip
            try:
                out, err = await asyncio.wait_for(proc.communicate(stdin), wait)
            except TimeoutError as e:
                proc.kill()
                await proc.wait()
                raise ProviderError(f"{self.agent} timed out after {int(wait)} s") from e
        stdout = out.decode("utf-8", "replace")
        stderr = err.decode("utf-8", "replace").strip()
        try:
            return parse_agent_output(self.agent, stdout)
        except ProviderError:
            raise
        except Exception as e:  # noqa: BLE001
            detail = stderr[-300:] or stdout[-300:] or f"exit code {proc.returncode}"
            raise ProviderError(f"{self.agent} failed: {detail}") from e

    # ---- verifier protocol ---------------------------------------------------------------
    async def verify(self, request: VerifyRequest) -> VerifierCall:
        system, user = split_messages(request.messages)
        res = await self.run(system, user, request.images or None)
        call = VerifierCall(None, res.text, res.input_tokens, res.output_tokens, 0.0)
        try:
            call.output = parse_output(res.text, output_model_for(request))
        except ValueError as e:
            call.error = f"invalid JSON for the schema: {str(e)[:200]}"
        return call

    async def translate(self, text: str, language: str) -> str:
        from texclaim.verifier.prompts import TRANSLATE_SYSTEM

        res = await self.run(TRANSLATE_SYSTEM.format(language=language), text)
        return res.text.strip()

    async def ask(self, messages: list[dict], max_tokens: int = 2000) -> tuple[str | None, float]:
        system, user = split_messages(messages)
        try:
            res = await self.run(system, user)
        except ProviderError:
            return None, 0.0
        return res.text, 0.0

    async def screen(
        self, texts: list[str], profile: str = "academic"
    ) -> tuple[set[int] | None, float | None]:
        from texclaim.internal import parse_screen, screen_messages

        system, user = split_messages(screen_messages(texts, profile))
        try:
            res = await self.run(system, user)
        except ProviderError:
            return None, None
        return parse_screen(res.text, len(texts)), 0.0

    async def extract_entities(self, items: list[tuple[str, str]]):
        from texclaim.graph.entities import entity_messages, parse_entities

        system, user = split_messages(entity_messages(items))
        try:
            res = await self.run(system, user)
        except ProviderError:
            return None, None
        return parse_entities(res.text, items), 0.0


def split_messages(messages: list[dict]) -> tuple[str, str]:
    def text(c) -> str:
        return c if isinstance(c, str) else "\n".join(p["text"] for p in c)

    system = "\n\n".join(text(m["content"]) for m in messages if m["role"] == "system")
    user = "\n\n".join(text(m["content"]) for m in messages if m["role"] != "system")
    return system, user


def parse_agent_output(agent: str, stdout: str) -> AgentRun:
    """The assistant's final text from each CLI's JSON output."""
    if agent == "claude":
        lines = [ln for ln in stdout.strip().splitlines() if ln.strip()]
        d = json.loads(lines[-1])
        for ln in reversed(lines):  # stream-json (image input): the last "result" event
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "result":
                d = ev
                break
        if d.get("is_error") or d.get("subtype", "success") != "success":
            raise ProviderError(f"claude: {str(d.get('result') or d.get('subtype'))[:300]}")
        u = d.get("usage") or {}
        tokens_in = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens"))  # fmt: skip
        return AgentRun(d.get("result") or "", stdout, tokens_in, u.get("output_tokens"))
    if agent == "codex":
        text, usage, error = None, {}, None
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            item = ev.get("item") or {}
            if ev.get("type") == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text") or ""
            elif ev.get("type") == "turn.completed":
                usage = ev.get("usage") or {}
            elif ev.get("type") in ("turn.failed", "error"):
                e = ev.get("error") or ev.get("message") or ev
                error = e.get("message") if isinstance(e, dict) else str(e)
        if error and text is None:
            raise ProviderError(f"codex: {str(error)[:300]}")
        if text is None:
            raise ValueError("no agent message in codex output")
        out = usage.get("output_tokens")
        if out is not None:
            out += usage.get("reasoning_output_tokens") or 0
        return AgentRun(text, stdout, usage.get("input_tokens"), out)
    if agent == "pi":
        final = None
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            msg = ev.get("message") or {}
            if ev.get("type") == "message_end" and msg.get("role") == "assistant":
                final = msg
        if final is None:
            raise ValueError("no assistant message in pi output")
        if final.get("stopReason") == "error":
            raise ProviderError(f"pi: {str(final.get('errorMessage'))[:300]}")
        text = "".join(
            p.get("text", "") for p in final.get("content", []) if p.get("type") == "text"
        )
        usage = final.get("usage") or {}
        return AgentRun(text, stdout, usage.get("input"), usage.get("output"))
    # agy
    d = json.loads(stdout.strip().splitlines()[-1])
    if d.get("status") != "SUCCESS":
        raise ProviderError(f"agy: {str(d.get('error') or d.get('status'))[:300]}")
    u = d.get("usage") or {}
    return AgentRun(d.get("response") or "", stdout, u.get("input_tokens"), u.get("output_tokens"))
