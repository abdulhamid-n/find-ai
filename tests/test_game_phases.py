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


async def test_non_submitter_is_kicked_for_subsequent_rounds(in_round_1):
    eng, _, g, sink, _ = in_round_1
    # P3 and P4 submit; P2 does NOT.
    await eng.submit_answer(game_id=g.id, user_id=1, text="a")
    await eng.submit_answer(game_id=g.id, user_id=3, text="b")
    await eng.submit_answer(game_id=g.id, user_id=4, text="c")
    # Let the 1s timer fire for the ANSWERING phase (p2 never submits).
    await asyncio.sleep(1.3)
    slots = await db.get_slots(eng.conn, g.id)
    p2_slot = next(s for s in slots if s.user_id == 2)
    assert p2_slot.kicked is True


async def test_reveal_transitions_to_discussing_and_then_to_round2(in_round_1):
    eng, _, g, sink, _ = in_round_1
    # All four humans submit → AI answers → reveal → discussing → next round.
    for uid in (1, 2, 3, 4):
        await eng.submit_answer(game_id=g.id, user_id=uid, text=f"ans{uid}")
    # After all humans submit, AI runs + reveal + discussion-start are immediate.
    await asyncio.sleep(0.05)
    # We should see a BroadcastDiscussionOpen.
    assert any(
        isinstance(e, game.BroadcastDiscussionOpen) and e.round_number == 1
        for e in sink.events
    )
    # Wait out the 1s discussion window.
    await asyncio.sleep(1.2)
    # Round 2 should have begun: AskPlayer events for round 2.
    round2_asks = [
        e for e in sink.events if isinstance(e, game.AskPlayer) and "Round 2" in e.text
    ]
    assert len(round2_asks) == 4


async def test_after_round_3_transitions_to_voting(in_round_1):
    eng, _, g, sink, _ = in_round_1
    # Play through 3 rounds quickly.
    for rnd in (1, 2, 3):
        reloaded = await db.get_game(eng.conn, g.id)
        assert reloaded.current_round == rnd
        for uid in (1, 2, 3, 4):
            await eng.submit_answer(game_id=g.id, user_id=uid, text=f"r{rnd}-u{uid}")
        # Let discussion window elapse.
        if rnd < 3:
            await asyncio.sleep(1.2)
    # After round 3 discussion, should transition to VOTING.
    await asyncio.sleep(1.2)
    g_after = await db.get_game(eng.conn, g.id)
    assert g_after.current_phase == game.Phase.VOTING.value
    # Each human should have received an AskPlayer with vote buttons.
    vote_asks = [
        e for e in sink.events
        if isinstance(e, game.AskPlayer) and e.buttons is not None
    ]
    assert len(vote_asks) >= 4
