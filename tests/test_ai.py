import asyncio
from unittest.mock import AsyncMock

import pytest

from imposter import ai


class _StubAdapter:
    """Minimal stub to test prompt-shape + corpus-handling helpers."""

    def __init__(self, reply: str = "idk, pineapple probably"):
        self.reply = reply
        self.calls: list[ai.Prompt] = []

    async def generate_answer(self, prompt: ai.Prompt) -> str:
        self.calls.append(prompt)
        return self.reply


async def test_build_prompt_includes_persona_and_question():
    prompt = ai.build_prompt(
        persona="You are a terse person.",
        question="What is the worst food?",
        style_corpus={1: ["ew celery", "lima beans obviously"]},
    )
    assert "terse person" in prompt.system
    assert "worst food" in prompt.user
    assert "ew celery" in prompt.user


async def test_stub_adapter_captures_prompt_and_returns_reply():
    stub = _StubAdapter(reply="celery ew")
    result = await stub.generate_answer(
        ai.build_prompt(persona="x", question="q", style_corpus={})
    )
    assert result == "celery ew"
    assert len(stub.calls) == 1


async def test_with_retries_retries_on_failure_then_succeeds():
    attempts = {"n": 0}

    async def flaky():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    result = await ai.with_retries(flaky, max_attempts=3, base_delay=0.0)
    assert result == "ok"
    assert attempts["n"] == 3


async def test_with_retries_gives_up_after_max_attempts():
    async def always_fails():
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError):
        await ai.with_retries(always_fails, max_attempts=2, base_delay=0.0)
