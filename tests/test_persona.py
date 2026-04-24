import random

from imposter.content import persona


def test_pool_has_eight_plus_personas():
    assert len(persona.POOL) >= 8


def test_every_persona_is_nonempty_string():
    assert all(isinstance(p, str) and len(p) > 40 for p in persona.POOL)


def test_pick_returns_one_persona_from_pool():
    rng = random.Random(0)
    p = persona.pick(rng=rng)
    assert p in persona.POOL
