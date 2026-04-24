"""Question-bank loader and picker."""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Iterable, Optional

_DEFAULT_BANK_PATH = Path(__file__).resolve().parents[2] / "data" / "questions.json"


def load_default() -> list[str]:
    return load(_DEFAULT_BANK_PATH)


def load(path: Path) -> list[str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return list(raw["questions"])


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
