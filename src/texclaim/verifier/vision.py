"""Which model reads figures (PLAN_V4 §15.2).

`TEXCLAIM_VISION_MODEL` (or `vision_model` in a config) names it; `none` turns figure checks off.
Without it, the main model is used when it can read images: LiteLLM models that
`litellm.supports_vision` knows, `cli:claude`, `cli:codex` and `cli:pi`; `cli:agy` cannot (its
image input is not verified). A llama.cpp server is asked with `LLAMACPP_VISION=yes|no|auto`;
`auto` uses the answer of a one-time probe (`texclaim config test --vision`, or the first check
with figures), stored in the global cache.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from texclaim import paths

OFF = {"none", "off", "no", "false", "0"}
CLI_VISION = {"claude": True, "codex": True, "pi": True, "agy": False}
# 16x16 red PNG: the probe asks for its colour
PROBE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR42mO8w0AaYGIY1TCqYdhqAADVEgD8wugkwQ"
    "AAAABJRU5ErkJggg=="
)
PROBE_PROMPT = "What is the main colour of this image? Answer with one English word."


def _probe_file(cache_dir: Path | None = None) -> Path:
    return paths.global_cache_dir(cache_dir) / "vision_probe.json"


def _probe_id(model: str) -> str:
    from texclaim.verifier.local_server import api_base

    return f"{api_base()}|{model}"


def probed(model: str, cache_dir: Path | None = None) -> bool | None:
    try:
        data = json.loads(_probe_file(cache_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    v = data.get(_probe_id(model))
    return v if isinstance(v, bool) else None


def remember_probe(model: str, ok: bool, cache_dir: Path | None = None) -> None:
    f = _probe_file(cache_dir)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[_probe_id(model)] = ok
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=1), encoding="utf-8")


def supports_vision(model: str | None, cache_dir: Path | None = None) -> bool | None:
    """True / False, or None when only a probe can tell (llama.cpp with LLAMACPP_VISION=auto)."""
    if not model:
        return False
    if model == "demo":
        return True
    if model.startswith("cli:"):
        from texclaim.verifier.cli_agent import parse_model

        try:
            agent, _ = parse_model(model)
        except ValueError:
            return False
        return CLI_VISION.get(agent, False)
    from texclaim.verifier.local_server import is_llamacpp

    if is_llamacpp(model):
        mode = (os.environ.get("LLAMACPP_VISION") or "auto").strip().lower()
        if mode in ("yes", "true", "1", "on"):
            return True
        if mode in ("no", "false", "0", "off"):
            return False
        return probed(model, cache_dir)
    try:
        import litellm

        return bool(litellm.supports_vision(model=model))
    except Exception:  # noqa: BLE001 - unknown model
        return False


def resolve(settings, cache_dir: Path | None = None) -> tuple[str | None, str]:
    """(the model that reads figures, or None; why there is none)."""
    explicit = (getattr(settings, "vision_model", None) or "").strip()
    if explicit.lower() in OFF:
        return None, "figure checks are turned off (vision model: none)"
    if explicit:
        if supports_vision(explicit, cache_dir) is False and explicit.startswith("cli:"):
            return None, f"{explicit} cannot read images"
        return explicit, ""
    main = settings.model
    if not main:
        return None, "no model is configured"
    ok = supports_vision(main, cache_dir)
    if ok:
        return main, ""
    if ok is None:
        return None, (f"{main}: LLAMACPP_VISION=auto and the server has not been probed yet; "
                      "run `texclaim config test --vision` or set LLAMACPP_VISION=yes")  # fmt: skip
    return None, (f"{main} cannot read images; set TEXCLAIM_VISION_MODEL to a model that can "
                  "(e.g. cli:claude, cli:codex, openai/gpt-5-mini)")  # fmt: skip


def data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def with_images(messages: list[dict], images: list[bytes]) -> list[dict]:
    """OpenAI-style messages with the images appended to the last user message (LiteLLM turns
    them into each provider's image blocks)."""
    if not images:
        return messages
    out = [dict(m) for m in messages]
    for m in reversed(out):
        if m["role"] == "user":
            c = m["content"]
            parts = [{"type": "text", "text": c}] if isinstance(c, str) else list(c)
            parts += [{"type": "image_url", "image_url": {"url": data_url(p)}} for p in images]
            m["content"] = parts
            break
    return out


async def probe(model: str, cache_dir: Path | None = None) -> dict:
    """Send the probe image; remember the answer for llama.cpp servers. Never raises."""
    import time

    t0 = time.monotonic()
    try:
        if model.startswith("cli:"):
            from texclaim.verifier.cli_agent import CliAgentVerifier

            v = CliAgentVerifier(model, timeout=120)
            res = await v.run("You describe images.", PROBE_PROMPT, images=[PROBE_PNG])
            reply = res.text
        else:
            import litellm

            from texclaim.verifier.local_server import litellm_kwargs

            litellm.suppress_debug_info = True
            r = await litellm.acompletion(
                **litellm_kwargs(model),
                messages=with_images([{"role": "user", "content": PROBE_PROMPT}], [PROBE_PNG]),
                max_tokens=2048, timeout=120, num_retries=0,
            )  # fmt: skip
            reply = r.choices[0].message.content or ""
        ok = "red" in reply.lower() or "rojo" in reply.lower()
        secs = round(time.monotonic() - t0, 1)
        if ok:
            out = {"ok": True, "seconds": secs, "reply": f"reads images ({reply.strip()[:40]})"}
        else:
            out = {"ok": False, "seconds": secs,
                   "error": f"did not read the test image: {reply.strip()[:80]!r}"}  # fmt: skip
    except Exception as e:  # noqa: BLE001 - shown to the user
        msg = f"{type(e).__name__}: {e}"
        for hint in ("sk-", "key="):
            if hint in msg:
                msg = msg.split(hint)[0] + "[redacted]"
        out = {"ok": False, "seconds": round(time.monotonic() - t0, 1), "error": msg[:300]}
    from texclaim.verifier.local_server import is_llamacpp

    if is_llamacpp(model):
        remember_probe(model, bool(out["ok"]), cache_dir)
    return out
