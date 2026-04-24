import random

import pytest

from imposter.content import questions


def test_default_bank_loads_and_has_seed_questions():
    bank = questions.load_default()
    assert len(bank) >= 40, "seed bank should have >= 40 questions"
    assert all(isinstance(q, str) for q in bank)
    assert all(10 <= len(q) <= 140 for q in bank)


def test_pick_returns_n_distinct_questions():
    bank = questions.load_default()
    rng = random.Random(0)
    picked = questions.pick(bank, 3, exclude=[], rng=rng)
    assert len(picked) == 3
    assert len(set(picked)) == 3


def test_pick_honours_exclude():
    bank = ["a", "b", "c", "d"]
    rng = random.Random(0)
    picked = questions.pick(bank, 2, exclude=["a", "b"], rng=rng)
    assert set(picked) <= {"c", "d"}


def test_pick_raises_when_not_enough_after_exclude():
    bank = ["a", "b"]
    rng = random.Random(0)
    with pytest.raises(ValueError):
        questions.pick(bank, 3, exclude=["a"], rng=rng)
