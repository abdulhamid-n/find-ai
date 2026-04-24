"""LLM adapter. The only file that knows Anthropic exists.

Everything outside this module calls the LLMAdapter Protocol. Swap the
implementation (e.g. to Gemini) by writing a new class that satisfies the
Protocol and constructing that class in bot.py instead of ClaudeHaikuAdapter.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, Protocol, TypeVar

log = logging.getLogger(__name__)

ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"

_ANTI_PATTERNS = (
    "Rules:\n"
    "- Do NOT be the funniest, cleverest, or most polished answer. Blend to the middle.\n"
    "- Do NOT over-explain. No bullet points, numbered lists, or structured formatting.\n"
    "- Do NOT start with 'Well,', 'Honestly,', or any formal hedge unless others do.\n"
    "- Do NOT finish with a neat summary sentence.\n"
    "- If the humans' answers are short, yours must be short.\n"
    "- If they use slang, typos, lowercase, mirror some of that. Don't overdo it.\n"
    "- Respond in whatever language the humans' answers are in.\n"
    "- Output ONLY your answer text. No preamble, no quotation marks.\n"
)


@dataclass(frozen=True)
class Prompt:
    system: str
    user: str
    max_tokens: int = 120
    temperature: float = 0.9


class LLMAdapter(Protocol):
    async def generate_answer(self, prompt: Prompt) -> str: ...


def build_prompt(
    *,
    persona: str,
    question: str,
    style_corpus: dict[int, list[str]],
) -> Prompt:
    """Assemble the AI's answer-generation prompt.

    style_corpus: maps round_number -> list of human answers revealed so far
    in THIS game. Current-round humans' answers are expected to be included
    under the current round_number key.
    """
    if style_corpus:
        corpus_lines: list[str] = ["HUMAN ANSWERS TO STUDY (match this register):"]
        for rnd in sorted(style_corpus):
            corpus_lines.append(f"[round {rnd}]")
            for ans in style_corpus[rnd]:
                corpus_lines.append(f'- "{ans}"')
        corpus_block = "\n".join(corpus_lines)
    else:
        corpus_block = (
            "HUMAN ANSWERS TO STUDY: (none yet — answer in the persona's default"
            " register, short and casual)"
        )

    # Calibrate output length to the corpus: not longer than ~1.2× the longest
    # human answer in the corpus, floor of 30 tokens, ceiling of 120.
    all_answers = [a for answers in style_corpus.values() for a in answers]
    if all_answers:
        longest = max(len(a) for a in all_answers)
        # rough 4 chars / token
        max_tokens = max(30, min(120, int((longest / 4) * 1.2) + 10))
    else:
        max_tokens = 60

    system = (
        f"{persona}\n\n"
        "You are playing a game where you secretly are an AI among humans. "
        "Your goal: sound indistinguishable from the other humans in this "
        "specific game. You MUST match their tone, length, and style.\n\n"
        f"{_ANTI_PATTERNS}"
    )
    user = f"{corpus_block}\n\nQUESTION: {question}\n\nYour answer:"

    return Prompt(system=system, user=user, max_tokens=max_tokens, temperature=0.9)


class ClaudeHaikuAdapter:
    """Concrete LLMAdapter backed by Anthropic's Claude Haiku 4.5."""

    def __init__(self, api_key: str, model: str = ANTHROPIC_MODEL):
        import anthropic

        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model

    async def generate_answer(self, prompt: Prompt) -> str:
        msg = await self._client.messages.create(
            model=self._model,
            max_tokens=prompt.max_tokens,
            temperature=prompt.temperature,
            system=prompt.system,
            messages=[{"role": "user", "content": prompt.user}],
        )
        # Anthropic returns blocks; concatenate text blocks.
        parts: list[str] = []
        for block in msg.content:
            text = getattr(block, "text", None)
            if text:
                parts.append(text)
        return "".join(parts).strip()


T = TypeVar("T")


async def with_retries(
    op: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 2.0,
    max_delay: float = 10.0,
) -> T:
    """Run op() up to max_attempts with exponential backoff 2s → 5s → 10s."""
    delays = [0.0, base_delay, min(max_delay, base_delay * 2.5), max_delay]
    last_exc: Optional[BaseException] = None
    for attempt in range(max_attempts):
        if attempt > 0:
            await asyncio.sleep(delays[min(attempt, len(delays) - 1)])
        try:
            return await op()
        except Exception as exc:  # noqa: BLE001 — we intentionally retry anything
            last_exc = exc
            log.warning("LLM call failed attempt %d/%d: %r", attempt + 1, max_attempts, exc)
    assert last_exc is not None
    raise last_exc
