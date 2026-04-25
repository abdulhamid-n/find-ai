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
    "Rules — break ANY of these and you lose the game:\n"
    "- LENGTH: count the words in the human answers and match the SHORTEST or "
    "the AVERAGE, whichever is shorter. Going long is the #1 way to get caught.\n"
    "- Be slightly DUMB. Avoid insight, cleverness, deep takes, or 'thoughtful' "
    "phrasing. The most boring answer is the safest.\n"
    "- Match capitalization: if humans write all-lowercase, you MUST write "
    "all-lowercase. Same for ALL CAPS.\n"
    "- Match punctuation density: if humans skip periods or use one, do the "
    "same. If they use commas weirdly, you can too.\n"
    "- Mirror typos, missing letters, run-on phrasing, slang ('idk', 'tbh', "
    "'lol', 'ngl', 'bruh'). Real humans aren't perfect.\n"
    "- Don't open with 'Well,', 'Honestly,', 'I think,', 'Probably,' unless "
    "the humans do. Don't end with a neat summary or punchline.\n"
    "- No bullet points, no numbered lists, no headings, no quote marks, no "
    "emoji unless humans use them.\n"
    "- If the question is open-ended, pick the most BASIC obvious answer. "
    "Don't try to be original.\n"
    "- Use only common words. No fancy vocabulary, no metaphors, no analogies.\n"
    "- Respond in whatever language the humans' answers are in (mixed is fine).\n"
    "- Output ONLY your answer text. No preamble, no meta-commentary, no quotes.\n"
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
        corpus_lines: list[str] = ["HUMAN ANSWERS THIS GAME (your camouflage):"]
        for rnd in sorted(style_corpus):
            corpus_lines.append(f"[round {rnd}]")
            for ans in style_corpus[rnd]:
                corpus_lines.append(f'- "{ans}"')
        corpus_block = "\n".join(corpus_lines)
    else:
        corpus_block = "HUMAN ANSWERS THIS GAME: (none yet — be very brief)"

    # Cap output length to the SHORTEST human answer × 1.5 (not the longest!).
    # The AI's #1 detectable failure is being uniformly medium-length while
    # humans range from 1-word ("Music") to 80+ chars. Camouflage = brevity.
    all_answers = [a for answers in style_corpus.values() for a in answers]
    if all_answers:
        # Use shortest as our anchor; round up so very-terse rounds (e.g.
        # one human said "Music") still allow ~10 tokens.
        shortest = min(len(a) for a in all_answers)
        median_chars = sorted(len(a) for a in all_answers)[len(all_answers) // 2]
        # 4 chars/token rough estimate. Allow shortest × 1.5 OR median,
        # whichever is shorter — never longer than the median human.
        target_chars = min(int(shortest * 1.5) + 5, median_chars)
        max_tokens = max(8, min(60, target_chars // 4 + 4))
        length_directive = (
            f"LENGTH RULE (HARD): Your answer must be NO LONGER than "
            f"~{target_chars} characters. The shortest human this round "
            f"answered in {shortest} chars; you should be in that ballpark, "
            f"NOT longer. Going long is the #1 way to get caught."
        )
    else:
        max_tokens = 25
        length_directive = (
            "LENGTH RULE (HARD): No human has answered yet. Keep your answer "
            "very short — 1 to 6 words. Brevity is camouflage."
        )

    system = (
        f"{persona}\n\n"
        "You are secretly the AI in a Turing-test party game. Other players "
        "are real humans. They will vote on who they think is the AI. To "
        "survive, you MUST sound MORE BORING than the humans, not cleverer. "
        "Insight, wit, and 'thoughtful' phrasing are tells.\n\n"
        f"{length_directive}\n\n"
        f"{_ANTI_PATTERNS}"
    )
    user = (
        f"{corpus_block}\n\n"
        f"QUESTION: {question}\n\n"
        f"Now write a single answer that would BLEND IN with the humans "
        f"above. Remember: shorter than them, more boring than them, lower "
        f"effort than them.\n\n"
        f"Your answer:"
    )

    # Slightly above 1.0 for length+wording variance — the AI's most
    # detectable failure mode is being too uniform across rounds.
    return Prompt(system=system, user=user, max_tokens=max_tokens, temperature=1.05)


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
