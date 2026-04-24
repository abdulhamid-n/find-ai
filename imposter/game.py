"""Game state machine. The only module that owns game rules.

This module is *Telegram-unaware*. It emits Event objects; a caller
(handlers.py in production, a test sink in tests) translates those into
actual Telegram API calls or records them for assertion.

Behavior methods (create_room, join_room, begin_game, submit_answer,
submit_vote, advance_phase, etc.) are added in Tasks 8–12. This task
only lays down types.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable, Optional, Union


class Phase(str, Enum):
    LOBBY = "lobby"
    ANSWERING = "answering"
    REVEAL = "reveal"
    DISCUSSING = "discussing"
    VOTING = "voting"
    FINAL_REVEAL = "final_reveal"
    GAME_OVER = "game_over"


# ---------- Events ----------
# These are the only things game.py emits outward. handlers.py translates
# each into a Telegram action. Tests collect them for assertions.

@dataclass(frozen=True)
class AskPlayer:
    """DM a specific player a prompt (question or vote)."""
    room_id: str
    user_id: int
    text: str
    # Optional inline-keyboard spec: list of (button_label, callback_data).
    buttons: Optional[list[tuple[str, str]]] = None


@dataclass(frozen=True)
class BroadcastLobby:
    """Announce lobby state (join/leave/start) to every participant."""
    room_id: str
    text: str


@dataclass(frozen=True)
class BroadcastReveal:
    """Post a round's revealed answers."""
    room_id: str
    round_number: int
    # [(fake_name, answer_text)] in shuffle order.
    answers: list[tuple[str, str]]


@dataclass(frozen=True)
class BroadcastDiscussionOpen:
    room_id: str
    round_number: int
    duration_s: int


@dataclass(frozen=True)
class BroadcastDiscussionMessage:
    """Solo-mode anonymous relay: rebroadcast a player message to all."""
    room_id: str
    text: str  # already prefixed "Anonymous: ..."


@dataclass(frozen=True)
class BroadcastFinal:
    """End-of-game reveal + leaderboard."""
    room_id: str
    ai_fake_name: str
    correct_voter_names: list[str]
    wrong_voter_names: list[str]
    leaderboard_lines: list[str]  # pre-rendered


@dataclass(frozen=True)
class BroadcastRoomClosed:
    room_id: str
    text: str


@dataclass(frozen=True)
class AbortGame:
    """Tell participants the game is abandoned (AI failure, crash recovery)."""
    room_id: str
    reason: str


Event = Union[
    AskPlayer,
    BroadcastLobby,
    BroadcastReveal,
    BroadcastDiscussionOpen,
    BroadcastDiscussionMessage,
    BroadcastFinal,
    BroadcastRoomClosed,
    AbortGame,
]


EventSink = Callable[[Event], Awaitable[None]]
"""Async callable that handles one emitted event. In production, handlers.py
provides this; in tests, a list-collector does."""


@dataclass
class GameConfig:
    """Tunable constants. Overridable in tests for fast timers."""
    answer_window_s: int = 45
    reveal_pause_s: int = 5
    discussion_s: int = 45
    vote_window_s: int = 60
    drama_pause_s: int = 10
    room_idle_timeout_s: int = 30 * 60
    min_players: int = 4
    max_players: int = 10
    char_cap: int = 200
    rounds_per_game: int = 3


DEFAULT_CONFIG = GameConfig()


# ---------- Exceptions ----------

class GameError(Exception):
    pass


class UnknownRoom(GameError):
    pass


class AlreadyInRoom(GameError):
    pass


class RoomFull(GameError):
    pass


class RoomNotOpen(GameError):
    pass


class NotHost(GameError):
    pass


class NotEnoughPlayers(GameError):
    pass


# ---------- ID generation ----------

_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # exclude confusing chars


def _gen_id(rng, length: int) -> str:
    return "".join(rng.choice(_ALPHABET) for _ in range(length))


# Behavior class — methods added in later tasks.
class GameEngine:
    """Holds the DB connection, LLM adapter, config, and event sink.

    Methods added in Tasks 8–12.
    """

    def __init__(
        self,
        conn,
        llm,
        emit: EventSink,
        config: GameConfig = DEFAULT_CONFIG,
        rng=None,
        now=None,
    ):
        import random
        import time as _time

        self.conn = conn
        self.llm = llm
        self.emit = emit
        self.config = config
        self.rng = rng or random.Random()
        self._now = now or (lambda: int(_time.time()))
        # room_id -> asyncio.Task running the phase timer
        self._timers: dict[str, asyncio.Task] = {}

    async def create_room(
        self,
        *,
        host_user_id: int,
        mode: str,
        host_display_name: str,
        group_chat_id: Optional[int] = None,
    ):
        from imposter import db as _db

        # Reject if host is already in an open room.
        existing = await _db.find_open_room_for_user(self.conn, host_user_id)
        if existing is not None:
            raise AlreadyInRoom(existing)

        assert mode in ("group", "solo")
        now = self._now()
        room_id = _gen_id(self.rng, 6)
        invite_token = _gen_id(self.rng, 8)
        await _db.insert_room(
            self.conn,
            room_id=room_id,
            host_user_id=host_user_id,
            mode=mode,
            group_chat_id=group_chat_id,
            invite_token=invite_token,
            created_at=now,
        )
        await _db.insert_player(
            self.conn,
            room_id=room_id,
            user_id=host_user_id,
            display_name=host_display_name,
            joined_at=now,
        )
        room = await _db.get_room(self.conn, room_id)
        await self.emit(BroadcastLobby(
            room_id=room_id,
            text=(
                f"Room created. Share this link to invite players:\n"
                f"t.me/YOUR_BOT?start={invite_token}\n\n"
                f"Minimum {self.config.min_players} players. /start_game when ready."
            ),
        ))
        return room

    async def join_room_by_token(
        self, *, invite_token: str, user_id: int, display_name: str
    ):
        from imposter import db as _db

        room = await _db.get_room_by_token(self.conn, invite_token)
        if room is None:
            raise UnknownRoom(invite_token)
        if room.status == "closed":
            raise RoomNotOpen(room.id)

        # Idempotency: already joined?
        players = await _db.get_players(self.conn, room.id)
        if any(p.user_id == user_id for p in players):
            return room

        # Already in a different open room?
        other = await _db.find_open_room_for_user(self.conn, user_id)
        if other is not None and other != room.id:
            raise AlreadyInRoom(other)

        # Room full?
        if len(players) >= self.config.max_players:
            raise RoomFull(room.id)

        now = self._now()
        await _db.insert_player(
            self.conn,
            room_id=room.id,
            user_id=user_id,
            display_name=display_name,
            joined_at=now,
        )
        await _db.touch_room(self.conn, room.id, now)
        count = await _db.count_players_in_room(self.conn, room.id)
        await self.emit(BroadcastLobby(
            room_id=room.id,
            text=f"{display_name} joined ({count}/{self.config.min_players}+).",
        ))
        return room

    async def close_room(self, *, room_id: str, reason: str) -> None:
        from imposter import db as _db

        await _db.set_room_status(self.conn, room_id, "closed")
        await self.emit(BroadcastRoomClosed(room_id=room_id, text=reason))
