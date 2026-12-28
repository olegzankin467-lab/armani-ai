"""Telegram command-menu labels in the user's saved interface language."""

from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
)

import config
import i18n


BASE_COMMANDS = (
    "start", "new", "cancel", "files", "export", "language",
)
ADMIN_COMMANDS = (
    "services", "stats", "users", "tokens", "apis", "keys", "tiers", "sys", "invite",
)


def make_commands(language: str, admin: bool = False) -> list[BotCommand]:
    names = BASE_COMMANDS + (ADMIN_COMMANDS if admin else ())
    return [
        BotCommand(command=name, description=i18n.t(f"command.{name}", language))
        for name in names
    ]


async def set_commands(
    bot,
    language: str,
    *,
    user_id: int | None = None,
    admin: bool = False,
) -> None:
    scope = (
        BotCommandScopeAllPrivateChats()
        if user_id is None
        else BotCommandScopeChat(chat_id=user_id)
    )
    await bot.set_my_commands(make_commands(language, admin), scope=scope)


async def set_user_commands(bot, user_id: int, language: str) -> None:
    """Use the saved language, except that developer/admin commands stay Russian."""
    is_admin = user_id in config.ADMIN_IDS
    await set_commands(
        bot,
        "ru" if is_admin else i18n.normalize(language),
        user_id=user_id,
        admin=is_admin,
    )


def registration_language(language: str | None) -> str:
    """Legacy users keep Russian until they explicitly choose a language."""
    return language if i18n.is_supported(language) else "ru"


async def register_command_menus(bot, user_ids, language_getter) -> None:
    """Register a safe global fallback and each user's saved-language menu."""
    await set_commands(bot, "ru")
    for user_id in user_ids:
        await set_user_commands(
            bot, user_id, registration_language(language_getter(user_id))
        )
