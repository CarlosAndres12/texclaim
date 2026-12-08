"""The evaluations' answer bank (texclaim.verifier.bank): requests answered from the bank make no
call, repeat indices are filled once, the deadline refuses new calls, and nothing changes when
no bank is set."""

import asyncio
import json
import os
import stat
import time

import pytest

from texclaim.verifier import bank as B
from texclaim.verifier.cli_agent import CliAgentVerifier

FAKE_CODEX = """#!/bin/sh
cat > /dev/null
echo x >> "$COUNT_FILE"
echo '{"type":"item.completed","item":{"type":"agent_message","text":"{\\"ok\\": 1}"}}'
echo '{"type":"turn.completed","usage":{"input_tokens":5,"output_tokens":2}}'
"""


@pytest.fixture
def codex(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "codex"
    exe.write_text(FAKE_CODEX)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    count = tmp_path / "count"
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("COUNT_FILE", str(count))
    for k in (B.ENV_PATH, B.ENV_REPEAT, B.ENV_SESSION, B.ENV_STOP, B.ENV_DEADLINE):
        monkeypatch.delenv(k, raising=False)

    def calls() -> int:
        return len(count.read_text().splitlines()) if count.exists() else 0

    return calls


def _ask(v, text="hello"):
    return asyncio.run(v.ask([{"role": "system", "content": "S"},
                              {"role": "user", "content": text}]))  # fmt: skip


def test_without_a_bank_every_request_calls(codex):
    v = CliAgentVerifier("cli:codex/fake")
    assert _ask(v)[0] == '{"ok": 1}' and _ask(v)[0] == '{"ok": 1}'
    assert codex() == 2


def test_a_warm_request_makes_no_call_and_repeats_are_filled_once(codex, tmp_path, monkeypatch):
    db = tmp_path / "bank.db"
    monkeypatch.setenv(B.ENV_PATH, str(db))
    monkeypatch.setenv(B.ENV_SESSION, "s1")
    v = CliAgentVerifier("cli:codex/fake")
    assert _ask(v)[0] == '{"ok": 1}'
    assert _ask(v)[0] == '{"ok": 1}'
    assert codex() == 1
    assert _ask(v, "other text")[0] and codex() == 2  # another prompt: asked
    monkeypatch.setenv(B.ENV_REPEAT, "1")
    _ask(v)
    _ask(v)
    assert codex() == 3  # repeat r1 asked once
    use = B.AnswerBank(db).usage("s1")
    assert use["hits"] == 2 and use["misses"] == 3 and use["calls"] == 3
    assert use["call_seconds_p50"] is not None


def test_the_stop_time_refuses_new_calls_but_not_bank_answers(codex, tmp_path, monkeypatch):
    monkeypatch.setenv(B.ENV_PATH, str(tmp_path / "bank.db"))
    v = CliAgentVerifier("cli:codex/fake")
    _ask(v)
    monkeypatch.setenv(B.ENV_STOP, f"{time.time() - 1:.3f}")
    assert _ask(v)[0] == '{"ok": 1}'  # in the bank
    assert _ask(v, "new")[0] is None  # ask() turns the refusal into no answer
    with pytest.raises(B.DeadlineReached):
        asyncio.run(v.run("S", "new"))
    assert codex() == 1


def test_bank_links_and_deadline_objects(tmp_path):
    bank = B.AnswerBank(tmp_path / "b.db")
    lc = B.BankLinks(bank, 0, None, "s")
    assert lc.get_links("verify:x") is None
    lc.put_links("verify:x", [{"relation": "none"}])
    assert lc.get_links("verify:x") == [{"relation": "none"}] and (lc.hits, lc.misses) == (1, 1)
    assert B.BankLinks(bank, 1).get_links("verify:x") is None  # another repeat index
    d = B.Deadline(10, margin=4)
    assert not d.is_set() and 5 < d.remaining() <= 10
    assert float(d.env()[B.ENV_STOP]) == pytest.approx(d.end - 4)
    assert B.Deadline(None).env() == {} and not B.Deadline(0).is_set()
    assert B.default_concurrency("cli:codex/x") == 12 and B.default_concurrency("openai/x") == 4


def test_litellm_requests_are_banked(tmp_path, monkeypatch):
    from texclaim.verifier.llm_client import LiteLLMVerifier

    v = LiteLLMVerifier("openai/fake-model")
    n = {"calls": 0}

    class Resp:
        def __init__(self):
            from types import SimpleNamespace

            self.choices = [SimpleNamespace(message=SimpleNamespace(content="answer"))]
            self.usage = SimpleNamespace(prompt_tokens=3, completion_tokens=1)

    async def fake(**kw):
        n["calls"] += 1
        return Resp()

    monkeypatch.setattr(v, "_complete_now", fake)
    monkeypatch.delenv(B.ENV_STOP, raising=False)
    monkeypatch.setenv(B.ENV_PATH, str(tmp_path / "bank.db"))
    msgs = [{"role": "user", "content": "q"}]
    assert _run(v.ask(msgs)) == ("answer", 0.0) or n["calls"] == 1
    raw, _cost = _run(v.ask(msgs))
    assert raw == "answer" and n["calls"] == 1
    monkeypatch.delenv(B.ENV_PATH)
    _run(v.ask(msgs))
    assert n["calls"] == 2  # no bank: asked


def _run(c):
    return asyncio.run(c)


def test_model_links_run_requests_in_parallel_within_the_budget():
    from texclaim.deps import llm as dl

    class Slow:
        model = "fake/model"

        def __init__(self):
            self.live = 0
            self.peak = 0

        async def ask(self, messages, max_tokens=2000):
            self.live += 1
            self.peak = max(self.peak, self.live)
            await asyncio.sleep(0.05)
            self.live -= 1
            return json.dumps({"links": []}), 0.01

    work = [(f"d{i}", [f"c{i}"]) for i in range(40)]

    class S:
        def __init__(self, t):
            self.text = t

    work = [(S(d), [S(c) for c in cs]) for d, cs in work]
    v = Slow()
    _links, calls, cost, exhausted = asyncio.run(dl._run(work, v, None, "fake/model",
                                                         concurrency=4))  # fmt: skip
    assert calls == 5 and v.peak > 1 and not exhausted
    v2 = Slow()
    _l, calls, cost, exhausted = asyncio.run(dl._run(work, v2, None, "fake/model", max_usd=0.025,
                                                     estimate=0.01, concurrency=4))  # fmt: skip
    assert calls == 2 and exhausted and cost <= 0.025 + 1e-9


def test_fast_samples_are_fixed_by_rule_not_by_answers():
    import sys
    from pathlib import Path

    evals = Path(__file__).resolve().parents[1] / "evals"
    sys.path.insert(0, str(evals))
    import fasttier
    import papers

    items = [{"id": i, "s": "ab"[i % 2]} for i in range(20)]
    a = fasttier.stratified(items, 3, lambda x: x["id"], lambda x: x["s"], "salt")
    b = fasttier.stratified(list(reversed(items)), 3, lambda x: x["id"], lambda x: x["s"], "salt")
    assert sorted(x["id"] for x in a) == sorted(x["id"] for x in b) and len(a) == 6
    assert fasttier.pick(items, 4, lambda x: x["id"], "s1") == fasttier.pick(
        items[::-1], 4, lambda x: x["id"], "s1"
    )
    gold = [g for g in papers.load_gold("synthetic") if g["paper"] == "gnn_en"]
    keys, scored = papers.fast_sample(gold, "gnn_en", "synthetic")
    keys2, _ = papers.fast_sample(list(reversed(gold)), "gnn_en", "synthetic")
    assert keys == keys2 and keys and all(g["key"] in keys for g in scored)
    verdicts = {g["expect"][0] for g in gold}
    assert {g["expect"][0] for g in scored} == verdicts  # every intended verdict is sampled
