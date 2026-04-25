"""Regression tests for the three high-severity findings from the Codex
adversarial review of 2026-04-25.

1. close_room must cancel the active game's timer and abandon the active
   game so phase transitions can't continue.
2. resume_in_progress_games must advance a game caught in REVEAL.
3. insert_player must clear left_at on rejoin (not silently no-op).
"""
from __future__ import annotations

import asyncio
import random
import time

import pytest

from imposter import db, game


class _Sink:
    def __init__(self):
        self.events: list = []

    async def __call__(self, ev):
        self.events.append(ev)


class _LLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "blend in"


def _fast_cfg() -> game.GameConfig:
    return game.GameConfig(
        answer_window_s=1,
        reveal_pause_s=0,
        discussion_s=1,
        vote_window_s=1,
        drama_pause_s=0,
        min_players=4,
    )


# -------------------------------------------------------------------------
# Finding 1 — close_room cancels timer + abandons active game
# -------------------------------------------------------------------------

async def test_close_room_abandons_active_game_and_stops_emissions():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _Sink()
    eng = game.GameEngine(
        conn=conn, llm=_LLM(), emit=sink, config=_fast_cfg(), rng=random.Random(0)
    )
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    for i in (2, 3, 4):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    assert g.current_phase == game.Phase.ANSWERING.value

    # Host closes the room mid-ANSWERING.
    sink.events.clear()
    await eng.close_room(room_id=room.id, reason="bye")

    # Active game must be abandoned, room closed.
    g_after = await db.get_game(conn, g.id)
    assert g_after.status == "abandoned"
    room_after = await db.get_room(conn, room.id)
    assert room_after.status == "closed"

    # Wait long enough for any leftover phase timer to have fired had it
    # not been cancelled. Should produce NO BroadcastReveal / BroadcastFinal.
    await asyncio.sleep(1.5)
    bad = [
        e for e in sink.events
        if isinstance(e, (game.BroadcastReveal, game.BroadcastFinal,
                          game.BroadcastDiscussionOpen))
    ]
    assert bad == [], f"expected no further phase events; got {bad!r}"

    # Room must still be closed (not silently re-opened by a phase fn).
    room_final = await db.get_room(conn, room.id)
    assert room_final.status == "closed"
    await conn.close()


# -------------------------------------------------------------------------
# Finding 2 — REVEAL recovers on restart instead of stranding the game
# -------------------------------------------------------------------------

async def test_resume_advances_game_stuck_in_reveal():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    now = int(time.time())
    await db.insert_room(
        conn, room_id="rR", host_user_id=1, mode="solo", group_chat_id=None,
        invite_token="tR", created_at=now,
    )
    for uid in (1, 2, 3, 4):
        await db.insert_player(
            conn, room_id="rR", user_id=uid, display_name=f"U{uid}", joined_at=now
        )
    # Seed a game persistently in REVEAL phase — simulates a crash between
    # _reveal_round emitting the reveal and writing DISCUSSING.
    game_id = await db.insert_game(
        conn, room_id="rR", ai_slot=0, current_phase="reveal", now=now,
    )
    await db.insert_slots(conn, game_id=game_id, slots=[
        (0, None, "AI"), (1, 1, "A"), (2, 2, "B"), (3, 3, "C"), (4, 4, "D"),
    ])
    await db.insert_rounds(
        conn, game_id=game_id, questions=["q1", "q2", "q3"], now=now,
    )

    sink = _Sink()
    eng = game.GameEngine(
        conn=conn, llm=_LLM(), emit=sink,
        config=game.GameConfig(discussion_s=45, answer_window_s=45, vote_window_s=60),
        rng=random.Random(0),
    )
    await eng.resume_in_progress_games()
    # Yield once so any task created during resume runs.
    await asyncio.sleep(0.05)

    g_after = await db.get_game(conn, game_id)
    assert g_after.status == "in_progress", "game must NOT be stranded"
    assert g_after.current_phase == game.Phase.DISCUSSING.value, (
        f"REVEAL must advance to DISCUSSING on resume; got {g_after.current_phase}"
    )
    # A discussion-open event was emitted.
    assert any(isinstance(e, game.BroadcastDiscussionOpen) for e in sink.events)

    # Cancel the new timer so the test exits quickly.
    for t in list(eng._timers.values()):
        t.cancel()
    await asyncio.sleep(0)
    await conn.close()


# -------------------------------------------------------------------------
# Finding 3 — rejoin after left_at clears the marker
# -------------------------------------------------------------------------

async def test_idle_open_room_is_auto_closed_by_watchdog():
    """Open rooms whose last_activity_at is older than lobby_idle_timeout_s
    should be auto-closed by _close_idle_rooms."""
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _Sink()
    cfg = game.GameConfig(lobby_idle_timeout_s=600)
    eng = game.GameEngine(
        conn=conn, llm=_LLM(), emit=sink, config=cfg, rng=random.Random(0)
    )
    # Create a room with last_activity_at far in the past.
    now = int(time.time())
    stale = now - 700  # 11.7 min ago
    await db.insert_room(
        conn, room_id="rIdle", host_user_id=1, mode="solo", group_chat_id=None,
        invite_token="tIdle", created_at=stale,
    )
    # Force last_activity_at into the past (insert_room sets it to created_at,
    # but we want to ensure the threshold logic is what's working).
    await conn.execute(
        "UPDATE room SET last_activity_at = ? WHERE id = ?", (stale, "rIdle"),
    )
    await conn.commit()

    # And one fresh room that should NOT be closed.
    await db.insert_room(
        conn, room_id="rFresh", host_user_id=2, mode="solo", group_chat_id=None,
        invite_token="tFresh", created_at=now,
    )

    await eng._close_idle_rooms()

    stale_after = await db.get_room(conn, "rIdle")
    fresh_after = await db.get_room(conn, "rFresh")
    assert stale_after.status == "closed", "stale open room must be closed"
    assert fresh_after.status == "open", "fresh open room must NOT be closed"
    # Should have emitted a BroadcastRoomClosed for the stale one.
    closed_events = [e for e in sink.events if isinstance(e, game.BroadcastRoomClosed)]
    assert len(closed_events) == 1
    assert closed_events[0].room_id == "rIdle"
    await conn.close()


async def test_insert_player_clears_left_at_on_rejoin():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    now = int(time.time())
    await db.insert_room(
        conn, room_id="rJ", host_user_id=99, mode="solo", group_chat_id=None,
        invite_token="tJ", created_at=now,
    )
    await db.insert_player(
        conn, room_id="rJ", user_id=42, display_name="Mara", joined_at=now,
    )
    # Mark them as left (e.g. transient send failure under the OLD bug).
    await db.mark_player_left(conn, room_id="rJ", user_id=42, now=now + 5)
    players_during = await db.get_players(conn, "rJ")
    assert all(p.user_id != 42 for p in players_during), (
        "left player should not appear in active list"
    )

    # Rejoin — under the OLD (INSERT OR IGNORE) code this was a silent no-op
    # and player 42 stayed "left" forever. Under the new UPSERT, left_at
    # clears and they show up as active again.
    await db.insert_player(
        conn, room_id="rJ", user_id=42, display_name="Mara2", joined_at=now + 10,
    )
    players_after = await db.get_players(conn, "rJ")
    rejoined = [p for p in players_after if p.user_id == 42]
    assert len(rejoined) == 1, "rejoin must surface player as active"
    assert rejoined[0].display_name == "Mara2", (
        "display_name must update on rejoin"
    )
    assert rejoined[0].left_at is None, "left_at must be cleared on rejoin"
    await conn.close()
