"""llama.cpp's ``llama-server`` as the model: ``llamacpp/<name>``, or ``local/<name>`` (the same).

llama-server speaks the OpenAI chat API, so calls go through LiteLLM's OpenAI-compatible route
with an explicit base URL and key. The explicit key matters: without it LiteLLM would send the
user's ``OPENAI_API_KEY`` to the local server.

``LLAMACPP_API_BASE`` (default ``http://127.0.0.1:8080/v1``) and ``LLAMACPP_API_KEY`` (only if the
server was started with ``--api-key``) configure it. Any OpenAI-compatible server works the same way
(oMLX, LM Studio, vLLM); for one without llama.cpp's ``/props``, ``LLAMACPP_CONTEXT`` gives the
context size. ``LLAMACPP_MAX_OUTPUT`` caps the tokens of one answer, thinking included.

llama-server's slots share one KV cache by default, while ``/props`` reports the whole size for
each slot: four concurrent 10k-token prompts overflow a 32k server and every request fails. So
texclaim sends one request at a time (``LLAMACPP_PARALLEL``, default 1) and plans evidence for
``n_ctx / LLAMACPP_PARALLEL`` tokens. The name after the slash is sent as the
model; llama-server serving one model ignores it, and a router/``llama-swap`` setup uses it.
"""

from __future__ import annotations

import os

PREFIX = "llamacpp"
ALIASES = ("llamacpp", "local")  # local/<name>: any OpenAI-compatible server on your machine
DEFAULT_BASE = "http://127.0.0.1:8080/v1"
NO_KEY = "sk-no-key-required"
LOCAL_TIMEOUT = 900  # seconds per request for models on your own hardware
# Tokens per verdict, thinking included: a thinking model may reason for several thousand tokens
# before the JSON, while a runaway generation still ends (as invalid output) instead of filling
# the context. LLAMACPP_MAX_OUTPUT overrides it.
LOCAL_MAX_OUTPUT = 16384


def is_local(model: str | None) -> bool:
    """llama.cpp or Ollama: slow on a CPU, so they get a longer timeout and fewer retries."""
    return is_llamacpp(model) or bool(model) and model.startswith(("ollama/", "ollama_chat/"))


def is_llamacpp(model: str | None) -> bool:
    return bool(model) and any(model == p or model.startswith(p + "/") for p in ALIASES)


def env(name: str) -> str | None:
    """LLAMACPP_<name>, or LOCAL_<name> as an alias (the LLAMACPP_ name wins when both are set)."""
    return os.environ.get(f"LLAMACPP_{name}") or os.environ.get(f"LOCAL_{name}")


def api_base() -> str:
    base = (env("API_BASE") or DEFAULT_BASE).rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"


def litellm_kwargs(model: str) -> dict:
    """LiteLLM arguments for a texclaim model string; unchanged for non-llama.cpp models."""
    if not is_llamacpp(model):
        return {"model": model}
    name = model.partition("/")[2] or "local"
    return {
        "model": f"openai/{name}",
        "api_base": api_base(),
        "api_key": env("API_KEY") or NO_KEY,
    }


def _int_env(name: str) -> int | None:
    try:
        v = int(env(name) or 0)
    except ValueError:
        return None
    return v if v > 0 else None


def max_output() -> int:
    """Output tokens allowed for one local verdict (LLAMACPP_MAX_OUTPUT or LOCAL_MAX_OUTPUT)."""
    return _int_env("MAX_OUTPUT") or LOCAL_MAX_OUTPUT


def parallel() -> int:
    try:
        return max(1, int(env("PARALLEL") or 1))
    except ValueError:
        return 1


def context_window(timeout: float = 5.0) -> int | None:
    """Tokens one request may use: the server's context (``LLAMACPP_CONTEXT``, else ``/props``)
    divided by the requests texclaim keeps in flight (None if unknown)."""
    import httpx

    configured = _int_env("CONTEXT")
    if configured:
        return configured // parallel()

    root = api_base().removesuffix("/v1")
    try:
        r = httpx.get(f"{root}/props", headers=_headers(), timeout=timeout)
        r.raise_for_status()
        d = r.json()
    except Exception:  # noqa: BLE001 - older server or not running: keep defaults
        return None
    n = (d.get("default_generation_settings") or {}).get("n_ctx") or d.get("n_ctx")
    return int(n) // parallel() if n else None


def _headers() -> dict:
    key = env("API_KEY")
    return {"Authorization": f"Bearer {key}"} if key else {}


OLLAMA_DEFAULT_BASE = "http://localhost:11434"


def ollama_base() -> str:
    return (os.environ.get("OLLAMA_API_BASE") or OLLAMA_DEFAULT_BASE).rstrip("/")


async def probe(kind: str, timeout: float = 10.0) -> dict:
    """Ask a local server which models it serves (for the Settings page). Never raises.

    Returns {ok, base, models: [model strings texclaim accepts], context_window?, error?}."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            if kind == "llamacpp":
                base = api_base()
                r = await c.get(f"{base}/models", headers=_headers())
                r.raise_for_status()
                ids = [m.get("id") for m in r.json().get("data") or [] if m.get("id")]
                # A served file path is a valid name but long; the file stem reads better.
                names = [i.rsplit("/", 1)[-1].removesuffix(".gguf") for i in ids]
                return {"ok": True, "base": base, "models": [f"llamacpp/{n}" for n in names],
                        "context_window": context_window(timeout)}  # fmt: skip
            if kind == "ollama":
                base = ollama_base()
                r = await c.get(f"{base}/api/tags")
                r.raise_for_status()
                names = [m.get("name") for m in r.json().get("models") or [] if m.get("name")]
                return {"ok": True, "base": base, "models": [f"ollama/{n}" for n in names]}
    except Exception as e:  # noqa: BLE001 - shown to the user
        msg = f"{type(e).__name__}: {e}"[:300]
        return {"ok": False, "base": api_base() if kind == "llamacpp" else ollama_base(),
                "models": [], "error": msg}  # fmt: skip
    return {"ok": False, "base": "", "models": [], "error": f"unknown server kind: {kind}"}
