"""Environment-loaded runtime configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    anthropic_api_key: str
    db_path: str
    bot_username: str  # e.g. "imposter_bot", used for deep-link URLs

    @classmethod
    def load(cls) -> "Settings":
        def _req(name: str) -> str:
            val = os.environ.get(name)
            if not val:
                raise RuntimeError(f"env var {name} is required")
            return val

        return cls(
            telegram_token=_req("TELEGRAM_TOKEN"),
            anthropic_api_key=_req("ANTHROPIC_API_KEY"),
            db_path=os.environ.get("DB_PATH", "imposter.db"),
            bot_username=_req("BOT_USERNAME"),
        )
