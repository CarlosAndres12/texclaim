"""LiteLLM-backed verifier (PLAN §11.6)."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Protocol

from texclaim.models import Unit, VerifierOutput
from texclaim.verifier import local_server
from texclaim.verifier.evidence import Evidence
from texclaim.verifier.local_server import is_llamacpp


class ProviderError(RuntimeError):
    """The provider failed after retries; the unit is retried on the next run."""


@dataclass
class VerifyRequest:
    unit: Unit
    evidence: Evidence
    messages: list[dict]
    report_language: str = "en"
    attempt: int = 1
    images: list[bytes] = field(default_factory=list)  # PNGs (figure checks)


@dataclass
class VerifierCall:
    output: VerifierOutput | None
    raw: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    error: str | None = None  # unparsable output; the engine may retry once


class Verifier(Protocol):
    model: str | None

    async def verify(self, request: VerifyRequest) -> VerifierCall: ...

    async def translate(self, text: str, language: str) -> str: ...


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


def parse_output(raw: str, model: type[VerifierOutput] = VerifierOutput) -> VerifierOutput:
    text = _FENCE.sub("", raw.strip()).strip()
    try:
        return model.model_validate_json(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise
        return model.model_validate(json.loads(m.group(0)))


def output_model_for(request: VerifyRequest) -> type[VerifierOutput]:
    from texclaim.verifier.prompts import output_model

    return output_model(request.unit)


class _BankedResponse:
    """A completion read back from an evaluation's answer bank: the text and token counts (its
    cost is not known, so `completion_cost` fails and the caller records none)."""

    def __init__(self, d: dict) -> None:
        from types import SimpleNamespace

        msg = SimpleNamespace(content=d.get("content") or "")
        self.choices = [SimpleNamespace(message=msg)]
        self.usage = SimpleNamespace(prompt_tokens=d.get("prompt_tokens"),
                                     completion_tokens=d.get("completion_tokens"))  # fmt: skip


@dataclass
class LiteLLMVerifier:
    model: str
    api_key: str | None = None
    timeout: int = 120
    num_retries: int = 3
    extra: dict = field(default_factory=dict)  # e.g. mock_response for tests

    def __post_init__(self) -> None:
        import litellm

        litellm.drop_params = True
        litellm.suppress_debug_info = True  # verbose logging could echo request headers
        self._litellm = litellm
        # llama-server: bound requests in flight (its slots share one context, see local_server)
        self._gate = asyncio.Semaphore(local_server.parallel()) if is_llamacpp(self.model) else None
        if local_server.is_local(self.model) and self.timeout == 120:
            # a CPU reads ~300 tokens/s: a 30k-token prompt outlasts 120 s, and a retry restarts it
            self.timeout, self.num_retries = local_server.LOCAL_TIMEOUT, 1

    async def _complete(self, **kw):
        """One completion. Evaluations may answer it from their answer bank
        (`texclaim.verifier.bank`: only when `TEXCLAIM_ANSWER_BANK` is set)."""
        import os

        from texclaim.verifier import bank

        if not os.environ.get(bank.ENV_PATH) and not os.environ.get(bank.ENV_STOP):
            return await self._complete_now(**kw)
        fmt = kw.get("response_format")
        if isinstance(fmt, type) and hasattr(fmt, "model_json_schema"):
            fmt = fmt.model_json_schema()
        payload = {"messages": kw.get("messages"), "response_format": fmt,
                   "max_tokens": kw.get("max_tokens"), "temperature": kw.get("temperature"),
                   "seed": kw.get("seed")}  # fmt: skip

        async def call() -> dict:
            resp = await self._complete_now(**kw)
            usage = getattr(resp, "usage", None)
            return {"content": resp.choices[0].message.content or "",
                    "prompt_tokens": getattr(usage, "prompt_tokens", None),
                    "completion_tokens": getattr(usage, "completion_tokens", None)}  # fmt: skip

        got = await bank.banked("litellm", self.model, payload, call)
        return _BankedResponse(got)

    async def _complete_now(self, **kw):
        if self._gate is None:
            return await self._litellm.acompletion(**kw)
        async with self._gate:
            return await self._litellm.acompletion(**kw)

    @property
    def supports_schema(self) -> bool:
        if is_llamacpp(self.model):
            return True  # llama-server turns the JSON schema into a grammar
        try:
            return bool(self._litellm.supports_response_schema(model=self.model))
        except Exception:  # noqa: BLE001 - unknown model
            return False

    @property
    def is_anthropic(self) -> bool:
        return self.model.startswith("anthropic/") or "claude" in self.model

    def context_window(self) -> int | None:
        if is_llamacpp(self.model):
            return local_server.context_window()
        try:
            info = self._litellm.get_model_info(self.model)
            return info.get("max_input_tokens") or None
        except Exception:  # noqa: BLE001
            return None

    def _kwargs(self) -> dict:
        kw = {
            **local_server.litellm_kwargs(self.model),
            "temperature": 0,
            "seed": 0,
            "num_retries": self.num_retries,
            "timeout": self.timeout,
            **self.extra,
        }
        if self.api_key and not is_llamacpp(self.model):
            kw["api_key"] = self.api_key
        return kw

    async def verify(self, request: VerifyRequest) -> VerifierCall:
        from texclaim.verifier.vision import with_images

        kw = self._kwargs()
        schema = output_model_for(request)
        kw["messages"] = with_images(request.messages, request.images)
        kw["response_format"] = schema if self.supports_schema else {"type": "json_object"}
        if local_server.is_local(self.model):
            # small local models can loop until the context is full; thinking models need room
            kw.setdefault("max_tokens", local_server.max_output())
        try:
            resp = await self._complete(**kw)
        except Exception as e:  # noqa: BLE001 - provider errors are many; never log the key
            raise ProviderError(f"{type(e).__name__}: {str(e)[:200]}") from e
        raw = resp.choices[0].message.content or ""
        usage = getattr(resp, "usage", None)
        try:
            cost = self._litellm.completion_cost(completion_response=resp)
        except Exception:  # noqa: BLE001 - local or unknown models have no price
            cost = None
        call = VerifierCall(
            None, raw,
            getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None), cost,
        )  # fmt: skip
        try:
            call.output = parse_output(raw, schema)
        except ValueError as e:
            call.error = f"invalid JSON for the schema: {str(e)[:200]}"
        return call

    async def ask(self, messages: list[dict], max_tokens: int = 2000) -> tuple[str | None, float]:
        """One plain request (dependency links); (text or None on a provider error, cost)."""
        try:
            kw = self._kwargs()
            kw.update(messages=messages, max_tokens=max_tokens)
            resp = await self._complete(**kw)
        except Exception:  # noqa: BLE001 - callers fall back to no answer
            return None, 0.0
        try:
            cost = float(self._litellm.completion_cost(completion_response=resp))
        except Exception:  # noqa: BLE001
            cost = 0.0
        return resp.choices[0].message.content or "", cost

    async def screen(
        self, texts: list[str], profile: str = "academic"
    ) -> tuple[set[int] | None, float | None]:
        """Check-worthiness screening for internal claims (one batch)."""
        from texclaim.internal import parse_screen, screen_messages

        try:
            kw = self._kwargs()
            kw.update(messages=screen_messages(texts, profile), max_tokens=400)
            resp = await self._complete(**kw)
        except Exception:  # noqa: BLE001 - screening falls back to heuristics
            return None, None
        raw = resp.choices[0].message.content or ""
        try:
            cost = float(self._litellm.completion_cost(completion_response=resp))
        except Exception:  # noqa: BLE001
            cost = None
        return parse_screen(raw, len(texts)), cost

    async def extract_entities(self, items: list[tuple[str, str]]):
        """Knowledge-graph entities for a batch of (key, statement); (dict | None, cost)."""
        from texclaim.graph.entities import entity_messages, parse_entities

        try:
            kw = self._kwargs()
            kw.update(messages=entity_messages(items), max_tokens=2000)
            resp = await self._complete(**kw)
        except Exception:  # noqa: BLE001 - the graph falls back to heuristics
            return None, None
        try:
            cost = float(self._litellm.completion_cost(completion_response=resp))
        except Exception:  # noqa: BLE001
            cost = None
        return parse_entities(resp.choices[0].message.content or "", items), cost

    async def translate(self, text: str, language: str) -> str:
        from texclaim.verifier.prompts import TRANSLATE_SYSTEM

        kw = self._kwargs()
        kw["messages"] = [
            {"role": "system", "content": TRANSLATE_SYSTEM.format(language=language)},
            {"role": "user", "content": text},
        ]
        try:
            resp = await self._complete(**kw)
        except Exception as e:  # noqa: BLE001
            raise ProviderError(f"{type(e).__name__}: {str(e)[:200]}") from e
        return resp.choices[0].message.content or ""
