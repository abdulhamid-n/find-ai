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


async def _wrong_slot_for(eng, g, voter_user_id: int) -> int:
    """Return a slot index that is neither the AI slot nor the voter's own slot."""
    from imposter import db as _db
    slots = await _db.get_slots(eng.conn, g.id)
    my_slot = next(s.slot_index for s in slots if s.user_id == voter_user_id)
    for s in slots:
        if s.slot_index != g.ai_slot and s.slot_index != my_slot:
            return s.slot_index
    raise RuntimeError("No valid wrong slot found")


@pytest.fixture
async def at_final_voting_phase():
    """Build a 3-round game and play through to the FINAL round's VOTING phase
    so tests can cast the last round's votes and observe the final-reveal flow."""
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
    # Play through rounds 1 and 2: answer + discussion + vote each round.
    for rnd in (1, 2):
        for uid in (1, 2, 3, 4):
            await eng.submit_answer(game_id=g.id, user_id=uid, text=f"r{rnd}u{uid}")
        await asyncio.sleep(0.15)  # discussion timer fires → VOTING
        # Vote — half correct, half wrong, doesn't matter for the fixture.
        ai_slot = (await db.get_game(conn, g.id)).ai_slot
        for uid in (1, 2, 3, 4):
            await eng.submit_vote(
                game_id=g.id, voter_user_id=uid, target_slot=ai_slot,
            )
        await asyncio.sleep(0.05)  # let _close_voting advance
    # Round 3: answers + discussion → land at the final VOTING phase.
    for uid in (1, 2, 3, 4):
        await eng.submit_answer(game_id=g.id, user_id=uid, text=f"r3u{uid}")
    await asyncio.sleep(0.15)
    g = await db.get_game(conn, g.id)
    assert g.current_phase == game.Phase.VOTING.value
    assert g.current_round == 3
    sink.events.clear()
    yield eng, g, sink
    for t in list(eng._timers.values()):
        t.cancel()
    await asyncio.sleep(0)
    await conn.close()


async def test_submit_vote_records_correctness(at_final_voting_phase):
    eng, g, _ = at_final_voting_phase
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    votes = await db.get_votes_for_round(eng.conn, g.id, g.current_round)
    assert any(v.voter_user_id == 1 and v.correct for v in votes)


async def test_last_vote_triggers_final_reveal(at_final_voting_phase):
    eng, g, sink = at_final_voting_phase
    # All 4 humans vote in the final round.
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    await eng.submit_vote(game_id=g.id, voter_user_id=2, target_slot=g.ai_slot)
    wrong_3 = await _wrong_slot_for(eng, g, 3)
    wrong_4 = await _wrong_slot_for(eng, g, 4)
    await eng.submit_vote(game_id=g.id, voter_user_id=3, target_slot=wrong_3)
    await eng.submit_vote(game_id=g.id, voter_user_id=4, target_slot=wrong_4)
    await asyncio.sleep(0.05)
    finals = [e for e in sink.events if isinstance(e, game.BroadcastFinal)]
    assert len(finals) == 1
    g_after = await db.get_game(eng.conn, g.id)
    assert g_after.status == "completed"
    room = await db.get_room(eng.conn, g.room_id)
    assert room.status == "open"


async def test_voting_timer_forces_final_with_partial_votes(at_final_voting_phase):
    eng, g, sink = at_final_voting_phase
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    await asyncio.sleep(1.3)  # vote_window_s
    finals = [e for e in sink.events if isinstance(e, game.BroadcastFinal)]
    assert len(finals) == 1
