"""Anvar Bakery: Telegram bot + REST API + Mini Applar (Render uchun)."""
import asyncio
import logging

from aiohttp import web

from bakery import botapp, config, db, shifts
from bakery.api import make_app


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not config.BOT_TOKEN:
        raise SystemExit("BOT_TOKEN o'rnatilmagan. Render > Environment bo'limiga @BotFather bergan tokenni kiriting.")
    shifts.validate_config()
    db.init_db()
    logging.info("Baza: %s", "PostgreSQL" if db.USE_PG else "SQLite (Render'da ma'lumot yo'qolishi mumkin, DATABASE_URL kiriting)")
    if not config.CLIENT_URL.startswith("https://"):
        logging.warning("Mini App manzili https:// bilan boshlanmaydi: %s. PUBLIC_URL ni kiriting.", config.CLIENT_URL)

    bot = botapp.init_bot(config.BOT_TOKEN)
    runner = web.AppRunner(make_app())
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    logging.info("Server ishga tushdi, port %s", config.PORT)

    await bot.delete_webhook(drop_pending_updates=True)
    await botapp.setup_bot()
    loop_task = asyncio.create_task(botapp.release_loop())
    try:
        await botapp.dp.start_polling(bot)
    finally:
        loop_task.cancel()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
