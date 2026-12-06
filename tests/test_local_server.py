from types import SimpleNamespace

import pytest

from texclaim.verifier import local_server
from texclaim.verifier.llm_client import LiteLLMVerifier
from texclaim.verifier.local_server import is_llamacpp, litellm_kwargs


def test_is_llamacpp():
    assert is_llamacpp("llamacpp") and is_llamacpp("llamacpp/qwen3")
    assert not is_llamacpp("openai/gpt-5") and not is_llamacpp("llamacppx/a")
    assert not is_llamacpp(None)


def test_kwargs_default_and_env(monkeypatch):
    monkeypatch.delenv("LLAMACPP_API_BASE", raising=False)
    monkeypatch.delenv("LLAMACPP_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-openai")
    kw = litellm_kwargs("llamacpp/qwen3")
    assert kw == {"model": "openai/qwen3", "api_base": "http://127.0.0.1:8080/v1",
                  "api_key": local_server.NO_KEY}  # fmt: skip
    assert litellm_kwargs("llamacpp")["model"] == "openai/local"

    monkeypatch.setenv("LLAMACPP_API_BASE", "http://gpu-box:9000/")
    monkeypatch.setenv("LLAMACPP_API_KEY", "local-secret")
    kw = litellm_kwargs("llamacpp/x")
    assert kw["api_base"] == "http://gpu-box:9000/v1" and kw["api_key"] == "local-secret"
    assert litellm_kwargs("openai/gpt-5") == {"model": "openai/gpt-5"}


def test_verifier_never_sends_other_keys(monkeypatch):
    monkeypatch.delenv("LLAMACPP_API_KEY", raising=False)
    v = LiteLLMVerifier("llamacpp/qwen3", api_key="sk-passed-in")
    kw = v._kwargs()
    assert kw["api_key"] == local_server.NO_KEY and kw["model"] == "openai/qwen3"
    assert v.supports_schema


def test_context_window_from_props(monkeypatch):
    import httpx

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"default_generation_settings": {"n_ctx": 8192}}

    seen = {}

    def fake_get(url, headers, timeout):
        seen["url"] = url
        return R()

    monkeypatch.delenv("LLAMACPP_API_BASE", raising=False)
    monkeypatch.delenv("LLAMACPP_PARALLEL", raising=False)
    monkeypatch.setattr(httpx, "get", fake_get)
    assert local_server.context_window() == 8192
    monkeypatch.setenv("LLAMACPP_PARALLEL", "4")  # shared KV cache: each request gets a quarter
    assert local_server.context_window() == 2048
    assert seen["url"] == "http://127.0.0.1:8080/props"

    def boom(*a, **k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(httpx, "get", boom)
    assert local_server.context_window() is None


async def test_verify_through_litellm_mock(monkeypatch):
    """The OpenAI-compatible route is what LiteLLM receives (no network: mock_response)."""
    import litellm

    captured = {}
    real = litellm.acompletion

    async def spy(**kw):
        captured.update(kw)
        return await real(**{**kw, "mock_response": '{"ok": true}'})

    monkeypatch.setattr(litellm, "acompletion", spy)
    v = LiteLLMVerifier("llamacpp/qwen3")
    out = await v.translate("hola", "en")
    assert out == '{"ok": true}'
    assert captured["model"] == "openai/qwen3" and captured["api_base"].endswith("/v1")


async def test_requests_are_serialized(monkeypatch):
    """Only LLAMACPP_PARALLEL requests reach llama-server at once (default 1)."""
    import asyncio

    import litellm

    monkeypatch.delenv("LLAMACPP_PARALLEL", raising=False)
    real = litellm.acompletion
    active = peak = 0

    async def slow(**kw):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return await real(**{**kw, "mock_response": "x"})

    monkeypatch.setattr(litellm, "acompletion", slow)
    v = LiteLLMVerifier("llamacpp/q")
    await asyncio.gather(*(v.translate("a", "en") for _ in range(4)))
    assert peak == 1


async def test_probe_lists_models(monkeypatch):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            assert request.headers.get("authorization") == "Bearer k"
            return httpx.Response(200, json={"data": [{"id": "/models/Qwen3.5-2B-Q4_K_M.gguf"}]})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
        return httpx.Response(404)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    monkeypatch.setattr(local_server, "context_window", lambda timeout=5.0: 4096)
    monkeypatch.setenv("LLAMACPP_API_KEY", "k")
    monkeypatch.delenv("LLAMACPP_API_BASE", raising=False)
    monkeypatch.delenv("OLLAMA_API_BASE", raising=False)
    r = await local_server.probe("llamacpp")
    assert r["ok"] and r["models"] == ["llamacpp/Qwen3.5-2B-Q4_K_M"] and r["context_window"] == 4096
    r = await local_server.probe("ollama")
    assert r["ok"] and r["models"] == ["ollama/qwen3:8b"] and r["base"] == "http://localhost:11434"


async def test_probe_unreachable_never_raises(monkeypatch):
    monkeypatch.setenv("LLAMACPP_API_BASE", "http://127.0.0.1:9")
    r = await local_server.probe("llamacpp", timeout=2)
    assert not r["ok"] and r["models"] == [] and r["error"]


def test_local_models_get_a_long_timeout():
    for m in ("llamacpp/q", "ollama/qwen3", "ollama_chat/qwen3"):
        v = LiteLLMVerifier(m)
        assert v._kwargs()["timeout"] == local_server.LOCAL_TIMEOUT and v.num_retries == 1
    assert LiteLLMVerifier("openai/gpt-5")._kwargs()["timeout"] == 120


async def test_local_verdicts_have_an_output_cap(monkeypatch):
    from types import SimpleNamespace

    from texclaim.verifier.llm_client import VerifyRequest

    sent = []

    async def fake(**kw):
        sent.append(kw)
        msg = SimpleNamespace(content="{}")
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

    for model, capped in (("llamacpp/qwen3", True), ("ollama/qwen3", True),
                          ("anthropic/claude-haiku-5-5", False)):  # fmt: skip
        v = LiteLLMVerifier(model)
        monkeypatch.setattr(v, "_complete", fake)
        try:
            await v.verify(VerifyRequest(unit=None, evidence=None, messages=[]))
        except Exception:  # noqa: BLE001 - "{}" is not a valid verdict; only the request matters
            pass
        assert ("max_tokens" in sent[-1]) is capped
        if capped:
            assert sent[-1]["max_tokens"] == local_server.LOCAL_MAX_OUTPUT


def test_context_and_output_settings(monkeypatch):
    """A server without /props (oMLX, LM Studio) gets its context from LLAMACPP_CONTEXT."""
    import httpx

    def boom(*a, **k):
        raise AssertionError("LLAMACPP_CONTEXT must not ask the server")

    monkeypatch.setattr(httpx, "get", boom)
    monkeypatch.setenv("LLAMACPP_CONTEXT", "262144")
    monkeypatch.setenv("LLAMACPP_PARALLEL", "2")
    assert local_server.context_window() == 131072
    monkeypatch.delenv("LLAMACPP_MAX_OUTPUT", raising=False)
    assert local_server.max_output() == local_server.LOCAL_MAX_OUTPUT >= 16384
    monkeypatch.setenv("LLAMACPP_MAX_OUTPUT", "32768")
    assert local_server.max_output() == 32768
    monkeypatch.setenv("LLAMACPP_MAX_OUTPUT", "lots")
    assert local_server.max_output() == local_server.LOCAL_MAX_OUTPUT


def test_context_and_output_validation():
    from texclaim.envconfig import ConfigValueError, validate

    assert validate("LLAMACPP_CONTEXT", "262144") == "262144"
    assert validate("LLAMACPP_MAX_OUTPUT", "32768") == "32768"
    for bad in ("0", "12", "big", "-5"):
        with pytest.raises(ConfigValueError):
            validate("LLAMACPP_MAX_OUTPUT", bad)


async def test_ping_reports_a_reply_spent_on_thinking(monkeypatch):
    import litellm

    from texclaim import model_test

    sent = {}

    async def fake(**kw):
        sent.update(kw)
        msg = SimpleNamespace(content="", reasoning_content="The user wants OK...")
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(litellm, "acompletion", fake)
    r = await model_test.test_model("llamacpp/thinker")
    assert r["ok"] and "thinking" in r["reply"], r
    assert sent["max_tokens"] >= 1024  # room to think before "OK"


def test_local_is_an_alias_of_llamacpp(monkeypatch):
    from texclaim.verifier import local_server as ls

    assert ls.is_llamacpp("local/Inkling-2-Mini") and ls.is_local("local/Inkling-2-Mini")
    assert not ls.is_llamacpp("localai/x")
    for name in ("API_BASE", "API_KEY", "PARALLEL", "CONTEXT", "MAX_OUTPUT"):
        monkeypatch.delenv(f"LLAMACPP_{name}", raising=False)
    monkeypatch.setenv("LOCAL_API_BASE", "http://mac.lan:8000")
    monkeypatch.setenv("LOCAL_PARALLEL", "4")
    kw = ls.litellm_kwargs("local/Inkling-2-Mini")
    assert kw["model"] == "openai/Inkling-2-Mini" and kw["api_base"] == "http://mac.lan:8000/v1"
    assert ls.parallel() == 4
    monkeypatch.setenv("LLAMACPP_PARALLEL", "2")  # the LLAMACPP_ name wins
    assert ls.parallel() == 2
