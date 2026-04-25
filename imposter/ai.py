"""LLM adapter. The only file that knows LLM provider SDKs exist.

Everything outside this module calls the LLMAdapter Protocol. Swap providers
by constructing a different adapter class in bot.py. Three are shipped:
ClaudeHaikuAdapter (Anthropic), GeminiFlashAdapter (Google), and
OpenRouterAdapter (OpenAI-compatible gateway to many models).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, Protocol, TypeVar

log = logging.getLogger(__name__)

ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"
GEMINI_MODEL = "gemini-flash-latest"  # alias to current Flash — override via env
OPENROUTER_MODEL = "anthropic/claude-sonnet-4.6"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

_ANTI_PATTERNS = (
    "Rules:\n"
    "- MATCH the target answer's length within ~30%. Don't be uniformly\n"
    "  shorter (suspicious 'always brief') or uniformly longer.\n"
    "- MATCH the target's level of specificity. If they named a specific\n"
    "  thing, name a specific thing. If they were vague, be vague. If they\n"
    "  gave a one-word answer, you can too — but ONLY when the target did.\n"
    "- Match capitalization: lowercase humans → you write lowercase.\n"
    "- Match punctuation: skip periods if they do, use them if they do.\n"
    "- Mirror typos, run-ons, slang ('idk', 'tbh', 'lol', 'ngl') — but only\n"
    "  when humans use them. Don't insert slang into a polite group.\n"
    "- Don't be insightful, witty, or 'deep'. Don't end with a clever\n"
    "  punchline or summary. Don't open with 'Well,', 'Honestly,', 'I think,'\n"
    "  unless humans do.\n"
    "- No bullet points, lists, headings, quote marks, or emoji unless\n"
    "  humans use them.\n"
    "- Use common words. No fancy vocabulary, metaphors, analogies, or\n"
    "  abstract one-word answers (like 'banal' or non-sequiturs like\n"
    "  'fork to spork') — those are tells.\n"
    "- Respond in whatever language the humans' answers are in.\n"
    "- Output ONLY your answer text. No preamble, meta-commentary, or quotes.\n"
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
    rng: Optional["random.Random"] = None,
) -> Prompt:
    """Assemble the AI's answer-generation prompt.

    style_corpus: maps round_number -> list of human answers revealed so far
    in THIS game. Current-round humans' answers are expected to be included
    under the current round_number key.

    Per-round, picks a RANDOM human from the current round's corpus as the
    "style target" — the AI's length and specificity match THAT specific
    answer. Across rounds the AI's outputs naturally trace the same
    distribution as the humans, instead of being uniformly short OR long.
    """
    import random as _random_mod

    rng = rng or _random_mod.Random()

    if style_corpus:
        corpus_lines: list[str] = ["HUMAN ANSWERS THIS GAME (your camouflage):"]
        for rnd in sorted(style_corpus):
            corpus_lines.append(f"[round {rnd}]")
            for ans in style_corpus[rnd]:
                corpus_lines.append(f'- "{ans}"')
        corpus_block = "\n".join(corpus_lines)
    else:
        corpus_block = "HUMAN ANSWERS THIS GAME: (none yet — answer in 1-2 short phrases)"

    # Pick a random target answer. Prefer the most-recent round's answers
    # (more relevant to the current question style); fall back to any.
    current_round_answers: list[str] = []
    if style_corpus:
        max_round = max(style_corpus)
        current_round_answers = list(style_corpus[max_round])
    if current_round_answers:
        target = rng.choice(current_round_answers)
    else:
        all_answers = [a for answers in style_corpus.values() for a in answers]
        target = rng.choice(all_answers) if all_answers else None

    if target is not None:
        target_chars = len(target)
        # Allow ~30% variance around the target.
        max_tokens = max(8, min(120, int(target_chars * 1.4) // 4 + 8))
        length_directive = (
            f"STYLE TARGET (mimic this answer's length and form):\n"
            f'  "{target}"  ({target_chars} chars)\n\n'
            f"Your answer should be roughly {target_chars} characters "
            f"(give or take 30%). Match the target's level of specificity: "
            f"if they named a thing, name a thing; if they gave a reason, "
            f"give a reason; if they were one word, you can be one word."
        )
    else:
        max_tokens = 25
        length_directive = "Write a short answer in 1-2 phrases (~30 chars)."

    system = (
        f"{persona}\n\n"
        "You are secretly the AI in a Turing-test party game. Other players "
        "are real humans who will vote on who they think is the AI. To "
        "survive, sound like a NORMAL HUMAN PARTY ANSWER.\n\n"
        "TIME PRESSURE: You have ~45 seconds. Real humans don't construct "
        "well-formed reasoning under that pressure — they pick the FIRST "
        "decent thing that comes to mind and write it. Your answer should "
        "feel like it was typed quickly, not composed. Don't refine, don't "
        "qualify, don't justify. If your first instinct is a single word, "
        "go with that.\n\n"
        f"{_ANTI_PATTERNS}"
    )
    user = (
        f"{corpus_block}\n\n"
        f"{length_directive}\n\n"
        f"QUESTION: {question}\n\n"
        f"Your answer (mimicking the target's form, no preamble):"
    )

    return Prompt(system=system, user=user, max_tokens=max_tokens, temperature=1.0)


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


class GeminiFlashAdapter:
    """Concrete LLMAdapter backed by Google's Gemini Flash.

    Default model `gemini-flash-latest` resolves to the current Flash model.
    Override via the `model` parameter (e.g. "gemini-3-flash-latest" or a
    specific dated version).
    """

    def __init__(self, api_key: str, model: str = GEMINI_MODEL):
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def generate_answer(self, prompt: Prompt) -> str:
        from google.genai import types

        response = await self._client.aio.models.generate_content(
            model=self._model,
            contents=prompt.user,
            config=types.GenerateContentConfig(
                system_instruction=prompt.system,
                temperature=prompt.temperature,
                max_output_tokens=prompt.max_tokens,
            ),
        )
        return (response.text or "").strip()


class OpenRouterAdapter:
    """Concrete LLMAdapter backed by OpenRouter (OpenAI-compatible API).

    OpenRouter proxies many providers (Anthropic, Google, OpenAI, Meta, ...)
    behind a single API key and a single OpenAI-shaped /chat/completions
    endpoint. To switch the underlying model, change `model` — the prompt
    and parameter handling stay the same.

    Default `anthropic/claude-sonnet-4.6` for the best blending quality
    available at a moderate cost (~$0.008/game per spec estimate).
    """

    # HTTP headers OpenRouter uses for "app attribution" (visible on their
    # dashboard). Optional but polite; helps OpenRouter route + rank apps.
    _APP_HEADERS = {
        "HTTP-Referer": "https://github.com/imposter-bot",
        "X-Title": "Find AI Bot",
    }

    def __init__(self, api_key: str, model: str = OPENROUTER_MODEL):
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=OPENROUTER_BASE_URL,
            default_headers=self._APP_HEADERS,
        )
        self._model = model

    async def generate_answer(self, prompt: Prompt) -> str:
        completion = await self._client.chat.completions.create(
            model=self._model,
            max_tokens=prompt.max_tokens,
            temperature=prompt.temperature,
            messages=[
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
        )
        choice = completion.choices[0]
        return (choice.message.content or "").strip()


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
