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

    # Шапка бота: список команд (MenuButtonWebApp прятал его — решено вернуть команды).
    # Панель чатов открывается кнопкой «📜 История» в главном меню.
    from aiogram.types import (
        BotCommand,
        BotCommandScopeAllPrivateChats,
        BotCommandScopeChat,
        MenuButtonDefault,
    )

    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonDefault())
    except Exception as e:
        logging.warning("set_chat_menu_button(default) не удался: %s", e)

    base_cmds = [
        BotCommand(command="start", description="🚀 Запуск / главное меню"),
        BotCommand(command="new", description="🆕 Новый чат"),
        BotCommand(command="cancel", description="✕ Отменить действие"),
        BotCommand(command="files", description="📁 Файлы"),
        BotCommand(command="memory", description="🧠 Память"),
        BotCommand(command="export", description="📤 Экспорт чата"),
    ]
    admin_cmds = base_cmds + [
        BotCommand(command="services", description="🔗 Сервисы"),
        BotCommand(command="stats", description="📊 Статистика"),
        BotCommand(command="tokens", description="🎟 Остаток токенов"),
        BotCommand(command="apis", description="🔗 Пул нейросетей"),
        BotCommand(command="keys", description="🔑 Лимиты по ключам"),
        BotCommand(command="tiers", description="📊 Лимиты по уровням"),
        BotCommand(command="sys", description="🖥 Системный статус"),
        BotCommand(command="invite", description="✉️ Пригласить"),
    ]
    try:
        await bot.set_my_commands(base_cmds, scope=BotCommandScopeAllPrivateChats())
        for aid in config.ADMIN_IDS:
            await bot.set_my_commands(admin_cmds, scope=BotCommandScopeChat(chat_id=aid))
        logging.info("Список команд зарегистрирован (default + admin)")
    except Exception as e:
        logging.warning("set_my_commands не удался: %s", e)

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
