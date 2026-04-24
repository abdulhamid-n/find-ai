import asyncio
import random

import pytest

from imposter import db, game


class _Sink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _LLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "blend answer"


@pytest.fixture
async def at_voting_phase():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _Sink()
    cfg = game.GameConfig(
        answer_window_s=0, discussion_s=0.05, vote_window_s=1, drama_pause_s=0,
        min_players=4,
    )
    eng = game.GameEngine(conn=conn, llm=_LLM(), emit=sink, config=cfg, rng=random.Random(0))
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    for i in (2, 3, 4):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    # Play 3 rounds — submit all answers then wait for discussion timer to expire.
    for rnd in (1, 2, 3):
        for uid in (1, 2, 3, 4):
            await eng.submit_answer(game_id=g.id, user_id=uid, text=f"r{rnd}u{uid}")
        # Wait for discussion window to elapse before the next round.
        await asyncio.sleep(0.15)
    g = await db.get_game(conn, g.id)
    sink.events.clear()
    yield eng, g, sink
    # Cancel any remaining timers.
    for t in list(eng._timers.values()):
        t.cancel()
    await asyncio.sleep(0)
    await conn.close()


async def test_submit_vote_records_correctness(at_voting_phase):
    eng, g, _ = at_voting_phase
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    votes = await db.get_votes_for_game(eng.conn, g.id)
    assert any(v.voter_user_id == 1 and v.correct for v in votes)


async def _wrong_slot_for(eng, g, voter_user_id: int) -> int:
    """Return a slot index that is neither the AI slot nor the voter's own slot."""
    from imposter import db as _db
    slots = await _db.get_slots(eng.conn, g.id)
    my_slot = next(s.slot_index for s in slots if s.user_id == voter_user_id)
    for s in slots:
        if not s.kicked and s.slot_index != g.ai_slot and s.slot_index != my_slot:
            return s.slot_index
    raise RuntimeError("No valid wrong slot found")


async def test_last_vote_triggers_final_reveal(at_voting_phase):
    eng, g, sink = at_voting_phase
    # All 4 humans vote.
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    await eng.submit_vote(game_id=g.id, voter_user_id=2, target_slot=g.ai_slot)
    # Users 3 and 4 vote for an incorrect (but valid) slot.
    wrong_3 = await _wrong_slot_for(eng, g, 3)
    wrong_4 = await _wrong_slot_for(eng, g, 4)
    await eng.submit_vote(game_id=g.id, voter_user_id=3, target_slot=wrong_3)
    await eng.submit_vote(game_id=g.id, voter_user_id=4, target_slot=wrong_4)
    # Small yield so the transition tasks run.
    await asyncio.sleep(0.05)
    finals = [e for e in sink.events if isinstance(e, game.BroadcastFinal)]
    assert len(finals) == 1
    # Game marked completed.
    g_after = await db.get_game(eng.conn, g.id)
    assert g_after.status == "completed"
    # Room reopened (leaderboard continues).
    room = await db.get_room(eng.conn, g.room_id)
    assert room.status == "open"


async def test_voting_timer_forces_final_with_partial_votes(at_voting_phase):
    eng, g, sink = at_voting_phase
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    # Three humans don't vote; 1s timer fires.
    await asyncio.sleep(1.3)
    finals = [e for e in sink.events if isinstance(e, game.BroadcastFinal)]
    assert len(finals) == 1
