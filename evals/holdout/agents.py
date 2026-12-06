"""Non-interactive calls to the Gemini models of the Antigravity CLI (`agy`) for the held-out set.

Every call runs from a new, empty temporary folder (no repository, AGENTS.md or memory files),
sandboxed in plan mode, with the frozen prompt text filled in verbatim. Only Gemini models are
accepted. Each call's metadata (role, document id, model, seconds, tokens, status; never text)
is appended to a log the caller names.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

ARG_LIMIT = 100_000  # bytes: longer prompts go through a file in the empty folder
FILE_NOTE = (
    "Read the file prompt.md in the current directory. It contains your instructions and the "
    "data. Follow its instructions exactly and reply only with what it asks for. Do not modify "
    "any file and do not run commands."
)
_LOCK = threading.Lock()


class AgentError(RuntimeError):
    pass


class QuotaError(AgentError):
    """agy refused at once with no output: the Gemini quota is used up (`agy usage`)."""


class OutputLimitError(AgentError):
    """The reply hit the model's output-token limit (thinking included)."""


OUTPUT_LIMIT = 65536


def quota_left() -> int | None:
    """Percent left of the Gemini five-hour limit, from `agy usage`."""
    try:
        out = subprocess.run(["agy", "usage"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"Gemini Models\s+Five Hour Limit Remaining\s+(\d+)%", out)
    return int(m.group(1)) if m else None


def fill(template: str, **values: str) -> str:
    """Replace `{name}` placeholders (and only those named), leaving other braces alone."""
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", v)
    return out


def call(
    prompt: str,
    model: str,
    *,
    log: Path | None = None,
    role: str = "",
    doc: str = "",
    conversation: str | None = None,
    timeout: int = 2400,
) -> dict:
    """One agy turn. Returns {"text", "conversation_id", "seconds", "usage"}."""
    if not model.startswith("gemini-"):
        raise AgentError(f"only Gemini models are allowed here, not {model}")
    exe = shutil.which("agy")
    if not exe:
        raise AgentError("agy is not installed")
    tmp = Path(tempfile.mkdtemp(prefix="holdout-agent-", dir="/tmp"))
    try:
        arg = prompt
        if len(prompt.encode()) > ARG_LIMIT:
            (tmp / "prompt.md").write_text(prompt, encoding="utf-8")
            arg = FILE_NOTE
        cmd = [exe, "--output-format", "json", "--sandbox", "--mode", "plan", "--model", model,
               "--print-timeout", f"{timeout}s"]  # fmt: skip
        if conversation:
            cmd += ["--conversation", conversation]
        cmd += ["-p", arg]
        env = {k: v for k, v in os.environ.items()
               if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY")}  # fmt: skip
        t0 = time.time()
        p = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True,
                           timeout=timeout + 120, stdin=subprocess.DEVNULL)  # fmt: skip
        secs = time.time() - t0
    except subprocess.TimeoutExpired as e:
        _log(log, role, doc, model, None, "timeout", {})
        raise AgentError(f"agy timed out ({role} {doc})") from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        d = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as e:
        _log(log, role, doc, model, secs, f"exit {p.returncode}", {})
        raise AgentError(f"agy gave no JSON ({role} {doc}): {p.stderr[-300:]}") from e
    status = d.get("status") or "?"
    usage = d.get("usage") or {}
    _log(log, role, doc, model, secs, status, usage)
    if status != "SUCCESS":
        out_tokens = usage.get("output_tokens") or 0
        if out_tokens >= OUTPUT_LIMIT:
            raise OutputLimitError(f"agy hit the output limit ({role} {doc})")
        if not out_tokens and secs < 60:
            raise QuotaError(f"agy refused at once, quota used up? ({role} {doc})")
        raise AgentError(f"agy status {status} ({role} {doc})")
    return {"text": d.get("response") or "", "conversation_id": d.get("conversation_id"),
            "seconds": round(secs, 1), "usage": d.get("usage") or {}}  # fmt: skip


def _log(log, role, doc, model, secs, status, usage) -> None:
    if log is None:
        return
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "role": role, "doc": doc, "model": model,
           "seconds": None if secs is None else round(secs, 1), "status": status,
           "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
           "thinking_tokens": usage.get("thinking_tokens")}  # fmt: skip
    with _LOCK:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")


def parse_json(text: str) -> dict:
    """The JSON object of a reply (code fences and stray text around it are dropped)."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        pass
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object in the reply")
    return json.loads(t[a : b + 1])


_FILE = re.compile(r"^=== FILE: (.+?) ===[ \t]*\n(.*?)\n=== END FILE ===[ \t]*$", re.S | re.M)


def parse_files(text: str) -> dict[str, str]:
    """Files of a writer's reply: `=== FILE: name ===` ... `=== END FILE ===`."""
    out = {}
    for m in _FILE.finditer(text):
        name = Path(m.group(1).strip()).name
        body = m.group(2)
        body = re.sub(r"^```[a-zA-Z]*\n(.*)\n```$", r"\1", body, flags=re.S)
        out[name] = body.rstrip() + "\n"
    return out


def with_retries(fn, tries: int = 3):
    last = None
    for i in range(tries):
        try:
            return fn()
        except (QuotaError, OutputLimitError):
            raise
        except (AgentError, ValueError) as e:
            last = e
            time.sleep(5 * (i + 1))
    raise AgentError(f"failed after {tries} tries: {last}")
