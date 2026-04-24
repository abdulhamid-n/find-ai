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


class AnswerTooLong(GameError):
    pass


class AlreadySubmitted(GameError):
    pass


class NotInGame(GameError):
    pass


class WrongPhase(GameError):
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

    async def begin_game(self, *, room_id: str, requester_user_id: int):
        from imposter import db as _db
        from imposter.content import names as _names
        from imposter.content import persona as _persona
        from imposter.content import questions as _questions

        room = await _db.get_room(self.conn, room_id)
        if room is None:
            raise UnknownRoom(room_id)
        if room.host_user_id != requester_user_id:
            raise NotHost(room_id)
        if room.status != "open":
            raise RoomNotOpen(room_id)

        players = await _db.get_players(self.conn, room_id)
        if len(players) < self.config.min_players:
            raise NotEnoughPlayers(len(players))

        now = self._now()
        n_slots = len(players) + 1  # + AI
        picked_names = _names.pick(n_slots, rng=self.rng)
        # Shuffle player ordering so humans can't infer each other's slot index.
        shuffled_players = list(players)
        self.rng.shuffle(shuffled_players)
        ai_slot = self.rng.randrange(n_slots)

        slot_rows: list[tuple[int, Optional[int], str]] = []
        human_cursor = 0
        for i in range(n_slots):
            if i == ai_slot:
                slot_rows.append((i, None, picked_names[i]))
            else:
                slot_rows.append((i, shuffled_players[human_cursor].user_id, picked_names[i]))
                human_cursor += 1

        qs = _questions.pick(
            _questions.load_default(),
            self.config.rounds_per_game,
            exclude=[],
            rng=self.rng,
        )

        await _db.set_room_status(self.conn, room_id, "playing")
        game_id = await _db.insert_game(
            self.conn,
            room_id=room_id,
            ai_slot=ai_slot,
            current_phase=Phase.ANSWERING.value,
            now=now,
        )
        await _db.insert_slots(self.conn, game_id=game_id, slots=slot_rows)
        await _db.insert_rounds(self.conn, game_id=game_id, questions=qs, now=now)

        # Store per-game persona in memory only (small state, fine to lose on restart).
        if not hasattr(self, "_persona_by_game"):
            self._persona_by_game: dict[int, str] = {}
        self._persona_by_game[game_id] = _persona.pick(rng=self.rng)

        # Emit BroadcastLobby + AskPlayer to each human.
        await self.emit(BroadcastLobby(
            room_id=room_id,
            text=f"Game started. {n_slots} players (including the AI). Round 1 coming up...",
        ))
        await self._ask_humans_for_answer(game_id=game_id, round_number=1)
        # Schedule answer-window timer.
        self._schedule_phase_timer(game_id=game_id, seconds=self.config.answer_window_s)
        return await _db.get_game(self.conn, game_id)

    async def _ask_humans_for_answer(self, *, game_id: int, round_number: int):
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        rounds = await _db.get_rounds(self.conn, game_id)
        q = next(r.question for r in rounds if r.round_number == round_number)
        slots = await _db.get_slots(self.conn, game_id)
        for s in slots:
            if s.user_id is None or s.kicked:
                continue
            await self.emit(AskPlayer(
                room_id=g.room_id,
                user_id=s.user_id,
                text=(
                    f"Round {round_number} — Question:\n\n{q}\n\n"
                    f"Reply here with your answer. {self.config.answer_window_s}s."
                ),
            ))

    def _schedule_phase_timer(self, *, game_id: int, seconds: int):
        # Full timer logic lives in Task 11. Stub here returns immediately
        # when seconds == 0 (unit-test mode).
        if seconds <= 0:
            return
        # Real scheduling is added in Task 11.

    async def submit_answer(self, *, game_id: int, user_id: int, text: str) -> None:
        from imposter import db as _db

        if len(text) > self.config.char_cap:
            raise AnswerTooLong(len(text))
        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            raise WrongPhase("game not in progress")
        if g.current_phase != Phase.ANSWERING.value:
            raise WrongPhase(g.current_phase)
        slots = await _db.get_slots(self.conn, game_id)
        mine = next((s for s in slots if s.user_id == user_id), None)
        if mine is None:
            raise NotInGame(user_id)
        if mine.kicked:
            raise NotInGame("kicked")
        # Already submitted?
        existing = await _db.get_answers_for_round(self.conn, game_id, g.current_round)
        if any(a.slot_index == mine.slot_index for a in existing):
            raise AlreadySubmitted(mine.slot_index)

        await _db.insert_answer(
            self.conn,
            game_id=game_id,
            round_number=g.current_round,
            slot_index=mine.slot_index,
            body=text,
            is_ai=False,
            now=self._now(),
        )

        # Have all active humans submitted?
        active_human_slots = [s for s in slots if s.user_id is not None and not s.kicked]
        submitted_slots = {
            a.slot_index
            for a in await _db.get_answers_for_round(self.conn, game_id, g.current_round)
            if not a.is_ai
        }
        if submitted_slots >= {s.slot_index for s in active_human_slots}:
            await self._close_answer_window(game_id=game_id)

    async def _close_answer_window(self, *, game_id: int) -> None:
        """Called when all active humans submitted, or when the 45s timer expires.

        Generates the AI answer (if not already), then transitions to REVEAL.
        """
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        rnd = g.current_round
        # Cancel any pending timer for this game.
        self._cancel_timer(room_id=g.room_id)

        # If AI has not yet answered for this round, generate.
        existing = await _db.get_answers_for_round(self.conn, game_id, rnd)
        if not any(a.is_ai for a in existing):
            await self._generate_ai_answer(game_id=game_id, round_number=rnd)

        await self._reveal_round(game_id=game_id, round_number=rnd)

    async def _generate_ai_answer(self, *, game_id: int, round_number: int) -> None:
        from imposter import db as _db
        from imposter import ai as _ai

        rounds = await _db.get_rounds(self.conn, game_id)
        q = next(r.question for r in rounds if r.round_number == round_number)

        # Build style corpus across rounds 1..round_number (only human answers).
        all_ans = await _db.get_all_answers_for_game(self.conn, game_id)
        style_corpus: dict[int, list[str]] = {}
        for a in all_ans:
            if a.is_ai:
                continue
            if a.round_number > round_number:
                continue
            style_corpus.setdefault(a.round_number, []).append(a.body)

        persona = self._persona_by_game.get(game_id, "You are a casual chatter.")
        prompt = _ai.build_prompt(persona=persona, question=q, style_corpus=style_corpus)

        try:
            body = await _ai.with_retries(
                lambda: self.llm.generate_answer(prompt),
                max_attempts=3,
                base_delay=2.0,
            )
        except Exception as exc:
            await self._abort_game(game_id=game_id, reason=f"AI unavailable: {exc!r}")
            return

        body = (body or "").strip()
        if len(body) > self.config.char_cap:
            body = body[: self.config.char_cap]

        g = await _db.get_game(self.conn, game_id)
        await _db.insert_answer(
            self.conn,
            game_id=game_id,
            round_number=round_number,
            slot_index=g.ai_slot,
            body=body,
            is_ai=True,
            now=self._now(),
        )

    async def _abort_game(self, *, game_id: int, reason: str) -> None:
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        now = self._now()
        await _db.set_game_status(self.conn, game_id, "abandoned", now)
        await _db.set_room_status(self.conn, g.room_id, "open")
        await self.emit(AbortGame(room_id=g.room_id, reason=reason))

    async def _reveal_round(self, *, game_id: int, round_number: int) -> None:
        """Stub. Full implementation in Task 11 (phase transitions)."""
        # Intentionally minimal here so Task 10's tests can pass. Task 11
        # replaces this body with the real REVEAL → DISCUSSING transition.
        pass

    def _cancel_timer(self, *, room_id: str) -> None:
        t = self._timers.pop(room_id, None)
        if t is not None and not t.done():
            t.cancel()
