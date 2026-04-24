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


# ---------- Registration (partial — extended in Task 16) ----------

def register(
    application: Application, *, engine: _game.GameEngine, settings: Settings
) -> None:
    application.add_handler(CommandHandler("newgame", cmd_newgame))
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("start_game", cmd_start_game))
    application.add_handler(CommandHandler("endgame", cmd_endgame))
    application.add_handler(CommandHandler("leaderboard", cmd_leaderboard))
    # DM text + vote callbacks registered in Task 16.


def build_event_sink(application: Application, settings: Settings):
    """Placeholder — full implementation in Task 16."""
    async def _sink(ev):  # noqa: ARG001
        log.debug("sink received event (no-op in Task 15): %r", ev)
    return _sink
