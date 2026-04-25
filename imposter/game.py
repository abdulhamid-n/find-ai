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
    """Announce lobby state (join/leave/start) to every participant.

    `buttons` (flat list, one button per row) for simple cases.
    `button_rows` (list of rows of buttons) when you need multi-button rows
    — e.g. the rounds-picker row. If both are set, button_rows wins.
    """
    room_id: str
    text: str
    buttons: Optional[list[tuple[str, str]]] = None
    button_rows: Optional[list[list[tuple[str, str]]]] = None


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
    """Solo-mode anonymous relay: rebroadcast a player message to all.

    `sender_user_id` is the original author — excluded from the broadcast
    so they don't see their own message echoed back to them.
    """
    room_id: str
    text: str  # already prefixed "Anonymous: ..."
    sender_user_id: Optional[int] = None


@dataclass(frozen=True)
class BroadcastFinal:
    """End-of-game reveal + leaderboard."""
    room_id: str
    ai_fake_name: str
    correct_voter_names: list[str]
    wrong_voter_names: list[str]
    leaderboard_lines: list[str]  # pre-rendered
    buttons: Optional[list[tuple[str, str]]] = None  # Play again / End room


@dataclass(frozen=True)
class BroadcastRoomClosed:
    room_id: str
    text: str
    buttons: Optional[list[tuple[str, str]]] = None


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
    # Tiered idle thresholds for OPEN (not-yet-started) rooms. Bigger lobbies
    # get more patience because the host is presumably actively recruiting and
    # players are presumably actively waiting. The picker is _lobby_idle_timeout_for.
    lobby_idle_timeout_s: int = 10 * 60       # 1 player (host alone) → 10 min
    lobby_idle_timeout_medium_s: int = 30 * 60  # 2–3 players → 30 min
    lobby_idle_timeout_large_s: int = 60 * 60   # 4+ players → 1 hour
    # How often the watchdog scans for stale open rooms.
    idle_watchdog_interval_s: int = 60
    min_players: int = 4
    max_players: int = 12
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


class AlreadyVoted(GameError):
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
        # Build the lobby card that ships with the room. Rounds + theme
        # pickers are included so the host can adjust before /start_game.
        from imposter.content import questions as _questions

        round_presets = (3, 5, 7, 10)
        rounds_row = [
            (
                f"{'✅ ' if r == room.rounds_per_game else ''}{r} rd",
                f"lobby:rounds:{room_id}:{r}",
            )
            for r in round_presets
        ]
        themes = _questions.load_themes()
        theme_buttons = [
            (
                f"{'✅ ' if tid == room.theme else ''}{t['name']}",
                f"lobby:theme:{room_id}:{tid}",
            )
            for tid, t in themes.items()
        ]
        # Chunk into rows of 4 for screen-fit on phones.
        theme_rows = [theme_buttons[i:i + 4] for i in range(0, len(theme_buttons), 4)]
        active_theme_name = themes.get(room.theme, themes[_questions.DEFAULT_THEME])["name"]
        await self.emit(BroadcastLobby(
            room_id=room_id,
            text=(
                f"Room created. Share this link to invite players:\n"
                f"t.me/YOUR_BOT?start={invite_token}\n\n"
                f"Minimum {self.config.min_players} players. "
                f"Rounds: {room.rounds_per_game}. Theme: {active_theme_name}."
            ),
            button_rows=[
                [("▶️ Start game", f"lobby:start:{room_id}")],
                rounds_row,
                *theme_rows,
                [("✖️ End room", f"lobby:end:{room_id}")],
            ],
        ))
        return room

    async def join_room_by_token(
        self, *, invite_token: str, user_id: int, display_name: str
    ):
        from imposter import db as _db

        room = await _db.get_room_by_token(self.conn, invite_token)
        if room is None:
            raise UnknownRoom(invite_token)
        if room.status != "open":
            # Reject closed AND playing rooms — joining mid-game would
            # add a player who has no slot.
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

    def start_idle_watchdog(self) -> None:
        """Spawn a background task that auto-closes idle 'open' rooms.

        Runs once at bot startup. The task sleeps for `idle_watchdog_interval_s`
        between scans. Tests skip this by not calling it.
        """
        if getattr(self, "_idle_watchdog_task", None) is not None:
            return
        self._idle_watchdog_task = asyncio.create_task(self._idle_watchdog_loop())

    async def _idle_watchdog_loop(self) -> None:
        import logging
        logger = logging.getLogger(__name__)
        while True:
            try:
                await asyncio.sleep(self.config.idle_watchdog_interval_s)
            except asyncio.CancelledError:
                return
            try:
                await self._close_idle_rooms()
            except Exception as exc:  # noqa: BLE001
                logger.warning("idle watchdog scan failed: %r", exc)

    def _lobby_idle_timeout_for(self, player_count: int) -> int:
        """Idle threshold (seconds) for a lobby of `player_count` players."""
        if player_count >= 4:
            return self.config.lobby_idle_timeout_large_s
        if player_count >= 2:
            return self.config.lobby_idle_timeout_medium_s
        return self.config.lobby_idle_timeout_s

    async def _close_idle_rooms(self) -> None:
        from imposter import db as _db

        now = self._now()
        rooms = await _db.list_open_rooms(self.conn)
        for room in rooms:
            n = await _db.count_players_in_room(self.conn, room.id)
            timeout = self._lobby_idle_timeout_for(n)
            if (now - room.last_activity_at) >= timeout:
                mins = timeout // 60
                await self.close_room(
                    room_id=room.id,
                    reason=f"Closed automatically after {mins} min of inactivity.",
                )

    async def close_room(self, *, room_id: str, reason: str) -> None:
        from imposter import db as _db

        # Stop any timer that would advance an active phase. Without this,
        # a host /endgame mid-round still produces reveals/votes/finals
        # from already-scheduled tasks.
        self._cancel_timer(room_id=room_id)
        # Abandon the active game (if any) so phase-transition methods that
        # do check game.status will short-circuit and not re-open the room.
        active = await _db.get_active_game_for_room(self.conn, room_id)
        if active is not None:
            await _db.set_game_status(self.conn, active.id, "abandoned", self._now())
        await _db.set_room_status(self.conn, room_id, "closed")
        await self.emit(BroadcastRoomClosed(
            room_id=room_id,
            text=reason,
            buttons=[
                ("🎮 New Game", "menu:newgame"),
                ("📖 How to Play", "menu:tutorial:0"),
            ],
        ))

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

        # Pull rounds_per_game from the room (configurable per-room before
        # /start_game) and clamp to a sane bound.
        rounds = max(1, min(20, room.rounds_per_game))
        # Pull questions from the room's chosen theme. Exclude questions used
        # in the recent games of THIS room so back-to-back games don't repeat.
        # Fall back to the full theme if the room has burned through it.
        bank = _questions.theme_questions(room.theme)
        recently_used = await _db.get_questions_used_in_room(
            self.conn, room_id, last_n_games=8,
        )
        try:
            qs = _questions.pick(
                bank, rounds, exclude=recently_used, rng=self.rng,
            )
        except ValueError:
            qs = _questions.pick(bank, rounds, exclude=[], rng=self.rng)

        await _db.set_room_status(self.conn, room_id, "playing")
        game_id = await _db.insert_game(
            self.conn,
            room_id=room_id,
            ai_slot=ai_slot,
            current_phase=Phase.ANSWERING.value,
            rounds_per_game=rounds,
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
            if s.user_id is None:
                continue  # AI slot
            await self.emit(AskPlayer(
                room_id=g.room_id,
                user_id=s.user_id,
                text=(
                    f"Round {round_number} of {g.rounds_per_game} — Question:\n\n{q}\n\n"
                    f"Reply here with your answer."
                ),
            ))

    def _schedule_phase_timer(self, *, game_id: int, seconds: int) -> None:
        """Schedule the next phase-boundary transition for this game.

        Caller must have ALREADY updated game.current_phase and
        phase_started_at to reflect the phase we're entering.
        """
        if seconds <= 0:
            return

        async def _run():
            # One sync DB lookup at task start so we know the room_id for
            # registration. If the game vanished, bail.
            from imposter import db as _db

            g = await _db.get_game(self.conn, game_id)
            if g is None:
                return
            room_id = g.room_id
            # Register self so _cancel_timer can find us.
            self._timers[room_id] = asyncio.current_task()
            try:
                await asyncio.sleep(seconds)
            except asyncio.CancelledError:
                return
            finally:
                # Remove ourselves BEFORE firing so downstream cancellation
                # can't kill the running timeout handler.
                self._timers.pop(room_id, None)
            try:
                await self._on_phase_timeout(game_id=game_id)
            except Exception as exc:
                import logging
                logging.getLogger(__name__).exception(
                    "phase timeout for game %d failed: %r", game_id, exc
                )

        asyncio.create_task(_run())

    async def _on_phase_timeout(self, *, game_id: int) -> None:
        """The timer for game's current phase expired — advance."""
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            return
        # Remove ourselves from _timers before calling any method that might
        # invoke _cancel_timer — otherwise _cancel_timer would cancel the
        # currently-running task (this one), injecting CancelledError at the
        # next await point and silently aborting the transition.
        self._timers.pop(g.room_id, None)
        phase = Phase(g.current_phase)
        if phase is Phase.ANSWERING:
            # We DO NOT kick non-responders any more. A player who misses
            # round N can still play rounds N+1, N+2, ... — their slot just
            # has no answer for this round and is excluded from this round's
            # reveal. Permanent kicks were too aggressive in big lobbies and
            # produced "I never see the questions" complaints.
            await self._close_answer_window(game_id=game_id)
        elif phase is Phase.DISCUSSING:
            await self._end_discussion(game_id=game_id)
        elif phase is Phase.VOTING:
            await self._close_voting(game_id=game_id)
        elif phase is Phase.REVEAL:
            # REVEAL is normally transient — set briefly inside _reveal_round
            # before flipping to DISCUSSING. If a crash caught the game between
            # those two writes, resume_in_progress_games lands us here.
            # Re-emit the discussion-open event and schedule the discussion
            # timer so the game can advance.
            await self._enter_discussion(game_id=game_id, round_number=g.current_round)
        else:
            pass  # Other phases don't use this timer.

    async def _kick_nonresponders(self, *, game_id: int, round_number: int) -> None:
        from imposter import db as _db

        slots = await _db.get_slots(self.conn, game_id)
        answered = {
            a.slot_index
            for a in await _db.get_answers_for_round(self.conn, game_id, round_number)
        }
        for s in slots:
            if s.user_id is None or s.kicked:
                continue
            if s.slot_index not in answered:
                await _db.mark_slot_kicked(self.conn, game_id, s.slot_index)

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

        # AI generation may have aborted the game (LLM unavailable). Don't
        # reveal answers in that case — the abort broadcast already went out.
        g_after = await _db.get_game(self.conn, game_id)
        if g_after is None or g_after.status != "in_progress":
            return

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
        prompt = _ai.build_prompt(
            persona=persona, question=q, style_corpus=style_corpus, rng=self.rng,
        )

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
        """Transition ANSWERING → REVEAL → DISCUSSING for round_number."""
        from imposter import db as _db

        now = self._now()
        await _db.mark_round_revealed(self.conn, game_id, round_number, now)
        # Move to REVEAL.
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.REVEAL.value,
            round_number=round_number, phase_started_at=now,
        )
        g = await _db.get_game(self.conn, game_id)
        slots = await _db.get_slots(self.conn, game_id)
        answers = await _db.get_answers_for_round(self.conn, game_id, round_number)

        slot_by_index = {s.slot_index: s for s in slots}
        shown: list[tuple[int, str, str]] = [
            (a.slot_index, slot_by_index[a.slot_index].fake_name, a.body)
            for a in answers
        ]

        self.rng.shuffle(shown)
        await self.emit(BroadcastReveal(
            room_id=g.room_id,
            round_number=round_number,
            answers=[(name, body) for _i, name, body in shown],
        ))

        # Move to DISCUSSING immediately.
        await self._enter_discussion(game_id=game_id, round_number=round_number)

    async def _enter_discussion(self, *, game_id: int, round_number: int) -> None:
        """Transition into DISCUSSING for round_number. Idempotent — also
        used by crash recovery when a game restarts mid-REVEAL."""
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            return
        now = self._now()
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.DISCUSSING.value,
            round_number=round_number, phase_started_at=now,
        )
        await self.emit(BroadcastDiscussionOpen(
            room_id=g.room_id,
            round_number=round_number,
            duration_s=self.config.discussion_s,
        ))
        self._schedule_phase_timer(game_id=game_id, seconds=self.config.discussion_s)

    async def _end_discussion(self, *, game_id: int) -> None:
        # Per-round voting: every round ends with a vote, regardless of which
        # round we're on. The "advance to next round vs final reveal" logic
        # moves to _close_voting.
        await self._begin_voting(game_id=game_id)

    async def _begin_voting(self, *, game_id: int) -> None:
        from imposter import db as _db

        g_pre = await _db.get_game(self.conn, game_id)
        if g_pre is None or g_pre.status != "in_progress":
            return
        round_number = g_pre.current_round
        now = self._now()
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.VOTING.value,
            round_number=round_number, phase_started_at=now,
        )
        g = await _db.get_game(self.conn, game_id)
        slots = await _db.get_slots(self.conn, game_id)
        # Show all rounds revealed so far (1..current_round) — gives players
        # a growing data set to vote on each round.
        all_answers = await _db.get_all_answers_for_game(self.conn, game_id)
        relevant = [a for a in all_answers if a.round_number <= round_number]

        slot_names = {s.slot_index: s.fake_name for s in slots}
        by_slot: dict[int, list[str]] = {}
        for a in relevant:
            by_slot.setdefault(a.slot_index, []).append(
                f"  R{a.round_number}: {a.body}"
            )
        summary_blocks: list[str] = []
        for idx in sorted(by_slot):
            summary_blocks.append(f"{slot_names[idx]}:\n" + "\n".join(by_slot[idx]))
        summary = "\n\n".join(summary_blocks)

        # Buttons: one per slot that has at least one answer revealed so far.
        # Slots with zero answers are obviously not the AI (AI always answers),
        # so excluding them from the ballot is also fair to voters and avoids
        # a long list of irrelevant options in big lobbies.
        answered_slot_indices = {a.slot_index for a in relevant}
        buttons_base: list[tuple[str, str]] = [
            (s.fake_name, f"vote:{game_id}:{s.slot_index}")
            for s in slots
            if s.slot_index in answered_slot_indices
        ]
        round_label = (
            f"Round {round_number} vote"
            if round_number < g.rounds_per_game
            else f"Final round ({round_number}) vote"
        )
        for s in slots:
            if s.user_id is None or s.kicked:
                continue
            my_buttons = [b for b in buttons_base if not b[1].endswith(f":{s.slot_index}")]
            await self.emit(AskPlayer(
                room_id=g.room_id,
                user_id=s.user_id,
                text=(
                    f"{round_label} — who's the AI?\n\n"
                    f"{summary}"
                ),
                buttons=my_buttons,
            ))
        self._schedule_phase_timer(game_id=game_id, seconds=self.config.vote_window_s)

    async def submit_vote(self, *, game_id: int, voter_user_id: int, target_slot: int) -> None:
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            raise WrongPhase("game not in progress")
        if g.current_phase != Phase.VOTING.value:
            raise WrongPhase(g.current_phase)
        slots = await _db.get_slots(self.conn, game_id)
        mine = next((s for s in slots if s.user_id == voter_user_id), None)
        if mine is None:
            raise NotInGame(voter_user_id)

        target = next((s for s in slots if s.slot_index == target_slot), None)
        if target is None or target.slot_index == mine.slot_index:
            raise GameError("invalid target")

        # Already voted IN THIS ROUND?
        existing = await _db.get_votes_for_round(self.conn, game_id, g.current_round)
        if any(v.voter_user_id == voter_user_id for v in existing):
            raise AlreadyVoted(voter_user_id)

        correct = target_slot == g.ai_slot
        await _db.insert_vote(
            self.conn,
            game_id=game_id,
            voter_user_id=voter_user_id,
            round_number=g.current_round,
            target_slot=target_slot,
            now=self._now(),
            correct=correct,
        )

        # All active humans voted in this round?
        human_slots = [s.user_id for s in slots if s.user_id is not None]
        voters_this_round = {
            v.voter_user_id
            for v in await _db.get_votes_for_round(self.conn, game_id, g.current_round)
        }
        if voters_this_round >= set(human_slots):
            await self._close_voting(game_id=game_id)

    async def _close_voting(self, *, game_id: int) -> None:
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            return
        self._cancel_timer(room_id=g.room_id)

        if g.current_round < g.rounds_per_game:
            # More rounds to play — advance to the next round's ANSWERING.
            now = self._now()
            next_round = g.current_round + 1
            await _db.update_game_phase(
                self.conn, game_id=game_id, phase=Phase.ANSWERING.value,
                round_number=next_round, phase_started_at=now,
            )
            await self._ask_humans_for_answer(game_id=game_id, round_number=next_round)
            self._schedule_phase_timer(
                game_id=game_id, seconds=self.config.answer_window_s
            )
        else:
            # Last round's vote is in — settle and final reveal.
            await self._final_reveal(game_id=game_id)

    async def _final_reveal(self, *, game_id: int) -> None:
        from imposter import db as _db
        from imposter import scoring as _scoring

        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            return
        settlement = await _scoring.settle_game(self.conn, game_id=game_id)

        await self.emit(BroadcastFinal(
            room_id=g.room_id,
            ai_fake_name=settlement.ai_fake_name,
            correct_voter_names=settlement.correct_voter_names,
            wrong_voter_names=settlement.wrong_voter_names,
            leaderboard_lines=settlement.leaderboard_lines,
            buttons=[
                ("🔁 Play again", f"final:replay:{g.room_id}"),
                ("🏁 End room", f"final:end:{g.room_id}"),
            ],
        ))

        now = self._now()
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.GAME_OVER.value,
            round_number=g.current_round, phase_started_at=now,
        )
        await _db.set_game_status(self.conn, game_id, "completed", now)
        await _db.set_room_status(self.conn, g.room_id, "open")

    def _cancel_timer(self, *, room_id: str) -> None:
        t = self._timers.pop(room_id, None)
        if t is not None and not t.done():
            t.cancel()

    async def resume_in_progress_games(self) -> None:
        """Called once at bot startup. Resumes timer-driven phases or aborts
        games caught mid-AI-generation."""
        from imposter import db as _db

        games = await _db.get_in_progress_games(self.conn)
        now = self._now()
        for g in games:
            phase = Phase(g.current_phase)
            elapsed = max(0, now - g.phase_started_at)
            if phase is Phase.ANSWERING:
                remaining = self.config.answer_window_s - elapsed
            elif phase is Phase.DISCUSSING:
                remaining = self.config.discussion_s - elapsed
            elif phase is Phase.VOTING:
                remaining = self.config.vote_window_s - elapsed
            elif phase is Phase.REVEAL:
                remaining = 0  # should always advance immediately
            else:
                # GAME_OVER / LOBBY never enter here (different status).
                continue

            # If the phase is WAY past its deadline (more than the full window
            # in the past), we assume the bot crashed during the transition
            # itself (most likely mid-AI-generation) — abandon.
            window = {
                Phase.ANSWERING: self.config.answer_window_s,
                Phase.DISCUSSING: self.config.discussion_s,
                Phase.VOTING: self.config.vote_window_s,
                Phase.REVEAL: 15,
            }[phase]
            if elapsed > 2 * window + 30:
                await self._abort_game(
                    game_id=g.id,
                    reason="Bot was restarted mid-round. Game abandoned.",
                )
                continue

            if remaining <= 0:
                # Deadline already passed — fire transition now.
                await self._on_phase_timeout(game_id=g.id)
            else:
                self._schedule_phase_timer(game_id=g.id, seconds=remaining)
