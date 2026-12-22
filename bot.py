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
from handlers import AccessGate, router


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

    # Шапка бота: кнопка мини-апа «🗂 Чаты» (вкладки всех чатов + ввод).
    # Telegram в шапке показывает ТОЛЬКО её — это максимум платформы.
    if config.WEBAPP_READY:
        from aiogram.types import MenuButtonWebApp, WebAppInfo

        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="🗂 Чаты",
                    web_app=WebAppInfo(url=f"{config.PUBLIC_URL}/chatsapp"),
                )
            )
            logging.info("Шапка бота: кнопка 🗂 Чаты → /chatsapp")
        except Exception as e:
            logging.warning("set_chat_menu_button не удался: %s", e)

    # Мини-приложение: HTTP-сервер на PORT (если задан PUBLIC_URL)
    runner = None
    if config.WEBAPP_READY:
        runner = web.AppRunner(webapp.build_app())
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", config.WEB_PORT)
        await site.start()
        logging.info("Мини-ап: %s/app/<id> на порту %s", config.PUBLIC_URL, config.WEB_PORT)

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
