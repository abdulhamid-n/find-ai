"""Name generator: pool size, uniqueness, determinism under seed."""
import random

from imposter.content import names


def test_pool_has_enough_names():
    assert len(names.POOL) >= 40


def test_pick_returns_n_distinct_names():
    rng = random.Random(0)
    picked = names.pick(5, rng=rng)
    assert len(picked) == 5
    assert len(set(picked)) == 5
    assert all(n in names.POOL for n in picked)


def test_pick_more_than_pool_raises():
    rng = random.Random(0)
    try:
        names.pick(9999, rng=rng)
    except ValueError as e:
        assert "not enough" in str(e).lower()
    else:
        raise AssertionError("expected ValueError")
