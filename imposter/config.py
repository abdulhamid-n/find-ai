"""Environment-loaded runtime configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    db_path: str
    bot_username: str  # e.g. "imposter_bot", used for deep-link URLs
    # Exactly one of these is set. The one that's set determines which LLM
    # adapter bot.py constructs. Explicit LLM_PROVIDER env var wins if both keys
    # are present.
    anthropic_api_key: Optional[str]
    google_api_key: Optional[str]
    llm_provider: str  # "anthropic" | "google"
    llm_model: Optional[str]  # None = adapter default

    @classmethod
    def load(cls) -> "Settings":
        def _req(name: str) -> str:
            val = os.environ.get(name)
            if not val:
                raise RuntimeError(f"env var {name} is required")
            return val

        anthropic_key = os.environ.get("ANTHROPIC_API_KEY") or None
        google_key = (
            os.environ.get("GOOGLE_API_KEY")
            or os.environ.get("GEMINI_API_KEY")
            or None
        )
        explicit = (os.environ.get("LLM_PROVIDER") or "").strip().lower() or None

        if explicit == "anthropic":
            provider = "anthropic"
        elif explicit in ("google", "gemini"):
            provider = "google"
        elif anthropic_key and not google_key:
            provider = "anthropic"
        elif google_key and not anthropic_key:
            provider = "google"
        elif anthropic_key and google_key:
            # Both present, no LLM_PROVIDER override — prefer Anthropic (the
            # spec default).
            provider = "anthropic"
        else:
            raise RuntimeError(
                "No LLM credentials found. Set ANTHROPIC_API_KEY or "
                "GOOGLE_API_KEY (also accepted: GEMINI_API_KEY)."
            )

        if provider == "anthropic" and not anthropic_key:
            raise RuntimeError("LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is unset.")
        if provider == "google" and not google_key:
            raise RuntimeError(
                "LLM_PROVIDER=google but GOOGLE_API_KEY/GEMINI_API_KEY is unset."
            )

        return cls(
            telegram_token=_req("TELEGRAM_TOKEN"),
            db_path=os.environ.get("DB_PATH", "imposter.db"),
            bot_username=_req("BOT_USERNAME"),
            anthropic_api_key=anthropic_key,
            google_api_key=google_key,
            llm_provider=provider,
            llm_model=os.environ.get("LLM_MODEL") or None,
        )
