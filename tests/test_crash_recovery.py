import random
import time

import pytest

from imposter import db, game


class _Sink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _LLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "x"


async def test_resume_aborts_games_caught_in_stale_ai_generation():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    # Seed a game that was in ANSWERING with phase_started_at FAR in the past.
    now_past = int(time.time()) - 3600
    await db.insert_room(
        conn, room_id="r", host_user_id=1, mode="solo", group_chat_id=None,
        invite_token="t", created_at=now_past,
    )
    for uid in (1, 2, 3, 4):
        await db.insert_player(conn, room_id="r", user_id=uid, display_name=f"U{uid}", joined_at=now_past)
    game_id = await db.insert_game(
        conn, room_id="r", ai_slot=0, current_phase="answering",
        rounds_per_game=3, now=now_past,
    )
    await db.insert_slots(conn, game_id=game_id, slots=[
        (0, None, "AI"), (1, 1, "A"), (2, 2, "B"), (3, 3, "C"), (4, 4, "D"),
    ])
    await db.insert_rounds(
        conn, game_id=game_id, questions=["q1", "q2", "q3"], now=now_past,
    )

    sink = _Sink()
    cfg = game.GameConfig(answer_window_s=45)
    eng = game.GameEngine(conn=conn, llm=_LLM(), emit=sink, config=cfg, rng=random.Random(0))
    await eng.resume_in_progress_games()

    # Game should be abandoned.
    g = await db.get_game(conn, game_id)
    assert g.status == "abandoned"
    # Abort broadcast emitted.
    assert any(isinstance(e, game.AbortGame) for e in sink.events)
    await conn.close()


async def test_resume_reschedules_live_phase():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    now = int(time.time())
    await db.insert_room(
        conn, room_id="r2", host_user_id=1, mode="solo", group_chat_id=None,
        invite_token="t2", created_at=now,
    )
    for uid in (1, 2, 3, 4):
        await db.insert_player(conn, room_id="r2", user_id=uid, display_name=f"U{uid}", joined_at=now)
    # Game entered DISCUSSING 5 seconds ago; discussion is 45s, so 40s left.
    game_id = await db.insert_game(
        conn, room_id="r2", ai_slot=0, current_phase="discussing",
        rounds_per_game=3, now=now - 5,
    )
    await db.insert_slots(conn, game_id=game_id, slots=[
        (0, None, "AI"), (1, 1, "A"), (2, 2, "B"), (3, 3, "C"), (4, 4, "D"),
    ])
    await db.insert_rounds(conn, game_id=game_id, questions=["q1", "q2", "q3"], now=now - 10)

    sink = _Sink()
    eng = game.GameEngine(
        conn=conn, llm=_LLM(), emit=sink,
        config=game.GameConfig(discussion_s=45),
        rng=random.Random(0),
    )
    await eng.resume_in_progress_games()
    import asyncio
    await asyncio.sleep(0)
    g = await db.get_game(conn, game_id)
    assert g.status == "in_progress"  # not aborted
    # A timer should be registered for this room.
    assert "r2" in eng._timers
    # Cancel so the test doesn't hang.
    eng._timers["r2"].cancel()
    await conn.close()
