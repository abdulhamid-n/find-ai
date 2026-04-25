"""Telegram → GameEngine adapter. NO game logic lives here.

Two responsibilities:
  1. Parse incoming Telegram updates, invoke engine methods.
  2. Translate engine-emitted Events into outgoing Telegram API calls
     (see build_event_sink — finished in Task 16).
"""
from __future__ import annotations

import logging
from typing import Any

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from imposter import game as _game
from imposter.config import Settings

log = logging.getLogger("imposter.handlers")


def _chat_is_group(update: Update) -> bool:
    return update.effective_chat.type in ("group", "supergroup")


# ---------- /newgame ----------

async def cmd_newgame(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    chat = update.effective_chat
    try:
        mode = "group" if _chat_is_group(update) else "solo"
        await eng.create_room(
            host_user_id=user.id,
            mode=mode,
            host_display_name=user.first_name or f"user{user.id}",
            group_chat_id=chat.id if mode == "group" else None,
        )
        # BroadcastLobby is emitted by the engine → event sink posts the message.
    except _game.AlreadyInRoom as exc:
        await update.effective_message.reply_text(
            f"You're already in an open room ({exc}). Finish or /endgame first."
        )


# ---------- /start (deep link) ----------

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    settings: Settings = ctx.application.bot_data["settings"]
    user = update.effective_user
    args = ctx.args or []
    if not args:
        # If the user already has an active room, re-show the lobby card
        # (with the invite link) instead of the boilerplate menu — otherwise
        # the link gets buried in chat history and they have no way back.
        from imposter import db as _db

        room_id = await _db.find_open_room_for_user(eng.conn, user.id)
        if room_id is not None:
            text, kb = await _build_lobby_card(eng, settings, room_id, user.id)
            await update.effective_message.reply_text(text, reply_markup=kb)
            return
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🎮 New Game", callback_data="menu:newgame")],
            [InlineKeyboardButton("📖 How to Play", callback_data="menu:tutorial:0")],
        ])
        await update.effective_message.reply_text(
            "Hi! I'm Find AI Bot — a multiplayer Turing-test party game.\n\n"
            "Tap below to create a room, or learn how to play first.",
            reply_markup=kb,
        )
        return
    token = args[0]
    try:
        await eng.join_room_by_token(
            invite_token=token,
            user_id=user.id,
            display_name=user.first_name or f"user{user.id}",
        )
    except _game.UnknownRoom:
        await update.effective_message.reply_text("That invite link is invalid.")
    except _game.RoomNotOpen:
        await update.effective_message.reply_text("That game is already closed.")
    except _game.RoomFull:
        await update.effective_message.reply_text("That game is full.")
    except _game.AlreadyInRoom as exc:
        await update.effective_message.reply_text(
            f"You're already in another open room ({exc}). Leave it first."
        )


# ---------- /start_game ----------

async def cmd_start_game(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    # Find the user's open room.
    from imposter import db as _db

    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        await update.effective_message.reply_text(
            "You're not in a room. Send /newgame first."
        )
        return
    try:
        await eng.begin_game(room_id=room_id, requester_user_id=user.id)
    except _game.NotHost:
        await update.effective_message.reply_text("Only the host can start the game.")
    except _game.RoomNotOpen:
        await update.effective_message.reply_text("This room is already playing or closed.")
    except _game.NotEnoughPlayers as exc:
        await update.effective_message.reply_text(
            f"Need at least {eng.config.min_players} players (have {exc})."
        )


# ---------- /endgame ----------

async def cmd_endgame(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    from imposter import db as _db

    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        await update.effective_message.reply_text("You're not in a room.")
        return
    room = await _db.get_room(eng.conn, room_id)
    if room.host_user_id != user.id:
        await update.effective_message.reply_text("Only the host can end the room.")
        return
    await eng.close_room(room_id=room_id, reason="Host ended the room.")


# ---------- /leaderboard ----------

async def cmd_leaderboard(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    from imposter import db as _db
    from imposter import scoring as _scoring

    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        await update.effective_message.reply_text("Join or create a room first.")
        return
    lines = await _scoring.render_leaderboard(eng.conn, room_id=room_id)
    if not lines:
        await update.effective_message.reply_text("No games played yet.")
    else:
        await update.effective_message.reply_text("Leaderboard:\n" + "\n".join(lines))


# ---------- DM text ----------

async def dm_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle a plain text DM based on the sender's current game phase."""
    from imposter import db as _db

    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    text = (update.effective_message.text or "").strip()
    if not text:
        return

    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        return  # No active room — silently ignore.

    g = await _db.get_active_game_for_room(eng.conn, room_id)
    if g is None:
        return  # Room exists but game not started — ignore.

    phase = _game.Phase(g.current_phase)
    if phase is _game.Phase.ANSWERING:
        try:
            await eng.submit_answer(game_id=g.id, user_id=user.id, text=text)
        except _game.AnswerTooLong:
            await update.effective_message.reply_text(
                f"Too long (cap: {eng.config.char_cap} chars). Please shorten."
            )
        except _game.AlreadySubmitted:
            await update.effective_message.reply_text("Already got your answer this round.")
        except _game.NotInGame:
            pass  # user isn't a slot — ignore.
        except _game.WrongPhase:
            pass
    elif phase is _game.Phase.DISCUSSING:
        # Rebroadcast anonymously (solo mode only; in group mode players talk
        # in the group naturally and we don't need to rebroadcast).
        room = await _db.get_room(eng.conn, room_id)
        if room.mode == "solo":
            await eng.emit(_game.BroadcastDiscussionMessage(
                room_id=room_id,
                text=f"Anonymous: {text}",
                sender_user_id=user.id,
            ))
    else:
        # REVEAL, VOTING, FINAL_REVEAL, GAME_OVER — ignore free text.
        pass


# ---------- Tutorial slides ----------
# Captions per slide (1-indexed to match assets/tutorial/0N.png filenames).
# Telegram caption cap is 1024 chars — keep these short.
TUTORIAL_SLIDES: list[str] = [
    # 1 — intro
    "Find AI Bot is a multiplayer Turing-test party game.\n\n"
    "Each game, one of the players is secretly an AI trying to blend in. "
    "Your job: read everyone's writing and find it.",
    # 2 — two ways to start
    "Two ways to play:\n\n"
    "• Add the bot to any Telegram group and send /newgame in the group — "
    "everyone in the group can join.\n\n"
    "• Or just DM me /newgame and share the invite link with friends, no "
    "group needed.",
    # 3 — lobby
    "Once the room is open, friends join with the invite link or /join.\n\n"
    "You need at least 4 players. The host taps Start when the lobby is full.",
    # 4 — answer
    "Each round, I send the same question to everyone privately. You have 45 "
    "seconds to answer.\n\n"
    "The AI is one of the players too — it sees the same question and writes "
    "its own answer alongside yours.",
    # 5 — reveal & discuss
    "When the round ends, all answers are revealed under random fake names — "
    "nobody knows who wrote what.\n\n"
    "Then there's a 45-second discussion phase. In a group, just talk. In "
    "DM-only games, anything you send to me is rebroadcast anonymously to "
    "the others.",
    # 6 — vote & score
    "After 3 rounds, everyone votes. Tap the fake name you think is the AI.\n\n"
    "Right vote → +1 point. Run as many games as you want; the leaderboard "
    "tracks who's the best AI-spotter in your room.",
]


def _tutorial_keyboard(idx: int) -> InlineKeyboardMarkup:
    """Buttons for slide `idx` (0-based)."""
    last = len(TUTORIAL_SLIDES) - 1
    row: list[InlineKeyboardButton] = []
    if idx > 0:
        row.append(InlineKeyboardButton("◀️ Back", callback_data=f"menu:tutorial:{idx - 1}"))
    if idx < last:
        row.append(InlineKeyboardButton("Next ▶️", callback_data=f"menu:tutorial:{idx + 1}"))
    else:
        row.append(InlineKeyboardButton("✅ Done", callback_data="menu:tutorial_done"))
    return InlineKeyboardMarkup([row])


def _tutorial_slide_path(idx: int) -> str:
    from pathlib import Path

    return str(Path(__file__).resolve().parents[1] / "assets" / "tutorial" / f"{idx + 1:02d}.png")


# ---------- Helpers ----------

_ROUND_PRESETS = (3, 5, 7, 10)


async def _build_lobby_card(eng, settings, room_id: str, viewer_user_id: int):
    """Build (text, InlineKeyboardMarkup) describing the user's current room.

    Includes the invite link, current round count, theme, and host-only
    Start/End + rounds-picker + theme-picker. Non-hosts see Leave instead.
    """
    from imposter import db as _db
    from imposter.content import questions as _questions

    room = await _db.get_room(eng.conn, room_id)
    players = await _db.get_players(eng.conn, room_id)
    n = len(players)
    is_host = room.host_user_id == viewer_user_id
    themes = _questions.load_themes()
    theme_name = themes.get(room.theme, themes[_questions.DEFAULT_THEME])["name"]
    text = (
        f"You're in room {room.id} ({n}/{eng.config.min_players}+ players).\n"
        f"Rounds per game: {room.rounds_per_game}\n"
        f"Theme: {theme_name}\n\n"
        f"Invite link:\nt.me/{settings.bot_username}?start={room.invite_token}\n\n"
        f"{'Tap Start when ready.' if is_host else 'Waiting for the host to start the game.'}"
    )
    rows = []
    if is_host:
        rows.append([InlineKeyboardButton("▶️ Start game", callback_data=f"lobby:start:{room_id}")])
        rows.append([
            InlineKeyboardButton(
                f"{'✅ ' if r == room.rounds_per_game else ''}{r} rd",
                callback_data=f"lobby:rounds:{room_id}:{r}",
            )
            for r in _ROUND_PRESETS
        ])
        # Chunk theme buttons into rows of 4 for screen-fit.
        theme_buttons = [
            InlineKeyboardButton(
                f"{'✅ ' if tid == room.theme else ''}{t['name']}",
                callback_data=f"lobby:theme:{room_id}:{tid}",
            )
            for tid, t in themes.items()
        ]
        for i in range(0, len(theme_buttons), 4):
            rows.append(theme_buttons[i:i + 4])
        rows.append([InlineKeyboardButton("✖️ End room", callback_data=f"lobby:end:{room_id}")])
    else:
        rows.append([InlineKeyboardButton("✖️ Leave room", callback_data=f"lobby:leave:{room_id}")])
    return text, InlineKeyboardMarkup(rows)


async def _edit_text_or_caption(q, *, text: str, reply_markup=None) -> None:
    """Edit a callback's source message in place. Detects whether the source
    was a text or photo message — Telegram's API splits these (edit_message_text
    rejects photo messages with BadRequest, edit_message_caption rejects text)."""
    msg = q.message
    is_media = bool(msg and (msg.photo or msg.video or msg.animation or msg.document))
    try:
        if is_media:
            await q.edit_message_caption(caption=text, reply_markup=reply_markup)
        else:
            await q.edit_message_text(text=text, reply_markup=reply_markup)
    except Exception as exc:  # noqa: BLE001
        log.warning("edit failed (%s), falling back to markup-only: %r",
                    "caption" if is_media else "text", exc)
        try:
            await q.edit_message_reply_markup(reply_markup=reply_markup)
        except Exception as exc2:  # noqa: BLE001
            log.warning("markup edit also failed: %r", exc2)


# ---------- Menu callback ----------

async def menu_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles menu:newgame, menu:tutorial:N, menu:tutorial_done."""
    from telegram import InputMediaPhoto

    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    q = update.callback_query
    await q.answer()
    data = q.data or ""

    if data == "menu:newgame":
        replay_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📖 Replay tutorial", callback_data="menu:tutorial:0")],
        ])
        try:
            await eng.create_room(
                host_user_id=q.from_user.id,
                mode="solo",
                host_display_name=q.from_user.first_name or f"user{q.from_user.id}",
                group_chat_id=None,
            )
            # Engine emits BroadcastLobby (sent as a separate message by sink).
            await _edit_text_or_caption(
                q,
                text="Room created! Check the lobby below.",
                reply_markup=replay_kb,
            )
        except _game.AlreadyInRoom as exc:
            # Don't just leave them stranded with an error — show the
            # existing lobby card with the invite link so they can share.
            settings: Settings = ctx.application.bot_data["settings"]
            text, kb = await _build_lobby_card(eng, settings, str(exc), q.from_user.id)
            text = f"You're already in this room. Share this link or use the buttons below.\n\n{text}"
            await _edit_text_or_caption(q, text=text, reply_markup=kb)
        return

    if data == "menu:tutorial_done":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🎮 New Game", callback_data="menu:newgame")],
            [InlineKeyboardButton("🔁 Replay tutorial", callback_data="menu:tutorial:0")],
        ])
        # Photo-message with text caption: edit caption, not text.
        try:
            await q.edit_message_caption(
                caption="That's it. Ready to play? You can replay this any time.",
                reply_markup=kb,
            )
        except Exception:  # noqa: BLE001 — fallback to plain markup edit
            await q.edit_message_reply_markup(reply_markup=kb)
        return

    if data.startswith("menu:tutorial:"):
        try:
            idx = int(data.split(":")[2])
        except (IndexError, ValueError):
            return
        idx = max(0, min(idx, len(TUTORIAL_SLIDES) - 1))
        caption = TUTORIAL_SLIDES[idx]
        keyboard = _tutorial_keyboard(idx)
        slide_path = _tutorial_slide_path(idx)

        if q.message and q.message.photo:
            # Already a photo message — edit in place.
            try:
                with open(slide_path, "rb") as fh:
                    await q.edit_message_media(
                        media=InputMediaPhoto(media=fh, caption=caption),
                        reply_markup=keyboard,
                    )
            except Exception as exc:  # noqa: BLE001
                log.warning("tutorial edit_media failed: %r", exc)
            return

        # First entry from the text menu — send a NEW photo message and clear
        # the original menu so we don't have stale buttons hanging around.
        try:
            await q.edit_message_text("Tutorial loading…")
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(slide_path, "rb") as fh:
                await ctx.bot.send_photo(
                    chat_id=q.from_user.id,
                    photo=fh,
                    caption=caption,
                    reply_markup=keyboard,
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("tutorial send_photo failed: %r", exc)
        return


# ---------- Lobby action callback ----------

async def lobby_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles lobby:start:<room_id>, lobby:end:<room_id>."""
    from imposter import db as _db

    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    settings: Settings = ctx.application.bot_data["settings"]
    q = update.callback_query
    data = q.data or ""
    parts = data.split(":")
    # Accept lobby:start:<room>, lobby:end:<room>, lobby:leave:<room>,
    # lobby:rounds:<room>:<n>
    if len(parts) < 3:
        await q.answer()
        return
    _, action, room_id, *rest = parts
    user_id = q.from_user.id

    room = await _db.get_room(eng.conn, room_id)
    if room is None:
        await q.answer("Room no longer exists.", show_alert=True)
        return

    # Theme-picker: host-only, only meaningful while room is open.
    if action == "theme":
        from imposter.content import questions as _questions

        if not rest:
            await q.answer()
            return
        if room.host_user_id != user_id:
            await q.answer("Only the host can change the theme.", show_alert=True)
            return
        if room.status != "open":
            await q.answer("Game already started.", show_alert=True)
            return
        new_theme = rest[0]
        themes = _questions.load_themes()
        if new_theme not in themes:
            await q.answer("Unknown theme.", show_alert=True)
            return
        await _db.set_room_theme(eng.conn, room_id, new_theme)
        text, kb = await _build_lobby_card(eng, settings, room_id, user_id)
        await _edit_text_or_caption(q, text=text, reply_markup=kb)
        await q.answer(f"Theme: {themes[new_theme]['name']}.")
        return

    # Rounds-picker: host-only, only meaningful while room is open.
    if action == "rounds":
        if not rest:
            await q.answer()
            return
        if room.host_user_id != user_id:
            await q.answer("Only the host can change rounds.", show_alert=True)
            return
        if room.status != "open":
            await q.answer("Game already started.", show_alert=True)
            return
        try:
            new_rounds = int(rest[0])
        except ValueError:
            await q.answer()
            return
        if new_rounds not in _ROUND_PRESETS:
            await q.answer("Pick from the presets.", show_alert=True)
            return
        await _db.set_room_rounds(eng.conn, room_id, new_rounds)
        text, kb = await _build_lobby_card(eng, settings, room_id, user_id)
        await _edit_text_or_caption(q, text=text, reply_markup=kb)
        await q.answer(f"Rounds set to {new_rounds}.")
        return

    # "leave" is the only other non-host action; everything else requires host.
    if action == "leave":
        if room.host_user_id == user_id:
            await q.answer(
                "You're the host — use End room instead.", show_alert=True
            )
            return
        await _db.mark_player_left(eng.conn, room_id, user_id, eng._now())
        await q.answer("Left the room.")
        await _edit_text_or_caption(q, text="You left the room.", reply_markup=None)
        return

    if room.host_user_id != user_id:
        await q.answer("Only the host can do this.", show_alert=True)
        return

    if action == "start":
        try:
            await eng.begin_game(room_id=room_id, requester_user_id=user_id)
            await q.answer("Starting…")
        except _game.NotEnoughPlayers as exc:
            await q.answer(
                f"Need at least {eng.config.min_players} players (have {exc}).",
                show_alert=True,
            )
        except _game.RoomNotOpen:
            await q.answer("Game is already in progress or room is closed.", show_alert=True)
        except _game.GameError as exc:
            await q.answer(f"Couldn't start: {exc}", show_alert=True)
        return

    if action == "end":
        await eng.close_room(room_id=room_id, reason="Host ended the room.")
        await q.answer("Room closed.")
        return

    await q.answer()


# ---------- Final-reveal action callback ----------

async def final_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles final:replay:<room_id>, final:end:<room_id>."""
    from imposter import db as _db

    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    q = update.callback_query
    data = q.data or ""
    parts = data.split(":")
    if len(parts) != 3:
        await q.answer()
        return
    _, action, room_id = parts
    user_id = q.from_user.id

    room = await _db.get_room(eng.conn, room_id)
    if room is None:
        await q.answer("Room no longer exists.", show_alert=True)
        return
    if room.host_user_id != user_id:
        await q.answer("Only the host can do this.", show_alert=True)
        return

    if action == "replay":
        try:
            await eng.begin_game(room_id=room_id, requester_user_id=user_id)
            await q.answer("Starting a new game…")
        except _game.NotEnoughPlayers as exc:
            await q.answer(
                f"Need at least {eng.config.min_players} players (have {exc}).",
                show_alert=True,
            )
        except _game.GameError as exc:
            await q.answer(f"Couldn't restart: {exc}", show_alert=True)
        return

    if action == "end":
        await eng.close_room(room_id=room_id, reason="Host ended the room.")
        await q.answer("Room closed.")
        return

    await q.answer()


# ---------- Vote callback ----------

async def vote_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    # Expected format: "vote:<game_id>:<slot_index>"
    try:
        _, game_id_s, slot_s = data.split(":")
        game_id = int(game_id_s)
        target_slot = int(slot_s)
    except (ValueError, AttributeError):
        return
    try:
        await eng.submit_vote(
            game_id=game_id, voter_user_id=q.from_user.id, target_slot=target_slot
        )
        await q.edit_message_text("Vote recorded.")
    except _game.WrongPhase:
        await q.edit_message_text("Voting is no longer open.")
    except _game.AlreadyVoted:
        await q.edit_message_text("You already voted.")
    except _game.GameError as exc:
        await q.edit_message_text(f"Couldn't record vote: {exc}")


# ---------- Event sink ----------

def build_event_sink(application: Application, settings: Settings):
    from telegram import constants

    bot = application.bot

    def _kb(buttons=None, button_rows=None) -> "InlineKeyboardMarkup | None":
        """Render either a flat button list (each on its own row) OR a
        pre-grouped list of rows. button_rows wins when both are set."""
        if button_rows:
            rows = [
                [InlineKeyboardButton(label, callback_data=cb) for label, cb in row]
                for row in button_rows
            ]
            return InlineKeyboardMarkup(rows)
        if buttons:
            return InlineKeyboardMarkup(
                [[InlineKeyboardButton(label, callback_data=cb)] for label, cb in buttons]
            )
        return None

    async def _broadcast(
        room_id: str, text: str, buttons=None, button_rows=None,
        exclude_user_id: int | None = None,
    ) -> None:
        """Send `text` to the right surface for the room (group chat or each player in DM).

        `exclude_user_id` skips that user when DM-broadcasting (used by the
        anonymous discussion relay so authors don't see their own message
        echo back to them).
        """
        from imposter import db as _db
        from telegram.error import Forbidden

        conn = application.bot_data["conn"]
        room = await _db.get_room(conn, room_id)
        if room is None:
            return
        markup = _kb(buttons=buttons, button_rows=button_rows)
        if room.mode == "group" and room.group_chat_id is not None:
            try:
                await bot.send_message(
                    chat_id=room.group_chat_id, text=text, reply_markup=markup
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("group send failed: %r", exc)
        else:
            players = await _db.get_players(conn, room_id)
            for p in players:
                if exclude_user_id is not None and p.user_id == exclude_user_id:
                    continue
                try:
                    await bot.send_message(
                        chat_id=p.user_id, text=text, reply_markup=markup
                    )
                except Forbidden:
                    # User blocked the bot or deactivated the account —
                    # genuinely gone, mark them left.
                    log.info("user %d blocked bot; marking left in room %s",
                             p.user_id, room_id)
                    now = int(__import__("time").time())
                    await _db.mark_player_left(conn, room_id, p.user_id, now)
                except Exception as exc:  # noqa: BLE001
                    # Transient — rate limit, network, 5xx — log and keep
                    # them in the lobby. Do NOT mark left.
                    log.warning("DM to %d failed (transient): %r", p.user_id, exc)

    async def _dm(user_id: int, text: str, buttons=None):
        reply_markup = None
        if buttons:
            reply_markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(label, callback_data=cb)] for label, cb in buttons]
            )
        try:
            return await bot.send_message(
                chat_id=user_id, text=text, reply_markup=reply_markup
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("DM to %d failed: %r", user_id, exc)
            return None

    async def _countdown_dm(
        *, user_id: int, message_id: int, base_text: str,
        expected_phase: str, total_s: int,
        reply_markup=None,
    ) -> None:
        """Edit `message_id` every 5s with the remaining seconds for the
        current phase. Exits cleanly when the phase changes or the game ends.

        For ANSWERING: keeps ticking even after the user submits — they
        still want to know how long until others are done. The base text
        switches to a "got your answer" caption post-submission.

        For VOTING: stops on submit (vote_callback already replaces the
        message text and removes buttons, so a competing edit loop would
        clobber that).
        """
        import asyncio
        import time
        from imposter import db as _db

        conn = application.bot_data["conn"]

        prev_text = None
        while True:
            await asyncio.sleep(5)
            try:
                room_id = await _db.find_open_room_for_user(conn, user_id)
                if room_id is None:
                    return
                game = await _db.get_active_game_for_room(conn, room_id)
                if game is None or game.current_phase != expected_phase:
                    return
                slots = await _db.get_slots(conn, game.id)
                mine = next((s for s in slots if s.user_id == user_id), None)
                if mine is None:
                    return

                user_submitted = False
                if expected_phase == _game.Phase.ANSWERING.value:
                    answers = await _db.get_answers_for_round(
                        conn, game.id, game.current_round
                    )
                    user_submitted = any(
                        a.slot_index == mine.slot_index for a in answers
                    )
                    # Don't return — keep ticking. Just change the displayed text.
                elif expected_phase == _game.Phase.VOTING.value:
                    votes = await _db.get_votes_for_round(
                        conn, game.id, game.current_round
                    )
                    if any(v.voter_user_id == user_id for v in votes):
                        # Vote handler already updated the message; bow out.
                        return

                elapsed = int(time.time()) - game.phase_started_at
                remaining = max(0, total_s - elapsed)
                if remaining == 0:
                    return

                if expected_phase == _game.Phase.ANSWERING.value and user_submitted:
                    new_text = (
                        f"✅ Got your answer.\n\n"
                        f"⏱️ {remaining}s left for others to reply."
                    )
                else:
                    new_text = f"{base_text}\n\n⏱️ {remaining}s left"

                if new_text == prev_text:
                    continue
                prev_text = new_text

                try:
                    await bot.edit_message_text(
                        chat_id=user_id,
                        message_id=message_id,
                        text=new_text,
                        reply_markup=reply_markup,
                    )
                except Exception as exc:  # noqa: BLE001 — message-not-modified, etc
                    log.debug("countdown edit (uid=%d) skipped: %r", user_id, exc)
            except Exception as exc:  # noqa: BLE001
                log.warning("countdown loop error (uid=%d): %r", user_id, exc)
                return

    async def _format_link_in_text(text: str) -> str:
        return text.replace("YOUR_BOT", settings.bot_username)

    async def sink(ev) -> None:
        import asyncio
        from imposter import db as _db

        try:
            if isinstance(ev, _game.AskPlayer):
                msg = await _dm(ev.user_id, ev.text, buttons=ev.buttons)
                # Spawn live countdown for answer/vote prompts. Voting prompts
                # carry buttons; answer prompts don't.
                if msg is not None:
                    engine = application.bot_data["engine"]
                    expected_phase = (
                        _game.Phase.VOTING.value if ev.buttons
                        else _game.Phase.ANSWERING.value
                    )
                    total_s = (
                        engine.config.vote_window_s if ev.buttons
                        else engine.config.answer_window_s
                    )
                    asyncio.create_task(_countdown_dm(
                        user_id=ev.user_id,
                        message_id=msg.message_id,
                        base_text=ev.text,
                        expected_phase=expected_phase,
                        total_s=total_s,
                        reply_markup=msg.reply_markup,
                    ))
            elif isinstance(ev, _game.BroadcastLobby):
                text = await _format_link_in_text(ev.text)
                await _broadcast(
                    ev.room_id, text,
                    buttons=ev.buttons, button_rows=ev.button_rows,
                )
            elif isinstance(ev, _game.BroadcastReveal):
                lines = [f"Round {ev.round_number} answers:", ""]
                for name, body in ev.answers:
                    lines.append(f"{name}: {body}")
                await _broadcast(ev.room_id, "\n".join(lines))
            elif isinstance(ev, _game.BroadcastDiscussionOpen):
                await _broadcast(
                    ev.room_id,
                    f"Discussion — {ev.duration_s}s. In solo mode, anything you "
                    f"send to me gets rebroadcast anonymously.",
                )
            elif isinstance(ev, _game.BroadcastDiscussionMessage):
                await _broadcast(
                    ev.room_id, ev.text, exclude_user_id=ev.sender_user_id,
                )
            elif isinstance(ev, _game.BroadcastFinal):
                lines = [
                    f"The AI was: {ev.ai_fake_name}",
                    "",
                    f"Correct votes: {', '.join(ev.correct_voter_names) or 'nobody'}",
                    f"Wrong votes: {', '.join(ev.wrong_voter_names) or 'nobody'}",
                    "",
                    "Leaderboard:",
                    *ev.leaderboard_lines,
                ]
                await _broadcast(ev.room_id, "\n".join(lines), buttons=ev.buttons)
            elif isinstance(ev, _game.BroadcastRoomClosed):
                await _broadcast(
                    ev.room_id, f"Room closed. {ev.text}", buttons=ev.buttons
                )
            elif isinstance(ev, _game.AbortGame):
                await _broadcast(ev.room_id, f"Game aborted: {ev.reason}")
        except Exception:  # noqa: BLE001
            log.exception("sink handler failed for event %r", ev)

    return sink


# ---------- Registration ----------

def register(
    application: Application, *, engine: _game.GameEngine, settings: Settings
) -> None:
    application.add_handler(CommandHandler("newgame", cmd_newgame))
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("start_game", cmd_start_game))
    application.add_handler(CommandHandler("endgame", cmd_endgame))
    application.add_handler(CommandHandler("leaderboard", cmd_leaderboard))
    # DM text (private chat only).
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, dm_text)
    )
    # Inline button callbacks.
    application.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu:"))
    application.add_handler(CallbackQueryHandler(lobby_callback, pattern=r"^lobby:"))
    application.add_handler(CallbackQueryHandler(final_callback, pattern=r"^final:"))
    application.add_handler(CallbackQueryHandler(vote_callback, pattern=r"^vote:"))
