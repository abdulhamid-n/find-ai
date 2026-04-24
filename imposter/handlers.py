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
    user = update.effective_user
    args = ctx.args or []
    if not args:
        await update.effective_message.reply_text(
            "Hi! Add me to a Telegram group and send /newgame to play there,\n"
            "or have a friend send you a game invite link."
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
                room_id=room_id, text=f"Anonymous: {text}",
            ))
    else:
        # REVEAL, VOTING, FINAL_REVEAL, GAME_OVER — ignore free text.
        pass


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

    async def _broadcast(room_id: str, text: str) -> None:
        """Send `text` to the right surface for the room (group chat or each player in DM)."""
        from imposter import db as _db

        conn = application.bot_data["conn"]
        room = await _db.get_room(conn, room_id)
        if room is None:
            return
        if room.mode == "group" and room.group_chat_id is not None:
            try:
                await bot.send_message(chat_id=room.group_chat_id, text=text)
            except Exception as exc:  # noqa: BLE001
                log.warning("group send failed: %r", exc)
        else:
            players = await _db.get_players(conn, room_id)
            for p in players:
                try:
                    await bot.send_message(chat_id=p.user_id, text=text)
                except Exception as exc:  # noqa: BLE001
                    log.warning("DM to %d failed: %r", p.user_id, exc)
                    now = int(__import__("time").time())
                    await _db.mark_player_left(conn, room_id, p.user_id, now)

    async def _dm(user_id: int, text: str, buttons=None) -> None:
        reply_markup = None
        if buttons:
            reply_markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(label, callback_data=cb)] for label, cb in buttons]
            )
        try:
            await bot.send_message(chat_id=user_id, text=text, reply_markup=reply_markup)
        except Exception as exc:  # noqa: BLE001
            log.warning("DM to %d failed: %r", user_id, exc)

    async def _format_link_in_text(text: str) -> str:
        return text.replace("YOUR_BOT", settings.bot_username)

    async def sink(ev) -> None:
        try:
            if isinstance(ev, _game.AskPlayer):
                await _dm(ev.user_id, ev.text, buttons=ev.buttons)
            elif isinstance(ev, _game.BroadcastLobby):
                text = await _format_link_in_text(ev.text)
                await _broadcast(ev.room_id, text)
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
                await _broadcast(ev.room_id, ev.text)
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
                await _broadcast(ev.room_id, "\n".join(lines))
            elif isinstance(ev, _game.BroadcastRoomClosed):
                await _broadcast(ev.room_id, f"Room closed. {ev.text}")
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
    # Vote buttons.
    application.add_handler(CallbackQueryHandler(vote_callback, pattern=r"^vote:"))
