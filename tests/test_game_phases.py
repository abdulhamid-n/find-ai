import asyncio
import random

import pytest

from imposter import db, game


class _CollectingSink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _ScriptedLLM:
    def __init__(self, reply: str = "blend answer"):
        self.reply = reply
        self.calls = 0

    async def generate_answer(self, prompt):  # noqa: ARG002
        self.calls += 1
        return self.reply


def _fast_config():
    # Durations small enough that tests are fast but not zero (so the asyncio
    # timer task actually runs).
    return game.GameConfig(
        answer_window_s=1,  # real timer, 1s
        reveal_pause_s=0,
        discussion_s=1,
        vote_window_s=1,
        drama_pause_s=0,
        min_players=4,
    )


@pytest.fixture
async def in_round_1():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _CollectingSink()
    llm = _ScriptedLLM()
    eng = game.GameEngine(
        conn=conn,
        llm=llm,
        emit=sink,
        config=_fast_config(),
        rng=random.Random(0),
    )
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    for i in (2, 3, 4):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    sink.events.clear()
    yield eng, room, g, sink, llm
    # Cancel any remaining tasks.
    for t in list(eng._timers.values()):
        t.cancel()
    await asyncio.sleep(0)
    await conn.close()


async def test_answer_window_timer_closes_round_even_if_nobody_submits(in_round_1):
    eng, _, g, sink, llm = in_round_1
    # Wait for the 1-second answer window to expire.
    await asyncio.sleep(1.3)
    # AI should have been generated (once).
    assert llm.calls == 1
    # Reveal broadcast should have been emitted for round 1.
    reveals = [e for e in sink.events if isinstance(e, game.BroadcastReveal)]
    assert any(r.round_number == 1 for r in reveals)


async def test_non_submitter_is_NOT_kicked_under_new_rules(in_round_1):
    """Old behavior: missing the 45s answer window → permanent kick.
    New behavior: just absent from this round's reveal; can answer next round."""
    eng, _, g, sink, _ = in_round_1
    await eng.submit_answer(game_id=g.id, user_id=1, text="a")
    await eng.submit_answer(game_id=g.id, user_id=3, text="b")
    await eng.submit_answer(game_id=g.id, user_id=4, text="c")
    # P2 never submits. Let answer-window timer expire.
    await asyncio.sleep(1.3)
    slots = await db.get_slots(eng.conn, g.id)
    p2_slot = next(s for s in slots if s.user_id == 2)
    # Slot should NOT be flagged as kicked under the new rule.
    assert p2_slot.kicked is False


async def test_round1_goes_into_voting_after_discussion(in_round_1):
    """Per-round voting: discussion of any round leads into VOTING for that
    same round, not directly to the next round's ANSWERING."""
    eng, _, g, sink, _ = in_round_1
    for uid in (1, 2, 3, 4):
        await eng.submit_answer(game_id=g.id, user_id=uid, text=f"ans{uid}")
    await asyncio.sleep(0.05)
    assert any(
        isinstance(e, game.BroadcastDiscussionOpen) and e.round_number == 1
        for e in sink.events
    )
    # Wait out the 1s discussion window. Game should now be in VOTING.
    await asyncio.sleep(1.3)
    g_after = await db.get_game(eng.conn, g.id)
    assert g_after.current_phase == game.Phase.VOTING.value
    # Vote prompt with buttons should have gone to each human.
    vote_asks = [
        e for e in sink.events
        if isinstance(e, game.AskPlayer) and e.buttons is not None
    ]
    assert len(vote_asks) >= 4
    # Round 2 should NOT have started yet (waiting for the vote).
    round2_asks = [
        e for e in sink.events if isinstance(e, game.AskPlayer)
        and e.buttons is None and "Round 2" in e.text
    ]
    assert round2_asks == []


async def test_voting_after_each_round_then_advances_to_next(in_round_1):
    """Vote in round 1 (after discussion) → advances to round 2 ANSWERING."""
    eng, _, g, sink, _ = in_round_1
    # Round 1: answer + discuss → wait for VOTING phase.
    for uid in (1, 2, 3, 4):
        await eng.submit_answer(game_id=g.id, user_id=uid, text=f"r1u{uid}")
    await asyncio.sleep(1.3)  # discussion timer
    g_after = await db.get_game(eng.conn, g.id)
    assert g_after.current_phase == game.Phase.VOTING.value
    # Cast a vote from each human (target the AI slot for simplicity).
    for uid in (1, 2, 3, 4):
        await eng.submit_vote(
            game_id=g.id, voter_user_id=uid, target_slot=g_after.ai_slot,
        )
    await asyncio.sleep(0.05)
    # Should now be in round 2's ANSWERING phase.
    g_round2 = await db.get_game(eng.conn, g.id)
    assert g_round2.current_phase == game.Phase.ANSWERING.value
    assert g_round2.current_round == 2
