"""Bot entry point.

Wires Telegram (via PTB) + SQLite + LLM adapter + GameEngine, and registers
handlers. Handlers themselves live in handlers.py (added in Tasks 15–16).
"""
from __future__ import annotations

import asyncio
import logging

from imposter import ai, db, game
from imposter.config import Settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("imposter.bot")


def _build_llm(settings: Settings):
    if settings.llm_provider == "openrouter":
        assert settings.openrouter_api_key
        kwargs = {"api_key": settings.openrouter_api_key}
        if settings.llm_model:
            kwargs["model"] = settings.llm_model
        log.info("LLM: OpenRouter (%s)", settings.llm_model or ai.OPENROUTER_MODEL)
        return ai.OpenRouterAdapter(**kwargs)
    if settings.llm_provider == "anthropic":
        assert settings.anthropic_api_key
        kwargs = {"api_key": settings.anthropic_api_key}
        if settings.llm_model:
            kwargs["model"] = settings.llm_model
        log.info("LLM: Anthropic (%s)", settings.llm_model or ai.ANTHROPIC_MODEL)
        return ai.ClaudeHaikuAdapter(**kwargs)
    if settings.llm_provider == "google":
        assert settings.google_api_key
        kwargs = {"api_key": settings.google_api_key}
        if settings.llm_model:
            kwargs["model"] = settings.llm_model
        log.info("LLM: Google Gemini (%s)", settings.llm_model or ai.GEMINI_MODEL)
        return ai.GeminiFlashAdapter(**kwargs)
    raise RuntimeError(f"Unknown llm_provider: {settings.llm_provider}")


async def build_application(settings: Settings):
    from telegram.ext import Application

    conn = await db.connect(settings.db_path)
    await db.init_schema(conn)

    llm = _build_llm(settings)
    application = Application.builder().token(settings.telegram_token).build()
    # Event sink + engine are wired up in handlers.register (Task 16).
    from imposter import handlers

    engine = game.GameEngine(
        conn=conn, llm=llm, emit=handlers.build_event_sink(application, settings),
    )
    # bot_data must be populated BEFORE resume_in_progress_games() because the
    # event sink's _broadcast reads application.bot_data["conn"] and an AbortGame
    # (or any other event) can fire during resume.
    application.bot_data["engine"] = engine
    application.bot_data["conn"] = conn
    application.bot_data["settings"] = settings
    await engine.resume_in_progress_games()
    engine.start_idle_watchdog()
    handlers.register(application, engine=engine, settings=settings)
    await _publish_command_menu(application)
    return application


async def _publish_command_menu(application) -> None:
    """Push the bot's command list to Telegram so the `/` autocomplete
    suggests the available commands. Idempotent — safe to call on every
    boot. Quiet on failure (network blips on startup shouldn't kill the bot)."""
    from telegram import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeAllGroupChats

    private_cmds = [
        BotCommand("newgame", "Create a new game room"),
        BotCommand("start_game", "Start the game (host, 4+ players)"),
        BotCommand("endgame", "End the current room (host only)"),
        BotCommand("leaderboard", "Show this room's leaderboard"),
    ]
    # In a group, /start has no useful behaviour (no deep-link), so omit it.
    group_cmds = list(private_cmds)
    try:
        await application.bot.set_my_commands(
            private_cmds + [BotCommand("start", "Open the bot menu")],
            scope=BotCommandScopeAllPrivateChats(),
        )
        await application.bot.set_my_commands(
            group_cmds, scope=BotCommandScopeAllGroupChats(),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("set_my_commands failed: %r", exc)


def _load_dotenv_if_present() -> None:
    """Load .env from cwd or repo root if it exists. No-op if file missing
    or python-dotenv isn't installed (dev/test environments)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


async def _run() -> None:
    _load_dotenv_if_present()
    settings = Settings.load()
    application = await build_application(settings)
    log.info("Imposter bot starting up.")
    # PTB runs its own event loop; use start_polling synchronously.
    async with application:
        await application.start()
        await application.updater.start_polling(drop_pending_updates=True)
        # Run forever.
        try:
            await asyncio.Event().wait()
        finally:
            await application.updater.stop()
            await application.stop()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
