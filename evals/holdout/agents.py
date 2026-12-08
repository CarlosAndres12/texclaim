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
    """agy refused with "Individual quota reached ... Resets in XmYs": not a model failure."""

    def __init__(self, msg: str, wait: float = 600.0):
        super().__init__(msg)
        self.wait = wait


def reset_wait(text: str) -> float | None:
    """Seconds until the quota resets, from "Resets in 1h2m3s" / "6m29s" / "40s"."""
    m = re.search(r"Resets in\s+((?:\d+h)?(?:\d+m)?(?:\d+s)?)", text or "")
    if not m or not m.group(1):
        return None
    secs = 0
    for n, unit in re.findall(r"(\d+)([hms])", m.group(1)):
        secs += int(n) * {"h": 3600, "m": 60, "s": 1}[unit]
    return float(secs)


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
    wait = reset_wait(p.stdout) or reset_wait(p.stderr)
    if wait is not None and "quota" in (p.stdout + p.stderr).lower():
        _log(log, role, doc, model, secs, "QUOTA", {})
        raise QuotaError(f"Gemini quota reached ({role} {doc}); resets in {wait:.0f} s", wait)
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
        if not out_tokens and secs < 60 and "quota" in str(d.get("error", "")).lower():
            raise QuotaError(f"Gemini quota reached ({role} {doc})", 600.0)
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
    """Call fn; model failures are retried up to `tries` times. A quota refusal is not a
    failure: wait until the reset (plus 30 s) and try the same item again, without limit."""
    last = None
    failures = 0
    while failures < tries:
        try:
            return fn()
        except QuotaError as e:
            # "Resets in" can name the end of the whole window while quota frees earlier:
            # wait at most 15 minutes, then try again.
            wait = min(e.wait + 30, 900)
            print(f"{time.strftime('%H:%M:%S')} {e}; waiting {wait:.0f} s", flush=True)
            time.sleep(wait)
        except OutputLimitError:
            raise
        except (AgentError, ValueError) as e:
            last = e
            failures += 1
            time.sleep(5 * failures)
    raise AgentError(f"failed after {tries} tries: {last}")
