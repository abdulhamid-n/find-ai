"""Question-bank loader and picker.

The bank is themed: a dict of theme-key → list of questions. Hosts pick a
theme per room. Older callers can still use `load_default()` to get the
flat union of all themes when they don't care about theme.
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Iterable, Optional

_DEFAULT_BANK_PATH = Path(__file__).resolve().parents[2] / "data" / "questions.json"

DEFAULT_THEME = "light"


def load_themes(path: Path | None = None) -> dict[str, dict]:
    """Return the themes dict, keyed by theme id. Each value has
    {name, description, questions}. Falls back to wrapping a legacy flat
    `{questions: [...]}` file as a single 'light' theme."""
    p = path or _DEFAULT_BANK_PATH
    raw = json.loads(p.read_text(encoding="utf-8"))
    if "themes" in raw:
        return raw["themes"]
    # Legacy flat schema fallback.
    return {DEFAULT_THEME: {
        "name": "Light & Easy",
        "description": "Default questions.",
        "questions": list(raw.get("questions", [])),
    }}


def theme_questions(theme: str, *, themes: dict[str, dict] | None = None) -> list[str]:
    themes = themes if themes is not None else load_themes()
    if theme in themes:
        return list(themes[theme]["questions"])
    # Unknown theme — fall back to default to keep games unblocked.
    return list(themes[DEFAULT_THEME]["questions"])


def load_default() -> list[str]:
    """Back-compat: return the flat union of every theme's questions."""
    themes = load_themes()
    out: list[str] = []
    for t in themes.values():
        out.extend(t["questions"])
    return out


def load(path: Path) -> list[str]:
    """Back-compat: return the flat union for an explicit path."""
    themes = load_themes(path)
    out: list[str] = []
    for t in themes.values():
        out.extend(t["questions"])
    return out


def pick(
    bank: list[str],
    n: int,
    *,
    exclude: Iterable[str],
    rng: Optional[random.Random] = None,
) -> list[str]:
    rng = rng or random.Random()
    excluded = set(exclude)
    pool = [q for q in bank if q not in excluded]
    if len(pool) < n:
        raise ValueError(
            f"not enough questions: pool={len(pool)} after exclude, need {n}"
        )
    return rng.sample(pool, n)
