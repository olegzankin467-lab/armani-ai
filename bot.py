"""Точка входа. Запуск: python bot.py"""

import asyncio
import logging

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

import config
import db
import webapp
import commands as command_menu
from handlers import AccessGate, pin_miniapp_for_users, router


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if not config.BOT_TOKEN:
        raise SystemExit("BOT_TOKEN не задан — заполни .env")

    db._get()  # создаём базу сразу

    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.update.outer_middleware(AccessGate())  # приватный режим: white-list
    dp.include_router(router)

    # Keep the slash-command menu visible. The miniapp launcher is pinned separately
    # in each eligible personal chat instead of adding more buttons to the bot menu.
    from aiogram.types import MenuButtonDefault

    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonDefault())
    except Exception as e:
        logging.warning("set_chat_menu_button(default) не удался: %s", e)

    # The global menu is only a fallback for unknown users. Each known user gets
    # a chat-scoped menu in their saved language; developer/admin commands stay
    # Russian and include the administrative commands.
    try:
        # Preserve the original Russian UI for legacy users until they choose
        # another language.  Never silently switch the global menu to English.
        await command_menu.register_command_menus(
            bot, db.all_user_ids(), db.get_user_language
        )
        logging.info("Command menus registered for the default scope and saved users")
    except Exception as e:
        logging.warning("set_my_commands failed: %s", e)

    # Мини-приложение: HTTP-сервер на PORT (если задан PUBLIC_URL)
    runner = None
    if config.WEBAPP_READY:
        runner = web.AppRunner(webapp.build_app())
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", config.WEB_PORT)
        await site.start()
        logging.info("Мини-ап: %s/app/<id> на порту %s", config.PUBLIC_URL, config.WEB_PORT)
        # Pin a fresh launcher in every eligible personal chat.  The helper
        # reuses an existing ARMANI pin and tolerates denied Bot API permissions.
        await pin_miniapp_for_users(bot, db.all_user_ids())

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        if runner:
            await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("Бот остановлен")
