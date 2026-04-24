"""Culturally-neutral-ish first-name pool for Imposter fake-name assignment.

Names lean Uzbek / Russian / common-international to blend in mixed lobbies.
Pool >= 40 so two consecutive 10-player games can't accidentally reuse names.
"""
from __future__ import annotations

import random
from typing import Optional

POOL: list[str] = [
    # Uzbek-common
    "Dilnoza", "Javohir", "Ozoda", "Ulug'bek", "Kamron", "Nigora",
    "Sardor", "Malika", "Jasur", "Zuhra", "Akmal", "Madina",
    "Otabek", "Laylo", "Ruslan", "Kamila",
    # Russian-common
    "Dmitry", "Anastasia", "Ivan", "Olga", "Nikita", "Ekaterina",
    "Pavel", "Yulia",
    # Pan-Turkic / neutral
    "Aziz", "Sevara", "Temur", "Muslima", "Rustam", "Feruza",
    # International
    "Leo", "Mia", "Noah", "Ava", "Ethan", "Sofia", "Omar", "Zara",
    "Hana", "Reza", "Aria", "Kai",
]


def pick(n: int, *, rng: Optional[random.Random] = None) -> list[str]:
    """Return n distinct names from the pool. Raises if n > pool size."""
    if n > len(POOL):
        raise ValueError(f"not enough names in pool ({len(POOL)}) for n={n}")
    rng = rng or random.Random()
    return rng.sample(POOL, n)
