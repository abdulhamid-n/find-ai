import random

import pytest

from imposter import db, game


class _CollectingSink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _ScriptedLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    async def generate_answer(self, prompt):  # noqa: ARG002
        self.calls += 1
        return self.reply


@pytest.fixture
async def four_player_game():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _CollectingSink()
    cfg = game.GameConfig(answer_window_s=0, discussion_s=0, vote_window_s=0)
    llm = _ScriptedLLM(reply="idk, pineapple maybe")
    eng = game.GameEngine(conn=conn, llm=llm, emit=sink, config=cfg, rng=random.Random(0))
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    for i in (2, 3, 4):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    sink.events.clear()
    yield eng, room, g, sink, llm
    await conn.close()


async def test_submit_answer_inserts_row(four_player_game):
    eng, _, g, _, _ = four_player_game
    await eng.submit_answer(game_id=g.id, user_id=1, text="celery")
    answers = await db.get_answers_for_round(eng.conn, g.id, 1)
    assert any(a.body == "celery" and a.is_ai is False for a in answers)


async def test_submit_answer_enforces_char_cap(four_player_game):
    eng, _, g, _, _ = four_player_game
    with pytest.raises(game.AnswerTooLong):
        await eng.submit_answer(game_id=g.id, user_id=1, text="x" * 201)


async def test_submit_answer_twice_rejected(four_player_game):
    eng, _, g, _, _ = four_player_game
    await eng.submit_answer(game_id=g.id, user_id=1, text="first")
    with pytest.raises(game.AlreadySubmitted):
        await eng.submit_answer(game_id=g.id, user_id=1, text="second")


async def test_submit_answer_from_non_slot_rejected(four_player_game):
    eng, _, g, _, _ = four_player_game
    with pytest.raises(game.NotInGame):
        await eng.submit_answer(game_id=g.id, user_id=99, text="ghost")


async def test_last_human_submission_triggers_ai_generation(four_player_game):
    eng, _, g, _, llm = four_player_game
    # Four humans submit.
    for uid, ans in ((1, "celery"), (2, "carrots"), (3, "cabbage"), (4, "onion")):
        await eng.submit_answer(game_id=g.id, user_id=uid, text=ans)
    # AI should have been called exactly once.
    assert llm.calls == 1
    # AI answer should be in the DB tagged is_ai=1.
    answers = await db.get_answers_for_round(eng.conn, g.id, 1)
    ai_answers = [a for a in answers if a.is_ai]
    assert len(ai_answers) == 1
    assert ai_answers[0].body == "idk, pineapple maybe"
