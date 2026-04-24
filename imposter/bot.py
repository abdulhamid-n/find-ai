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


async def build_application(settings: Settings):
    from telegram.ext import Application

    conn = await db.connect(settings.db_path)
    await db.init_schema(conn)

    llm = ai.ClaudeHaikuAdapter(api_key=settings.anthropic_api_key)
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
    await engine.resume_in_progress_games()
    handlers.register(application, engine=engine, settings=settings)
    return application


async def _run() -> None:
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
