import random

import pytest

from imposter import db, game


class _CollectingSink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _StubLLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "stub answer"


@pytest.fixture
async def eng_and_room():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _CollectingSink()
    cfg = game.GameConfig(
        answer_window_s=0,  # disable real timers in this task's tests
        discussion_s=0,
        vote_window_s=0,
        drama_pause_s=0,
        reveal_pause_s=0,
    )
    eng = game.GameEngine(
        conn=conn, llm=_StubLLM(), emit=sink, config=cfg, rng=random.Random(0)
    )
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="Host")
    for i in range(2, 5):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    sink.events.clear()
    yield eng, room, sink
    await conn.close()


async def test_begin_game_requires_host(eng_and_room):
    eng, room, _ = eng_and_room
    with pytest.raises(game.NotHost):
        await eng.begin_game(room_id=room.id, requester_user_id=99)


async def test_begin_game_requires_min_players(eng_and_room):
    eng, room, _ = eng_and_room
    # Mark all but the host as left.
    for uid in (2, 3, 4):
        await db.mark_player_left(eng.conn, room.id, uid, eng._now())
    with pytest.raises(game.NotEnoughPlayers):
        await eng.begin_game(room_id=room.id, requester_user_id=1)


async def test_begin_game_creates_game_and_slots(eng_and_room):
    eng, room, sink = eng_and_room
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    assert g.status == "in_progress"
    assert g.current_phase == game.Phase.ANSWERING.value
    assert g.current_round == 1
    # Exactly N+1 slots: 4 humans + 1 AI.
    slots = await db.get_slots(eng.conn, g.id)
    assert len(slots) == 5
    ai_slots = [s for s in slots if s.user_id is None]
    assert len(ai_slots) == 1
    assert ai_slots[0].slot_index == g.ai_slot
    # 3 rounds with questions.
    rounds = await db.get_rounds(eng.conn, g.id)
    assert len(rounds) == 3
    assert all(r.question for r in rounds)


async def test_begin_game_asks_each_human_for_round1_answer(eng_and_room):
    eng, room, sink = eng_and_room
    await eng.begin_game(room_id=room.id, requester_user_id=1)
    asks = [e for e in sink.events if isinstance(e, game.AskPlayer)]
    # 4 humans asked.
    assert {a.user_id for a in asks} == {1, 2, 3, 4}
    assert all("Round 1" in a.text for a in asks)
