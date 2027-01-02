"""ARMANI AI — Telegram-бот (паритет сайта armani-ai.pages.dev).

Уровни моделей Flash/Neon/Carbon, память (инструкции), чат-сессии с
переименованием/удалением/расшариванием, поиск в интернете, картинки и
фото→арт через FLUX.2, мини-приложение для длинных ответов, ETA-таймер.
"""

import asyncio
import logging

log = logging.getLogger("armani")
import html
import io
import re
import secrets
import time

import httpx
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from aiogram import BaseMiddleware
from aiogram.filters import CommandObject
from aiogram.types import Update as TgUpdate

import agent as agent_mod
import config
import db
import i18n
import memory as memory_mod
import photos
import media as media_pipeline
import db_helpers
from providers import (
    ProviderError,
    effective_text_key,
    ProviderNotConfigured,
    analyze_photo,
    analyze_video,
    chat,
    chat_stream,
    create_image,
    refine_image_prompt,
    transcribe_voice,
    transform_prompt,
)

router = Router()


class Wait(StatesGroup):
    prompt = State()


# The same token-creation URL is already used by the localized GitHub instructions.
# Keep the button URL raw (&), while the HTML instruction uses &amp;.
GITHUB_TOKEN_URL = "https://github.com/settings/tokens/new?scopes=repo&description=ARMANI%20AI"


class ChatRename(StatesGroup):
    input = State()


class ServiceToken(StatesGroup):
    input = State()


class ServiceEmail(StatesGroup):
    input = State()


class ServiceFile(StatesGroup):
    input = State()


class ServiceFolder(StatesGroup):
    input = State()


class CarbonPassword(StatesGroup):
    code = State()


def _is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


def _capture_profile(user) -> None:
    """Сохранить актуальные публичные поля Telegram-профиля пользователя."""
    if user is None or getattr(user, "is_bot", False) or getattr(user, "id", None) is None:
        return
    try:
        db.update_profile(
            user.id,
            username=getattr(user, "username", None),
            first_name=getattr(user, "first_name", None),
            last_name=getattr(user, "last_name", None),
        )
    except Exception as exc:
        log.warning("profile capture failed: %s", exc)


FIRST_LANGUAGE_TEXT = i18n.FIRST_LANGUAGE_TEXT


def _is_language_update(event: TgUpdate) -> bool:
    message = getattr(event, "message", None)
    if message is not None:
        text = (getattr(message, "text", None) or "").strip()
        command = text.split(maxsplit=1)[0].split("@", 1)[0].casefold() if text else ""
        return command in {"/start", "/language"}
    callback = getattr(event, "callback_query", None)
    if callback is not None:
        data = getattr(callback, "data", None) or ""
        return data == "language" or data.startswith("lang:")
    return False


async def _first_language_prompt(event: TgUpdate) -> None:
    """Ask for the mandatory choice without assuming a language yet."""
    message = getattr(event, "message", None)
    callback = getattr(event, "callback_query", None)
    if message is not None:
        await message.answer(FIRST_LANGUAGE_TEXT, reply_markup=language_keyboard())
    elif callback is not None:
        await callback.answer()
        if getattr(callback, "message", None) is not None:
            await callback.message.answer(FIRST_LANGUAGE_TEXT, reply_markup=language_keyboard())


class AccessGate(BaseMiddleware):
    """Private access gate plus the mandatory first-entry language choice.

    Foreign users are silently ignored in private mode (tokens are not spent).
    Approved/admin users must choose RU, EN or ZH before any other action;
    /start, /language and the language callbacks remain available.
    """

    async def __call__(self, handler, event: TgUpdate, data):
        obj = (
            event.message
            or getattr(event, "edited_message", None)
            or event.callback_query
            or event.my_chat_member
            or event.pre_checkout_query
            or event.chat_join_request
        )
        user = getattr(obj, "from_user", None)
        _capture_profile(user)
        language = db.get_user_language(user.id) if user is not None else None
        with i18n.use_language(language or "ru"):
            if user is None:
                return await handler(event, data)
            message = getattr(event, "message", None)
            if message is not None and not any(
                getattr(message, field, None)
                for field in ("text", "caption", "photo", "document", "voice", "audio", "video", "video_note", "sticker", "animation")
            ):
                # Service/malformed updates have no user-facing content to gate.
                return await handler(event, data)
            allowed = _is_admin(user.id) or db.is_approved(user.id)
            if config.ACCESS_MODE == "private" and not allowed:
                # A foreign user may only use /start to redeem an invitation.
                if message and (message.text or "").startswith("/start"):
                    return await handler(event, data)
                return
            if not i18n.is_supported(language) and not _is_language_update(event):
                await _first_language_prompt(event)
                return
            return await handler(event, data)




def norm_tier(model_in_db: str) -> str:
    if model_in_db in config.TIERS:
        return model_in_db
    return config.TIER_BY_LEGACY.get(model_in_db, config.DEFAULT_TIER)


# ------------------------------------------------------------------ клавиатуры

UNNAMED_TITLES = ("New chat", "Новый чат", "Мой чат", "My chat", "我的聊天")


def _is_unnamed(title: str) -> bool:
    return title in UNNAMED_TITLES or title.startswith("Чат ·") or title.startswith("Чат ")


async def _autoname_chat(user_id: int, prompt: str, chat_id: int | None = None):
    """Нейронка даёт чату короткое точное имя по первому сообщению (New chat → «Поиск о Роналду»)."""
    try:
        # Mini-app sends name the chat they were sent to, without switching
        # the bot's current chat underneath them.
        if chat_id is None:
            chat_id = db.get_current_chat(user_id)
        chat_row = db.get_chat(chat_id)
        if not chat_row or not _is_unnamed(chat_row["title"]):
            return
        language = _language_for(user_id) or i18n.current_language()
        with i18n.use_language(language):
            name = await chat(
                _tr("chat.autoname_prompt", language, prompt=prompt[:500]),
                mode="text", memory="", history=None, tier="flash",
            )
        name = name.strip().strip('\"«»„““').splitlines()[0][:60]
        if name:
            db.rename_chat(user_id, chat_id, name)
    except Exception:
        pass  # имя не критично — останется New chat


def _tr(key: str, language: str | None = None, **kwargs) -> str:
    return i18n.t(key, language, **kwargs)


def _language_for(user_id: int) -> str | None:
    try:
        return db.get_user_language(user_id)
    except Exception:
        return None


async def _refresh_command_menu(owner, user_id: int, language: str) -> None:
    """Keep Telegram's per-user command menu in the same language as the UI."""
    bot = getattr(owner, "bot", None)
    if bot is None:
        bot = getattr(getattr(owner, "message", None), "bot", None)
    if bot is None:
        return
    try:
        from commands import set_user_commands

        await set_user_commands(bot, user_id, language)
    except Exception as exc:
        log.warning("command menu language refresh failed: %s", exc)


def language_keyboard(current: str | None = None) -> InlineKeyboardMarkup:
    """Native-language labels make the first choice understandable to everyone."""
    rows = []
    for code in i18n.SUPPORTED:
        mark = "✓ " if current == code else ""
        rows.append([InlineKeyboardButton(
            text=f"{mark}{i18n.LANGUAGES[code]['emoji']} {i18n.LANGUAGES[code]['name']}",
            callback_data=f"lang:{code}",
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def return_kb(language: str | None = None) -> InlineKeyboardMarkup:
    """Кнопка возврата в меню — под подсказками."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")
    ]])


def main_menu(language: str | None = None) -> InlineKeyboardMarkup:
    """One automatic chat for text/code/images; agent stays a separate action."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=_tr("menu.chat", language), callback_data="mode:auto")],
            [InlineKeyboardButton(text=_tr("menu.agent", language), callback_data="mode:agent")],
            [InlineKeyboardButton(text=_tr("menu.model", language), callback_data="models")],
            [InlineKeyboardButton(text=_tr("menu.new_chat", language), callback_data="menu:new")],
            [InlineKeyboardButton(text=_tr("menu.cancel_request", language), callback_data="menu:cancel")],
        ]
    )


MINIAPP_PIN_MARKER = "ARMANI AI · Mini app"


def miniapp_launcher_keyboard(language: str | None = None) -> InlineKeyboardMarkup:
    """The single launcher button used by pinned mini-app messages."""
    lang = i18n.normalize(language or i18n.current_language())
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text=_tr("mini.open", lang),
            web_app=WebAppInfo(url=f"{config.PUBLIC_URL}/chatsapp?lang={lang}"),
        )
    ]])


def _is_miniapp_pin(message) -> bool:
    text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    return str(text).startswith(MINIAPP_PIN_MARKER)


async def ensure_miniapp_pin(bot: Bot, user_id: int) -> bool:
    """Create and pin one launcher in a personal chat when Telegram allows it.

    The launcher is idempotent: an existing ARMANI pin is reused, and later
    ``/start`` commands do not send another message.  A failed attempt is not
    cached, so the first successful start after unblocking can still pin it.
    """
    if not config.WEBAPP_READY or not config.PUBLIC_URL:
        return False
    try:
        chat = await bot.get_chat(user_id)
        if _is_miniapp_pin(getattr(chat, "pinned_message", None)):
            return True
    except Exception as exc:  # Telegram may deny getChat or the chat may be blocked.
        log.info("miniapp pin inspection skipped for %s: %s", user_id, exc)

    try:
        language = db.get_user_language(user_id) or "ru"
    except Exception:
        language = "ru"
    text = f"{MINIAPP_PIN_MARKER}\n{_tr('mini.pin_text', language)}"
    try:
        sent = await bot.send_message(
            user_id,
            text,
            reply_markup=miniapp_launcher_keyboard(language),
            parse_mode=None,
        )
    except Exception as exc:
        log.info("miniapp launcher send skipped for %s: %s", user_id, exc)
        return False
    message_id = getattr(sent, "message_id", None) or getattr(sent, "id", None)
    if message_id is None:
        log.info("miniapp launcher pin skipped for %s: sent message has no id", user_id)
        return False
    try:
        pinned = await bot.pin_chat_message(
            user_id, message_id=message_id, disable_notification=True
        )
    except Exception as exc:
        # Sending and pinning are separate Bot API permissions.  Keep the
        # launcher usable, but do not claim that it was pinned.
        log.info("miniapp launcher pin skipped for %s: %s", user_id, exc)
        return False
    if pinned is False:
        log.info("miniapp launcher pin skipped for %s: Bot API returned False", user_id)
        return False
    log.info("miniapp launcher pinned for %s: message %s", user_id, message_id)
    return True


def _tier_menu_parts(tier: str) -> tuple[dict, str, str]:
    """Надписи только для пользовательского меню; административные коэффициенты остаются в TIERS."""
    t = config.TIERS[tier]
    return t, t["emoji"], t.get("menu_mult", t["mult"])


def models_keyboard(current: str, language: str | None = None) -> InlineKeyboardMarkup:
    rows = []
    for key in config.TIERS:
        t, emoji, menu_mult = _tier_menu_parts(key)
        mark = "✓ " if key == current else ""
        suffix = f" — {menu_mult}" if menu_mult else ""
        rows.append([
            InlineKeyboardButton(
                text=f"{mark}{t['label']} {emoji}{suffix}",
                callback_data=f"setmodel:{key}",
            )
        ])
    rows.append([InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def history_keyboard(user_id: int, language: str | None = None) -> InlineKeyboardMarkup:
    """Единственный вход к чатам: мини-ап с вкладками (весь менеджмент там)."""
    if config.WEBAPP_READY and config.PUBLIC_URL:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=_tr("menu.history_chats", language),
                web_app=WebAppInfo(url=f"{config.PUBLIC_URL}/chatsapp?lang={i18n.normalize(language or i18n.current_language())}"),
            )
        ]])
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=_tr("menu.unavailable", language), callback_data="noop")
    ]])


_IMAGE_INTENT_RE = re.compile(
    # «нарисуй/нарисовать …» — глагол рисования сам по себе (кроме вопроса «как нарисовать»)
    r"(?<!как )(?<!Как )\b(нарисуй|нарисуйте|нарисовать)\b"
    # остальные глаголы-команды — только рядом с «картинкой/изображением/…»
    r"|\b(сгенерируй|сгенерируйте|создай|создайте|сделай|сделайте|покажи|покажите|хочу|нужна|нужен)\b[^.]{0,60}?"
    r"\b(картинк|изображени|рисунок|рисов|пейзаж|портрет|логотип|лого\b|аватарк|аватар|аву\b|ава\b|иконк|обои|арт\b|фото)"
    r"|\b(draw|generate|create|make|edit|enhance)\b[^.]{0,60}?\b(image|picture|photo|logo|avatar|wallpaper|icon)\b"
    r"|\b(remove|delete|enhance|upscale)\b[^.]{0,40}?\b(background|photo|image|picture)\b"
    r"|[画生成图片图像头像]",
    re.I,
)


_CODE_INTENT_RE = re.compile(
    r"(напиши|сделай|создай|исправь|отладь|распиши|помоги|напишите|сделайте|создайте|исправьте|отладьте)"
    r"[^.\n]{0,100}?"
    r"(код|програм|скрипт|функци|бот|сайт|приложени|парсер|ошибк|html|css|javascript|typescript|python|sql|react|docker|api)"
    r"|\b(write|debug|fix|create|make|build|implement)\b[^.\n]{0,100}?"
    r"\b(code|script|function|program|app|application|website|site|python|javascript|typescript|sql|html|css|react|docker|api)\b"
    r"|\b(debug|debugging)\b"
    r"|```|^\s*(?:def|function|const|let|var|import|from|#include|class|SELECT|INSERT|UPDATE|DELETE)\b",
    re.I,
)


_SEARCH_INTENT_RE = re.compile(
    r"(погугли|поищи|поиск(ом|ать)?\s|"
    r"найди[^.\n]{0,30}(инете|интернет|стать|ссылк|информ|новост|цен|источник|где\s+купить)|"
    r"в\s+инете|в\s+интернете|"
    r"сверь\s+цен|сколько\s+стоит|цена\s+на|почём|"
    r"новости\s+(про|о)\b|последние\s+новости|актуальн|свеж(ие|ая)\s+(новости|данные|ссылки)|"
    # «посмотри/глянь/проверь/узнай …» рядом с магазином/сайтом — это запрос в сеть
    r"\b(посмотри|гляни|проверь|узнай)\b[^.\n]{0,60}"
    r"\b(вб|wildberries\w*|озон\w*|ozon\w*|авито\w*|али\w*|маркетплейс\w*|магазин\w*|сайт\w*|инет\w*|интернет\w*)|"
    r"\bна\s+(вб|wildberries\w*|озон\w*|ozon\w*|авито\w*|али\w*|маркетплейс\w*)|"
    r"можно\s+заказать|где\s+купить|в\s+наличии)",
    re.IGNORECASE,
)

# запрос «логотип/ава для тебя/себя/бота» — референс: текущая аватарка бота
_SELF_REF_RE = re.compile(
    r"для\s+(тебя|себя|бота|боту|армани)|ав[ауы]\s+бота|логотип\s+бота"
    r"|нашего\s+бота|этого\s+бота|тебе\s+(аватарк|лого|логотип)",
    re.IGNORECASE,
)


async def _bot_avatar_bytes(bot) -> bytes | None:
    """Текущая аватарка бота — референс для «сделай лого/аву для тебя»."""
    if bot is None:
        return None
    try:
        p = await bot.get_user_profile_photos(bot.id, limit=1)
        if p.total:
            buf = await bot.download(p.photos[0][-1], destination=None)
            return buf.getvalue() if hasattr(buf, "getvalue") else buf.read()
    except Exception as e:
        logging.warning("аватар бота недоступен: %s", e)
    return None


# Values are catalog keys; the text itself is always rendered through _tr().
MODE_INFO = {mode: f"mode.{mode}" for mode in ("auto", "text", "code", "image", "agent")}

# ---------------------------------------------------------------- формат ответов

CODE_BLOCK_RE = re.compile(r"```(\w+)?\n(.*?)```", re.DOTALL)

HTML_LIMIT = 3900  # запас до телеграмного лимита 4096


def format_llm(text: str) -> str:
    def _sub(m: re.Match) -> str:
        lang = m.group(1) or ""
        code = html.escape(m.group(2).rstrip())
        lang_attr = f' class="language-{lang}"' if lang else ""
        return f"<pre><code{lang_attr}>{code}</code></pre>"

    placeholders: list[str] = []

    def _stash(m: re.Match) -> str:
        placeholders.append(_sub(m))
        return f"\x00{len(placeholders) - 1}\x00"

    text = CODE_BLOCK_RE.sub(_stash, text)
    text = html.escape(text)
    for i, block in enumerate(placeholders):
        text = text.replace(f"\x00{i}\x00", block)
    return text


MD_CODE = re.compile(r"`([^`\n]+)`")
MD_HEAD = re.compile(r"(?m)^#{1,6}\s+(.+?)\s*$")
MD_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
MD_ITAL = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")


from sanitizer import _math_to_unicode, fractions_stash as _fractions_stash  # noqa: E402


def _md_to_html(plain: str) -> str:
    """Markdown модели -> HTML Telegram (жирный, курсив, инлайн-код, дроби)."""
    tokens: list[str] = []
    frac_tokens: list[str] = []

    def _stash(tag: str):
        def _inner(m):
            tokens.append(f"<{tag}>{html.escape(m.group(1))}</{tag}>")
            return f"\x01{len(tokens) - 1}\x01"

        return _inner

    s, frac_tokens = _fractions_stash(plain, "telegram")
    s = MD_CODE.sub(_stash("code"), s)
    # Models sometimes emit Markdown hard-break spaces before a newline.
    # They are invisible clutter in Telegram, not meaningful formatting.
    s = re.sub(r"[ \t]+(?=\n)", "", s)
    s = re.sub(r"[ \t]+$", "", s)
    s = _math_to_unicode(s)
    s = MD_HEAD.sub(_stash("b"), s)
    s = MD_BOLD.sub(_stash("b"), s)
    s = MD_ITAL.sub(_stash("i"), s)

    def _link(m):  # [метка](URL) → кликабельная ссылка Telegram (баг 25.12:
        # «[Znamenyashchik](https://…») утекал сырым markdown)
        label, url = m.group(1).strip(), m.group(2).strip()
        tokens.append('<a href="' + html.escape(url, quote=True) + '">' + html.escape(label) + "</a>")
        return f"\x01{len(tokens) - 1}\x01"

    s = re.sub(r"\[([^\]\n]{1,80})\]\((https?://[^)\s]{1,300})\)", _link, s)
    s = html.escape(s)
    s = re.sub(r"\x01(\d+)\x01", lambda m: tokens[int(m.group(1))], s)
    return re.sub(r"\x03(\d+)\x03", lambda m: frac_tokens[int(m.group(1))], s)


def _fmt_block(lang: str, code: str) -> str:
    attr = f' class="language-{lang}"' if lang else ""
    return f"<pre><code{attr}>{html.escape(code.rstrip())}</code></pre>"


_HTML_TOKEN_RE = re.compile(
    r"<[^>]+>|&(?:#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);|[^<&]+|&"
)
_HTML_TAG_NAME_RE = re.compile(r"^</?\s*([A-Za-z][A-Za-z0-9]*)")
_HTML_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link"}


def _html_close_tags(stack: list[tuple[str, str]]) -> str:
    return "".join(f"</{name}>" for name, _opening in reversed(stack))


def _html_open_tags(stack: list[tuple[str, str]]) -> str:
    return "".join(opening for _name, opening in stack)


def _split_html_fragment(rendered: str, limit: int = HTML_LIMIT) -> list[str]:
    """Split rendered HTML without breaking tags or HTML entities.

    At a boundary all open tags are closed and reopened in the next message.
    This keeps both long prose and long code blocks valid Telegram messages.
    """
    if not rendered:
        return []
    tokens = _HTML_TOKEN_RE.findall(rendered)
    if "".join(tokens) != rendered:
        return [html.escape(rendered)]

    out: list[str] = []
    chunk = ""
    stack: list[tuple[str, str]] = []

    def prefix() -> str:
        return _html_open_tags(stack)

    def flush() -> None:
        nonlocal chunk
        has_content = chunk != prefix()
        chunk += _html_close_tags(stack)
        if has_content:
            out.append(chunk)
        chunk = prefix()

    for original in tokens:
        token = original
        while token:
            is_tag = token.startswith("<") and token.endswith(">")
            is_entity = token.startswith("&") and token.endswith(";")
            if is_tag:
                match = _HTML_TAG_NAME_RE.match(token)
                name = match.group(1).lower() if match else ""
                closing = token.startswith("</")
                void = name in _HTML_VOID_TAGS
                if closing and stack:
                    new_stack = stack[:-1] if stack[-1][0] == name else stack
                elif not closing and not void:
                    new_stack = stack + [(name, token)]
                else:
                    new_stack = stack
                needed = len(chunk) + len(token) + len(_html_close_tags(new_stack))
                if needed <= limit:
                    chunk += token
                    stack = new_stack
                    token = ""
                    continue
                if chunk != prefix():
                    flush()
                    continue
                # Defensive guard for an unexpectedly huge custom tag.
                chunk += token
                stack = new_stack
                flush()
                token = ""
                continue

            available = limit - len(chunk) - len(_html_close_tags(stack))
            if available <= 0:
                flush()
                continue
            if len(token) <= available or is_entity:
                if len(chunk) + len(token) + len(_html_close_tags(stack)) <= limit:
                    chunk += token
                    token = ""
                    continue
                if chunk != prefix():
                    flush()
                    continue
                chunk += token
                flush()
                token = ""
                continue

            if chunk != prefix():
                flush()
                continue
            cut = available
            boundary = max(token.rfind("\n", 0, available + 1), token.rfind(" ", 0, available + 1))
            if boundary >= 0:
                cut = boundary + 1
            if cut <= 0:
                cut = available
            chunk += token[:cut]
            token = token[cut:]
            flush()

    flush()
    return out


def _split_plain(text: str) -> list[str]:
    """Markdown -> valid HTML, including hard splits for one very long line."""
    rendered = _md_to_html(text)
    if not rendered.strip():
        return []
    if len(rendered) <= HTML_LIMIT:
        return [rendered]
    return _split_html_fragment(rendered)


def _split_block(lang: str, code: str) -> list[str]:
    """Keep every code chunk inside the limit with balanced pre/code tags."""
    whole = _fmt_block(lang, code)
    if len(whole) <= HTML_LIMIT:
        return [whole]
    return _split_html_fragment(whole)


def split_llm_answer(text: str, max_parts: int = 12) -> list[str]:
    """Длинный ответ -> несколько валидных HTML-сообщений (лимит Telegram 4096)."""
    raw: list[str] = []
    pos = 0
    for m in CODE_BLOCK_RE.finditer(text):
        if text[pos : m.start()].strip():
            raw.extend(_split_plain(text[pos : m.start()]))
        raw.extend(_split_block(m.group(1) or "", m.group(2)))
        pos = m.end()
    if text[pos:].strip():
        raw.extend(_split_plain(text[pos:]))

    merged: list[str] = []
    for p in raw:
        if merged and len(merged[-1]) + len(p) + 2 <= HTML_LIMIT:
            merged[-1] += "\n\n" + p
        else:
            merged.append(p)

    if len(merged) > max_parts:
        merged = merged[:max_parts]
        note = "\n\n" + html.escape(_tr("answer.truncated"))
        # Reserve room for the notice instead of appending it after a full
        # message.  The first fragment is already tag-balanced.
        room = max(1, HTML_LIMIT - len(note))
        shortened = _split_html_fragment(merged[-1], limit=room)
        merged[-1] = (shortened[0] if shortened else "") + note
    return merged or [_tr("answer.empty_plain")]


def _preview_html(result: str, limit: int = 800) -> str:
    """Короткое превью длинного ответа: теги не ломаются, код-блок закрывается."""
    cut = result[:limit]
    if cut.count("```") % 2:
        cut += "\n```"
    if len(result) > limit:
        cut += " …"
    return split_llm_answer(cut, max_parts=1)[0]


async def _follow_up(message: Message):
    """После ответа — выбор: продолжить / новый чат / панель чатов / меню."""
    language = _language_for(message.from_user.id) if getattr(message, "from_user", None) else None
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=_tr("menu.continue", language), callback_data="follow:stay")],
        [InlineKeyboardButton(text=_tr("menu.new_chat", language), callback_data="follow:new")],
        [InlineKeyboardButton(text=_tr("menu.menu", language), callback_data="menu")],
    ])
    try:
        await message.answer(_tr("follow.question", language), reply_markup=kb)
    except TelegramBadRequest:
        pass


def _strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s))


async def _edit_html(msg: Message, html_text: str):
    """edit_text с фолбэком: если Telegram не принял разметку — шлём простым текстом."""
    try:
        await msg.edit_text(html_text)
    except TelegramBadRequest:
        await msg.edit_text(_strip_tags(html_text)[:4000], parse_mode=None)


async def _send_html(message: Message, html_text: str):
    """answer с тем же фолбэком."""
    try:
        return await message.answer(html_text)
    except TelegramBadRequest:
        return await message.answer(_strip_tags(html_text)[:4000], parse_mode=None)


MODE_EMOJI = {"auto": "💬", "text": "💬", "code": "💻", "image": "🎨", "agent": "🤖"}
def status_line(user_row, language: str | None = None) -> str:
    tier = norm_tier(user_row["model"])
    t = config.TIERS[tier]
    if language is None and "language" in user_row.keys() and user_row["language"]:
        language = user_row["language"]
    try:
        chat = db.get_chat(db.get_current_chat(user_row["user_id"]))
        chat_str = chat["title"] if chat else "—"
    except Exception:
        chat_str = "—"
    try:
        mode = user_row["mode"] if "mode" in user_row.keys() else "text"
    except Exception:
        mode = "text"
    mode_key = mode if mode in ("auto", "text", "code", "image", "agent") else "text"
    return (
        f"{t['label']} {t['emoji']} · {chat_str} 📜"
        f" · {_tr('status.' + mode_key, language)} {MODE_EMOJI.get(mode, '💬')}"
    )


# ------------------------------------------------------------- ETA-таймер

def eta_seconds(mode: str, tier: str) -> int:
    base = {"text": 15, "code": 18, "image": 40, "photo": 45, "agent": 90}.get(mode, 20)
    if mode in ("text", "code"):
        base *= {"flash": 1.0, "neon": 1.6, "carbon": 2.2}.get(tier, 1.0)
    return int(base)


async def run_with_eta(status: Message, coro, total: int, label: str | None = None):
    """Вращает статус с обратным отсчётом, пока выполняется генерация."""
    label = label or _tr("status.thinking")
    task = asyncio.create_task(coro)
    t0 = time.monotonic()
    while True:
        done, _pending = await asyncio.wait({task}, timeout=5)
        if done:
            return task.result()
        elapsed = int(time.monotonic() - t0)
        left = max(0, total - elapsed)
        if left > 0:
            text = _tr("status.eta_remaining", label=label, seconds=left)
        else:
            text = _tr("status.finalizing", label=label)
        try:
            await status.edit_text(text)
        except TelegramBadRequest:
            pass


# ---------------------------------------------------------------------- старт

async def _show_language_picker(message: Message, current: str | None = None) -> None:
    if current and i18n.is_supported(current):
        text = f"{_tr('language.title', current)}\n{_tr('language.subtitle', current)}"
        keyboard = language_keyboard(current)
    else:
        text = FIRST_LANGUAGE_TEXT
        keyboard = language_keyboard()
    await message.answer(text, reply_markup=keyboard)


@router.message(Command("language", ignore_case=True))
async def cmd_language(message: Message, state: FSMContext):
    """Open the language picker; the next callback applies it immediately."""
    await state.clear()
    await _show_language_picker(message, db.get_user_language(message.from_user.id))


@router.message(Command("help", ignore_case=True))
async def cmd_help(message: Message):
    """Show the user guide without creating a chat or changing the current mode."""
    language = _language_for(message.from_user.id)
    await message.answer(_tr("guide.text", language), reply_markup=main_menu(language))


@router.callback_query(F.data.startswith("lang:"))
async def cb_language(cb: CallbackQuery, state: FSMContext):
    code = cb.data.split(":", 1)[1]
    if not i18n.is_supported(code):
        await cb.answer(_tr("common.error"), show_alert=True)
        return
    uid = cb.from_user.id
    previous_state = await state.get_data()
    db.set_language(uid, code)
    await _refresh_command_menu(cb, uid, code)
    row = db.ensure_user(uid)
    await state.clear()
    await state.set_state(Wait.prompt)
    await state.update_data(mode=row["mode"] if "mode" in row.keys() else "text")
    with i18n.use_language(code):
        changed = _tr("language.changed", code, language=i18n.language_name(code))
        prefix = _tr("start.invite", code) + "\n" if previous_state.get("access_granted") else ""
        text = f"{prefix}{changed}\n{status_line(row, code)}\n\n{_tr('menu.choose', code)}"
        try:
            await cb.message.edit_text(text, reply_markup=main_menu(code))
        except TelegramBadRequest:
            await cb.message.answer(text, reply_markup=main_menu(code))
    await cb.answer()


@router.message(CommandStart(ignore_case=True))
async def cmd_start(message: Message, state: FSMContext, command: CommandObject, bot: Bot):
    await state.clear()
    uid = message.from_user.id
    access_granted = False
    # Приватный режим: только новые/неодобренные пользователи проходят приглашение.
    if config.ACCESS_MODE == "private" and not _is_admin(uid) and not db.is_approved(uid):
        payload = (command.args or "").strip()
        if payload and db.redeem_invite(payload, uid):
            db.approve_user(uid)
            access_granted = True
        elif payload and payload == config.INVITE_CODE:
            db.approve_user(uid)
            access_granted = True
        elif config.ACCESS_SILENT:
            return  # чужой без кода: бот молчит, будто не существует
        else:
            await message.answer(i18n.PRIVATE_NOTICE)
            return
    # Create the launcher only if it is not pinned yet.  Repeated /start
    # commands reuse the existing pin instead of adding more messages.
    # This is best-effort and never blocks the normal /start response.
    try:
        await ensure_miniapp_pin(bot, uid)
    except Exception as exc:
        log.info("miniapp launcher on /start skipped for %s: %s", uid, exc)
    language = db.get_user_language(uid)
    if not i18n.is_supported(language):
        # Language is deliberately the first required step; no chat is created yet.
        if access_granted:
            await state.update_data(access_granted=True)
        await _show_language_picker(message)
        return
    await _refresh_command_menu(message, uid, language)
    row = db.ensure_user(uid)
    await message.answer(
        f"<b>ARMANI AI</b> · {_tr('start.hello', language, name=html.escape(message.from_user.first_name or ''))}\n"
        f"{status_line(row, language)}\n\n{_tr('menu.choose', language)}",
        reply_markup=main_menu(language),
    )



@router.message(Command("new", ignore_case=True))
async def cmd_new(message: Message, state: FSMContext):
    cid = db.create_chat(message.from_user.id)
    chat = db.get_chat(cid)
    _ART_LAST.pop(message.from_user.id, None)
    _ART_PHOTO.pop(message.from_user.id, None)  # /new = новый лист: ожидающее фото умирает (баг 27.12:
    # без очистки /new+Текст съедал вопрос как инструкцию правки старого фото)
    db.set_mode(message.from_user.id, "auto")
    await state.clear()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="auto")
    language = db.get_user_language(message.from_user.id)
    await message.answer(
        _tr("new.created", language, title=html.escape(chat["title"])),
        reply_markup=main_menu(language),
    )


@router.message(F.web_app_data)
async def on_web_app_data(message: Message, state: FSMContext):
    """Mini-app handoff for secure service setup; no credentials cross the web UI."""
    data = message.web_app_data.data if message.web_app_data else ""
    if data == "services":
        await state.clear()
        language = _language_for(message.from_user.id)
        await message.answer(
            _services_text(message.from_user.id, language),
            reply_markup=_services_kb(message.from_user.id),
        )
    elif data == "files":
        await cmd_files(message)


# ------------------------------------------------------- файлы агента

def _build_zip_bytes(user_id: int) -> tuple[bytes | None, int, int]:
    """ZIP всего workspace юзера. (байты|None, кол-во файлов, всего Б)."""
    import io as _io
    import zipfile as _zf
    from pathlib import Path as _P

    root = _P("/data/workspace") if _P("/data").is_dir() else _P("workspace")
    base = root / str(user_id)
    if not base.is_dir():
        return None, 0, 0
    files = [f for f in base.rglob("*") if f.is_file()]
    total = sum(f.stat().st_size for f in files)
    if not files or total > 45_000_000:
        return None, len(files), total
    buf = _io.BytesIO()
    with _zf.ZipFile(buf, "w", _zf.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, str(f.relative_to(base)))
    return buf.getvalue(), len(files), total


def _workspace_files(user_id: int) -> list:
    from pathlib import Path as _P

    root = _P("/data/workspace") if _P("/data").is_dir() else _P("workspace")
    base = root / str(user_id)
    if not base.exists():
        return []
    return sorted([f for f in base.rglob("*") if f.is_file()])[:15]


@router.message(Command("files", ignore_case=True))
async def cmd_files(message: Message):
    from pathlib import Path as _P

    language = _language_for(message.from_user.id)
    root = _P("/data/workspace") if _P("/data").is_dir() else _P("workspace")
    base = root / str(message.from_user.id)
    files = _workspace_files(message.from_user.id)
    if not files:
        await message.answer(_tr("files.empty", language))
        return
    total_kb = sum(f.stat().st_size for f in files) // 1024
    rows = [
        [InlineKeyboardButton(text=_tr("files.download_all", language), callback_data="zipall")],
    ]
    if (base / "index.html").is_file() and config.PUBLIC_URL:
        tok = db_helpers.ensure_site_token(message.from_user.id)
        rows.append([InlineKeyboardButton(
            text=_tr("files.open_site", language),
            url=f"{config.PUBLIC_URL}/site/{tok}",
        )])
    rows += [
        [InlineKeyboardButton(
            text=f"📄 {str(f.relative_to(base))} ({f.stat().st_size // 1024} {_tr('common.kb', language)})",
            callback_data=f"fl:{str(f.relative_to(base))}",
        )]
        for f in files
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=rows + [[InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")]])
    await message.answer(
        _tr("files.title", language, count=len(files), size=total_kb),
        reply_markup=kb,
    )


@router.callback_query(F.data == "runagent")
async def cb_runagent(cb: CallbackQuery, state: FSMContext):
    language = _language_for(cb.from_user.id)
    prompt = db_helpers.get_user_setting(cb.from_user.id, "pending_agent_prompt")
    db_helpers.delete_user_setting(cb.from_user.id, "pending_agent_prompt")
    if not prompt:
        await cb.answer(_tr("agent.task_missing", language), show_alert=True)
        return
    await cb.answer()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    row = db.ensure_user(cb.from_user.id)
    tier = norm_tier(row["model"])
    label = _tr("agent.working_label", language)
    status: Message = await cb.message.answer(_tr("agent.working", language, seconds=eta_seconds("agent", tier)))
    await _run_agent_task(cb.message, status, prompt, tier, label, uid=cb.from_user.id)


@router.callback_query(F.data == "noauth")
async def cb_noauth(cb: CallbackQuery, state: FSMContext):
    language = _language_for(cb.from_user.id)
    prompt = db_helpers.get_user_setting(cb.from_user.id, "pending_agent_prompt")
    db_helpers.delete_user_setting(cb.from_user.id, "pending_agent_prompt")
    if not prompt:
        await cb.answer(_tr("agent.task_missing", language), show_alert=True)
        return
    await cb.answer()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    row = db.ensure_user(cb.from_user.id)
    tier = norm_tier(row["model"])
    label = _tr("status.thinking", language)
    status: Message = await cb.message.answer(_tr("status.eta", language, label=label, seconds=15))
    await _run_text_task(cb.message, status, prompt, "text", row["memory"], tier, label, uid=cb.from_user.id)


@router.callback_query(F.data == "zipall")
async def cb_zipall(cb: CallbackQuery):
    language = _language_for(cb.from_user.id)
    data, n, total = await asyncio.to_thread(_build_zip_bytes, cb.from_user.id)
    if data is None:
        key = "files.archive_empty" if n == 0 else "files.archive_large"
        await cb.answer(_tr(key, language), show_alert=True)
        return
    from aiogram.types import BufferedInputFile

    await cb.answer()
    await cb.message.answer_document(
        BufferedInputFile(data, filename="armani-site.zip"),
        caption=_tr("files.archive_caption", language, count=n, size=total // 1024),
    )


@router.callback_query(F.data.startswith("fl:"))
async def cb_file(cb: CallbackQuery, bot: Bot):
    from pathlib import Path as _P

    from aiogram.types import FSInputFile

    rel = cb.data[3:]
    root = _P("/data/workspace") if _P("/data").is_dir() else _P("workspace")
    f = (root / str(cb.from_user.id) / rel).resolve()
    if not str(f).startswith(str((root / str(cb.from_user.id)).resolve())) or not f.is_file():
        await cb.answer(_tr("files.not_found", _language_for(cb.from_user.id)), show_alert=True)
        return
    await cb.answer()
    await cb.message.answer_document(FSInputFile(f), caption=f"📄 {rel}")


# Долговременная память управляется только в мини-апе.
# Telegram-команды и callback-обработчики памяти намеренно не зарегистрированы.


# ------------------------------------------------------- экспорт чата

@router.message(Command("export", ignore_case=True))
async def cmd_export(message: Message):
    import tempfile
    import webapp as webapp_mod

    uid = message.from_user.id
    language = i18n.normalize(_language_for(uid) or i18n.current_language())
    cid = db.get_current_chat(uid)
    chat_row = db.get_chat(cid)
    name = (chat_row["title"] if chat_row and chat_row["title"] else _tr("chat.default_name", language))[:60]
    history = db.get_history(uid, limit=200)
    if not history:
        await message.answer(_tr("export.empty", language))
        return
    rows: list[str] = []
    for m in history:
        if m["role"] == "user":
            rows.append(
                f'<div class="msg user"><div class="who">👤 {html.escape(_tr("chat.user", language))}</div>'
                f"<div>{html.escape(photos.render_history_labels((m.get('content') or '')[:4000], language))}</div></div>"
            )
        else:
            body = webapp_mod._answer_html(photos.render_history_labels((m.get("content") or "")[:8000], language))
            rows.append(f'<div class="msg bot"><div class="who">🤖 ARMANI</div><div>{body}</div></div>')
    page = (
        f"<!doctype html><html lang=\"{language}\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{html.escape(name)} — ARMANI AI</title><style>"
        "body{background:#0d0d0f;color:#e9e9ee;font:15px/1.55 -apple-system,'Segoe UI',Roboto,sans-serif;padding:16px}"
        ".top{text-align:center;margin:6px 0 18px}.top h1{font-size:17px;margin:0 0 3px}"
        ".top .sub{color:#8b8b94;font-size:12px}"
        ".msg{border-radius:14px;padding:11px 13px;margin:0 0 10px;max-width:92%}"
        ".msg.user{background:#25204a;margin-left:auto}"
        ".msg.bot{background:#16161a;border:1px solid #26262c}"
        ".who{font-size:11px;color:#8b8b94;margin-bottom:5px;letter-spacing:.06em}"
        ".msg div div{word-wrap:break-word}"
        "p{margin:0 0 8px}h2,h3{margin:10px 0 6px}code{background:#23232b;border-radius:5px;padding:1px 5px}"
        "pre{background:#191920;border:1px solid #26262c;border-radius:10px;padding:10px;overflow-x:auto}"
        "table{border-collapse:collapse}td,th{border:1px solid #2c2c34;padding:4px 8px}"
        "</style></head><body>"
        f'<div class="top"><h1>{html.escape(name)}</h1>'
        f'<div class="sub">{html.escape(_tr("export.subtitle", language, count=len(history)))}</div></div>'
        + "".join(rows) + "</body></html>"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(page)
        path = f.name
    from aiogram.types import FSInputFile

    await message.answer_document(
        FSInputFile(path, filename=f"armani-{name.replace(' ', '_')[:30]}.html"),
        caption=_tr("export.caption", language, name=html.escape(name)),
    )


@router.message(Command("cancel", ignore_case=True))
async def cmd_cancel(message: Message, state: FSMContext):
    data = await state.get_data()
    return_to_agent = bool(data.get("return_to_agent"))
    language = db.get_user_language(message.from_user.id)
    if return_to_agent:
        await _dismiss_agent_github_offer(message, state, getattr(message, "bot", None))
        await state.clear()
        await state.set_state(Wait.prompt)
        await state.update_data(
            mode="agent", agent_github_prompt=False, agent_github_prompt_message_id=None,
        )
        db.set_mode(message.from_user.id, "agent")
        text = _tr("cancel.done", language) + "\n\n" + _tr("agent.github_cancelled", language)
    else:
        await state.clear()
        text = _tr("cancel.done", language)
    await message.answer(text, reply_markup=main_menu(language))


# ---------------------------------------------------------------------- меню

@router.callback_query(F.data == "language")
async def cb_language_menu(cb: CallbackQuery):
    await _show_language_picker(cb.message, db.get_user_language(cb.from_user.id))
    await cb.answer()


@router.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    row = db.ensure_user(cb.from_user.id)
    language = db.get_user_language(cb.from_user.id)
    try:
        await cb.message.edit_text(
            f"{status_line(row, language)}\n\n{_tr('menu.choose', language)}",
            reply_markup=main_menu(language),
        )
    except TelegramBadRequest:
        await cb.message.answer(_tr("menu.main", language), reply_markup=main_menu(language))
    await cb.answer()


@router.callback_query(F.data == "menu:new")
async def cb_menu_new(cb: CallbackQuery, state: FSMContext):
    """New Chat stays in the Telegram menu; History remains in the mini-app."""
    cid = db.create_chat(cb.from_user.id)
    chat = db.get_chat(cid)
    _ART_LAST.pop(cb.from_user.id, None)
    _ART_PHOTO.pop(cb.from_user.id, None)
    db.set_mode(cb.from_user.id, "auto")
    await state.clear()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="auto")
    language = _language_for(cb.from_user.id)
    await cb.answer()
    text = _tr("new.created", language, title=html.escape(chat["title"]))
    try:
        await cb.message.edit_text(text, reply_markup=main_menu(language))
    except TelegramBadRequest:
        await cb.message.answer(text, reply_markup=main_menu(language))


@router.callback_query(F.data == "menu:cancel")
async def cb_menu_cancel(cb: CallbackQuery, state: FSMContext):
    """Cancel the pending input without removing the other menu commands."""
    _ART_LAST.pop(cb.from_user.id, None)
    _ART_PHOTO.pop(cb.from_user.id, None)
    await state.clear()
    language = _language_for(cb.from_user.id)
    await cb.answer(_tr("cancel.done", language))
    try:
        await cb.message.edit_text(_tr("menu.main", language), reply_markup=main_menu(language))
    except TelegramBadRequest:
        await cb.message.answer(_tr("menu.main", language), reply_markup=main_menu(language))


@router.callback_query(F.data == "follow:stay")
async def cb_follow_stay(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.set_state(Wait.prompt)
    if "mode" not in data:
        await state.update_data(mode="auto")
    await cb.answer(_tr("follow.continue"))
    try:
        await cb.message.delete()  # убираем выбор, чтобы не мусорить
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "follow:new")
async def cb_follow_new(cb: CallbackQuery, state: FSMContext):
    cid = db.create_chat(cb.from_user.id)
    _ART_LAST.pop(cb.from_user.id, None)
    _ART_PHOTO.pop(cb.from_user.id, None)
    db.set_mode(cb.from_user.id, "auto")
    await state.clear()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="auto")
    language = db.get_user_language(cb.from_user.id)
    await cb.answer(_tr("follow.created", language))
    try:
        await cb.message.edit_text(_tr("follow.created_message", language))
    except TelegramBadRequest:
        pass


# ------------------------------------------------------- модель (Flash/Neon/Carbon)

def _tier_status_label(tier: str) -> str:
    t, emoji, menu_mult = _tier_menu_parts(tier)
    suffix = f" ({menu_mult})" if menu_mult else ""
    return f"{t['label']} {emoji}{suffix}"


def _tier_description(tier: str, language: str | None = None) -> str:
    return _tr(f"tier.{tier}.desc", language) or config.TIERS[tier]["desc"]


def _carbon_password_valid(value: str) -> bool:
    expected = config.CARBON_PASSWORD
    if not expected:
        return False
    return secrets.compare_digest(value.strip().encode(), expected.encode())


@router.callback_query(F.data == "models")
async def cb_models(cb: CallbackQuery):
    row = db.ensure_user(cb.from_user.id)
    tier = norm_tier(row["model"])
    language = db.get_user_language(cb.from_user.id)
    text = _tr(
        "models.title", language,
        tier=_tier_status_label(tier), description=_tier_description(tier, language),
    )
    try:
        await cb.message.edit_text(text, reply_markup=models_keyboard(tier, language))
    except TelegramBadRequest:
        await cb.message.answer(text, reply_markup=models_keyboard(tier, language))
    await cb.answer()


@router.callback_query(F.data.startswith("setmodel:"))
async def cb_setmodel(cb: CallbackQuery, state: FSMContext):
    tier = cb.data.split(":", 1)[1]
    language = _language_for(cb.from_user.id)
    if tier not in config.TIERS:
        await cb.answer(_tr("models.unknown", language), show_alert=True)
        return
    if tier == "carbon":
        if not config.CARBON_PASSWORD:
            await cb.answer(_tr("models.carbon_unavailable", language), show_alert=True)
            return
        await state.clear()
        await state.set_state(CarbonPassword.code)
        prompt = _tr("models.carbon_prompt", language)
        try:
            await cb.message.edit_text(prompt, reply_markup=return_kb(language))
        except TelegramBadRequest:
            await cb.message.answer(prompt, reply_markup=return_kb(language))
        await cb.answer(_tr("common.loading", language))
        return
    db.set_model(cb.from_user.id, tier)
    t = config.TIERS[tier]
    try:
        await cb.message.edit_text(
            _tr(
                "models.changed", language,
                tier=_tier_status_label(tier), description=_tier_description(tier, language),
            ),
            reply_markup=models_keyboard(tier, language),
        )
    except TelegramBadRequest:
        pass
    await cb.answer(_tr("models.selected", language, tier=t["label"], emoji=t["emoji"]))


@router.message(CarbonPassword.code)
async def on_carbon_password(message: Message, state: FSMContext):
    """Принимаем пароль отдельным FSM-состоянием, никогда не показываем его в ответе."""
    language = _language_for(message.from_user.id)
    value = (message.text or "").strip()
    if not value:
        await message.answer(_tr("models.password_empty", language))
        return
    if not _carbon_password_valid(value):
        await message.answer(_tr("models.password_invalid", language))
        return
    await state.clear()
    db.set_model(message.from_user.id, "carbon")
    # По возможности убираем сообщение с паролем из ленты; запрет Telegram не ломает вход.
    try:
        await message.delete()
    except Exception:
        pass
    t = config.TIERS["carbon"]
    await message.answer(
        _tr(
            "models.unlocked", language,
            tier=t["label"], description=_tier_description("carbon", language),
        ),
        reply_markup=models_keyboard("carbon", language),
    )


# ------------------------------------------------------------- история (чаты)

@router.callback_query(F.data == "history")
async def cb_history(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    db.ensure_user(cb.from_user.id)
    language = _language_for(cb.from_user.id)
    current = db.get_chat(db.get_current_chat(cb.from_user.id))
    title = html.escape(current["title"]) if current else "—"
    try:
        await cb.message.edit_text(
            _tr("history.title", language, title=title),
            reply_markup=history_keyboard(cb.from_user.id, language),
        )
    except TelegramBadRequest:
        await cb.message.answer(
            _tr("history.fallback", language),
            reply_markup=history_keyboard(cb.from_user.id, language),
        )
    await cb.answer()


@router.callback_query(F.data == "chatnew")
async def cb_chatnew(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    cid = db.create_chat(cb.from_user.id)
    chat = db.get_chat(cid)
    _ART_LAST.pop(cb.from_user.id, None)
    _ART_PHOTO.pop(cb.from_user.id, None)
    db.set_mode(cb.from_user.id, "auto")
    await state.set_state(Wait.prompt)
    await state.update_data(mode="auto")
    language = _language_for(cb.from_user.id)
    await cb.answer(_tr("history.created", language))
    try:
        await cb.message.edit_text(
            _tr("history.created_message", language, title=html.escape(chat["title"])),
            reply_markup=history_keyboard(cb.from_user.id, language),
        )
    except TelegramBadRequest:
        pass

async def cb_chatopen(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    chat_id = int(cb.data.split(":", 1)[1])
    chat = db.get_chat(chat_id)
    language = _language_for(cb.from_user.id)
    if not chat or chat["user_id"] != cb.from_user.id:
        await cb.answer(_tr("history.not_found", language), show_alert=True)
        return
    db.set_current_chat(cb.from_user.id, chat_id)
    db.set_mode(cb.from_user.id, "auto")
    await state.set_state(Wait.prompt)
    await state.update_data(mode="auto")
    await cb.answer(_tr("history.opened", language, title=chat["title"]))
    try:
        await cb.message.edit_text(
            _tr("history.opened_message", language, title=html.escape(chat["title"])),
            reply_markup=history_keyboard(cb.from_user.id, language),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("chatren:"))
async def cb_chatren(cb: CallbackQuery, state: FSMContext):
    chat_id = int(cb.data.split(":", 1)[1])
    await state.set_state(ChatRename.input)
    await state.update_data(chat_id=chat_id)
    await cb.message.answer(_tr("history.rename_prompt", _language_for(cb.from_user.id)))
    await cb.answer()


@router.message(ChatRename.input)
async def on_chat_rename(message: Message, state: FSMContext):
    language = _language_for(message.from_user.id)
    text = (message.text or "").strip()
    if not text:
        await message.answer(_tr("history.rename_empty", language))
        return
    data = await state.get_data()
    db.rename_chat(message.from_user.id, data["chat_id"], text)
    await state.clear()
    await message.answer(
        _tr("history.renamed", language, title=html.escape(text[:60])),
        reply_markup=main_menu(language),
    )


@router.callback_query(F.data.startswith("chatdel:"))
async def cb_chatdel(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    chat_id = int(cb.data.split(":", 1)[1])
    db.delete_chat(cb.from_user.id, chat_id)
    language = _language_for(cb.from_user.id)
    await cb.answer(_tr("history.deleted", language))
    try:
        await cb.message.edit_text(
            _tr("history.deleted_message", language),
            reply_markup=history_keyboard(cb.from_user.id, language),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("chatshare:"))
async def cb_chatshare(cb: CallbackQuery, bot: Bot):
    chat_id = int(cb.data.split(":", 1)[1])
    chat = db.get_chat(chat_id)
    language = _language_for(cb.from_user.id)
    if not chat or chat["user_id"] != cb.from_user.id:
        await cb.answer(_tr("history.not_found", language), show_alert=True)
        return
    txt = db.chat_export_text(chat_id)
    doc = BufferedInputFile(txt.encode("utf-8"), filename=f"chat-{chat_id}.txt")
    await bot.send_document(cb.from_user.id, document=doc, caption=f"📜 {chat['title']}")
    if config.WEBAPP_READY:
        url = f"{config.PUBLIC_URL}/chat/{chat['share_token']}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=_tr("history.open_page", language), url=url)
        ]])
        await cb.message.answer(_tr("history.share_prompt", language), reply_markup=kb)
    await cb.answer()


# ------------------------------------------------------------- выбор режима


def _github_linked(user_id: int) -> bool:
    """GitHub is optional for Agent; only a saved PAT enables its tools."""
    return bool(db_helpers.get_user_setting(user_id, "github_pat"))


def _agent_github_prompt_kb(language: str | None = None) -> InlineKeyboardMarkup:
    """A non-blocking offer: the next normal message still goes to Agent."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=_tr("agent.github_link", language),
            callback_data="agent:github_link",
        )],
        [InlineKeyboardButton(
            text=_tr("agent.github_continue", language),
            callback_data="agent:github_continue",
        )],
        [InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")],
    ])


async def _dismiss_agent_github_offer(
    message: Message, state: FSMContext, bot: Bot | None = None,
) -> None:
    """Remove the old offer when the user starts an Agent task directly."""
    data = await state.get_data()
    if not data.get("agent_github_prompt"):
        return
    prompt_id = data.get("agent_github_prompt_message_id")
    await state.update_data(
        agent_github_prompt=False, agent_github_prompt_message_id=None,
    )
    if not prompt_id:
        return
    target_bot = bot or getattr(message, "bot", None)
    if target_bot is None:
        return
    language = _language_for(message.from_user.id)
    chat_id = getattr(getattr(message, "chat", None), "id", message.from_user.id)
    try:
        await target_bot.edit_message_text(
            chat_id=chat_id,
            message_id=prompt_id,
            text=_tr("mode.agent", language),
            reply_markup=return_kb(language),
        )
    except Exception as exc:
        # A deleted/old menu message must never block the actual Agent task.
        log.info("agent GitHub offer dismissal skipped: %s", exc)


async def _resume_agent_without_github(cb: CallbackQuery, state: FSMContext) -> None:
    """Leave the optional offer without changing the Agent into a text chat."""
    language = _language_for(cb.from_user.id)
    await state.clear()
    await state.set_state(Wait.prompt)
    await state.update_data(
        mode="agent", agent_github_prompt=False, agent_github_prompt_message_id=None,
    )
    db.set_mode(cb.from_user.id, "agent")
    text = _tr("mode.agent", language)
    try:
        await cb.message.edit_text(text, reply_markup=return_kb(language))
    except TelegramBadRequest:
        await cb.message.answer(text, reply_markup=return_kb(language))
    await cb.answer()


@router.callback_query(F.data == "agent:github_continue")
async def cb_agent_github_continue(cb: CallbackQuery, state: FSMContext):
    await _resume_agent_without_github(cb, state)


@router.callback_query(F.data == "agent:github_link")
async def cb_agent_github_link(cb: CallbackQuery, state: FSMContext):
    """Open the existing PAT flow, remembering that Agent should be restored."""
    language = _language_for(cb.from_user.id)
    if _github_linked(cb.from_user.id):
        await cb.answer(_tr("agent.github_already_linked", language), show_alert=True)
        return
    await state.set_state(ServiceToken.input)
    await state.update_data(service="github", return_to_agent=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=_tr("service.github_open", language), url=GITHUB_TOKEN_URL,
        )],
        [InlineKeyboardButton(
            text=_tr("agent.github_continue", language),
            callback_data="agent:github_continue",
        )],
        [InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")],
    ])
    text = (
        f"{_tr('service.github_desc', language)}\n\n"
        + _tr("service.send_value", language)
    )
    try:
        await cb.message.edit_text(text, reply_markup=kb)
        instruction_message = cb.message
    except TelegramBadRequest:
        instruction_message = await cb.message.answer(text, reply_markup=kb)
    await state.update_data(
        agent_github_prompt_message_id=getattr(
            instruction_message, "message_id", getattr(cb.message, "message_id", None),
        ),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("mode:"))
async def cb_mode(cb: CallbackQuery, state: FSMContext):
    requested_mode = cb.data.split(":", 1)[1]
    language = _language_for(cb.from_user.id)
    if requested_mode not in MODE_INFO:
        await cb.answer(_tr("mode.unknown", language), show_alert=True)
        return
    # Old Text/Code/Image keyboards now lead to the same unified chat.
    mode = "auto" if requested_mode in ("text", "code", "image") else requested_mode
    if mode != "image":
        _ART_LAST.pop(cb.from_user.id, None)  # смена режима = контекст правки закрыт
        _ART_PHOTO.pop(cb.from_user.id, None)
        await state.update_data(art_photo_ready=None)
    await state.set_state(Wait.prompt)
    await state.update_data(mode=mode)
    db.set_mode(cb.from_user.id, mode)
    show_github_offer = mode == "agent" and not _github_linked(cb.from_user.id)
    if show_github_offer:
        # This is shown only on an explicit Agent selection.  The FSM remains
        # Wait.prompt, so the user can ignore the offer and send a task directly.
        await state.update_data(agent_github_prompt=True, agent_github_prompt_message_id=None)
        text = _tr("agent.github_prompt", language)
        kb = _agent_github_prompt_kb(language)
    else:
        await state.update_data(
            agent_github_prompt=False, agent_github_prompt_message_id=None,
        )
        text = _tr(f"mode.{mode}", language)
        kb = return_kb(language)
    try:
        await cb.message.edit_text(text, reply_markup=kb)
        prompt_message = cb.message
    except TelegramBadRequest:
        prompt_message = await cb.message.answer(text, reply_markup=kb)
    if show_github_offer:
        await state.update_data(
            agent_github_prompt_message_id=getattr(
                prompt_message, "message_id", getattr(cb.message, "message_id", None),
            ),
        )
    await cb.answer()


# ------------------------------------------------------------- утилиты фото

from providers.qwen import _shrink_for_vision  # сжатие ≤1280px JPEG: и в пуле, и до отправки
from imagetools import remove_bg, enhance_image  # бесплатные инструменты изображений


async def _download_photo_message(message: Message, bot: Bot) -> bytes:
    photo = message.photo[-1]
    buf = await bot.download(photo, destination=None)
    return buf.getvalue() if hasattr(buf, "getvalue") else buf.read()


async def _send_picture(message: Message, status: Message, img_bytes: bytes, model: str, caption: str):
    photo = BufferedInputFile(img_bytes, filename="armani.jpg")
    await status.delete()
    await message.answer_photo(photo=photo, caption=f"{html.escape(caption[:150])} · {model}")


_TOOL_ICON = {
    "web_search": "🔍", "web_fetch": "🌐", "run_python": "🐍", "files": "📁",
    "deep_research": "🔎",
    "notes": "🗒", "docs": "📄", "gdrive": "📦", "github": "🐙", "gmail": "📧",
    "calculate": "🧮", "draw_image": "🎨", "price_compare": "🏷",
}


def _fmt_steps(steps: list[str], language: str | None = None) -> list[str]:
    """Шаги агента → компактный читаемый лог без сырых URL и каш."""
    language = language or i18n.current_language()
    out: list[str] = []
    fails: list[str] = []
    for s in steps:
        tool = s.split("(", 1)[0].strip()
        low = s.lower()
        icon = _TOOL_ICON.get(tool, "⚙️")
        # Detect failures in every UI language; source absence is a normal result.
        bad_words = {
            "ru": ("ошибка инструмента", "не удался", "заблокиров", "капч"),
            "en": ("tool error", "failed", "blocked", "captcha"),
            "zh": ("工具错误", "失败", "被阻止", "验证码"),
        }.get(i18n.normalize(language), ())
        bad = any(w in low for w in (
            *bad_words, "crash", "403", "422", "424", "429", "timeout",
            "error:", "failed:", "错误：", "⚠️",
        ))
        if bad:
            fails.append(tool)
            continue
        m_url = re.search(r"https?://([^/\s)]+)", s)
        domain = m_url.group(1)[:40] if m_url else ""
        if tool in ("web_fetch", "web_search", "deep_research"):
            line = f"{tool} → {domain}" if domain and tool == "web_fetch" else tool
            absent_words = {
                "ru": ("не найдено", "не наш", "источников не найдено"),
                "en": ("not found", "no sources found"),
                "zh": ("未找到", "没有找到", "未找到来源"),
            }.get(i18n.normalize(language), ())
            if any(w in low for w in absent_words):
                line += " → " + _tr("agent.sources_not_found", language)
        else:
            line = re.sub(r"https?://\S+", "", s)
            line = re.sub(r"\s{2,}", " ", line).strip()
        out.append(f"{icon} {line[:80]}")
    if fails:
        uniq = sorted(set(fails))
        out.append(_tr("agent.partial", language, tools=", ".join(uniq)))
    return out[-6:]


def _ws_snapshot(uid: int) -> tuple[int, float]:
    """(кол-во файлов, mtime index.html) до задачи — для честного «Проект готов»."""
    from pathlib import Path as _P

    base = agent_mod.WORKSPACE / str(uid)
    files = [f for f in base.rglob("*") if f.is_file()] if base.is_dir() else []
    idx = base / "index.html"
    return len(files), idx.stat().st_mtime if idx.is_file() else 0.0


async def _safe_edit(status: Message, text: str, kb=None) -> None:
    """Последовательное редактирование статуса без падений и без гонок."""
    try:
        if kb:
            await status.edit_text(text, reply_markup=kb)
        else:
            await status.edit_text(text)
    except TelegramBadRequest:
        pass
    except Exception as e:
        log.warning("safe_edit fail: %s", e)


# Сложные задачи: решение задач/уравнений, код и отладка, эссе/курсовые,
# алгоритмы, презентации, «напиши программу/стих» — тут бесплатные модели
# проседают, платим за результат (решение юзера 25.12).
_HARD_TASK_RE = re.compile(
    r"(реши|задач|уравнени|вычисли|докажи|проанализ|эссе|сочинени|курсов|диплом|реферат"
    r"|презентац|алгоритм|програ|отлад|регулярн|диаграмм|моделирован)"
    r"|(напиши\w*\s+(код|программ|скрипт|бот|функци|парсер|запрос|компонент|сайт|тест|стих|песн))"
    r"|(\b(python|javascript|typescript|sql|html|css|react|docker|regex)\b)"
    r"|((?:ios|айос|андроид|android|windows|виндовс|macos|макос|ipados|watchos|harmonyos)"
    r"[^.\n]{0,40}?\d)"
    r"|((?:последняя|актуальная|новая|свежая)\s+верси|стоит\s+ли\s+(?:кач|обнов|став|перех)"
    r"|обнови\w*\s+(?:до|на))"
    r"|(дай\s+текст|текст\s+(?:стих|песн)|стихотворени|цитаты?\s+из|дословно)",
    re.IGNORECASE,
)


def _escalate_tier(prompt: str, tier: str) -> str:
    """Select Carbon before a hard task; never use a fallback chain.

    This is the existing deliberate tier-selection behavior, not a provider
    failover. Once selected, Carbon has exactly one fixed CheapToken route.
    """
    if tier in ("flash", "neon") and (_HARD_TASK_RE.search(prompt) or len(prompt) > 700):
        return "carbon"
    return tier


def _stream_preview(acc: str) -> str:
    """Живой превью-текст для стриминга: тот же санитайзер, что и финальный ответ.
    Сырой markdown-жирный убираем, недописанную на середине генерации формулу
    (незакрытые \\[ / $$) не показываем — вместо неё ▌ (баг 25.12, скрин IMG_2505)."""
    try:
        s, _tok = _fractions_stash(acc, "telegram")
        s = _math_to_unicode(s)
    except Exception:
        s = acc
    s = s[:3800]
    s = re.sub(r"\*{1,2}", "", s)  # **жирный** в превью выглядит мусором
    if s.count("\\[") > s.count("\\]"):
        s = s[: s.rfind("\\[")]  # формула ещё пишется — не показываем половину
    if s.count("$$") % 2:
        s = s[: s.rfind("$$")]
    return s + " ▌"


async def _run_text_task(message: Message, status: Message, prompt: str, mode: str, memory: str, tier: str, label: str, uid: int | None = None):
    """Полный текстовый цикл: запрос -> СТРИМ (живой набор по мере генерации)
    -> история -> доставка. Срыв стрима (в т.ч. на середине) → надёжный
    non-stream retry on the same fixed route. Hard tasks may select fixed Carbon."""
    uid = uid or message.from_user.id
    tier = _escalate_tier(prompt, tier)
    last_edit = 0.0

    def on_chunk(acc: str) -> None:
        nonlocal last_edit
        now = time.monotonic()
        if now - last_edit < 1.6:  # троттлинг правок: Telegram не любит частые edit
            return
        last_edit = now
        asyncio.create_task(_safe_edit(status, _stream_preview(acc) + " ▌"))

    try:
        result = await chat_stream(
            prompt, mode=mode, memory=memory, history=db.get_history(uid), tier=tier,
            on_chunk=on_chunk,
        )
    except (ProviderError, ProviderNotConfigured):
        result = await run_with_eta(
            status,
            chat(prompt, mode=mode, memory=memory, history=db.get_history(uid), tier=tier),
            total=eta_seconds(mode, tier),
            label=label,
        )
    db.add_history(uid, "user", prompt)
    db.add_history(uid, "assistant", result)
    asyncio.create_task(_autoname_chat(uid, prompt))
    try:
        await _deliver_llm(message, status, prompt, result, uid)
    except Exception as e:
        log.warning("deliver fail: %s", e)
        try:
            await message.answer(html.escape((result or _tr("answer.empty"))[:3500]))
        except Exception:
            pass
    await _follow_up(message)


async def _run_agent_task(message: Message, status: Message, prompt: str, tier: str, label: str, uid: int | None = None):
    """Полный агентный цикл: задача -> шаги -> финал на отдельном Terra-маршруте."""
    uid = uid or message.from_user.id
    language = _language_for(uid) or i18n.current_language()
    # Agent mode has its own route; user Flash/Neon/Carbon selections stay intact.
    tier = "agent"
    snap = _ws_snapshot(uid)
    try:
        result, steps = await run_with_eta(
            status,
            agent_mod.run_agent(prompt, db.get_history(uid, limit=16), tier, uid),
            total=eta_seconds("agent", tier),
            label=label,
        )
    except Exception as e:
        log.warning("agent crash: %s", e)
        result, steps = _tr("agent.failed", error=type(e).__name__), []
    result = result or _tr("agent.empty")
    db.add_history(uid, "user", f"[агент] {prompt}")
    db.add_history(uid, "assistant", result)
    if steps:
        await _safe_edit(status, _tr("agent.how", language) + "\n".join(f"▸ {s}" for s in _fmt_steps(steps[-12:], language)))
        await asyncio.sleep(0.3)  # Telegram применяет правки по порядку
    try:
        await _deliver_llm(message, status, _tr("agent.request_prefix", language) + prompt, result, uid)
    except Exception as e:
        log.warning("deliver fail: %s", e)
        try:
            await message.answer(html.escape(result[:3500]))
        except Exception:
            pass
    # «Проект готов» ТОЛЬКО если файлы реально изменились в этой задаче
    snap2 = _ws_snapshot(uid)
    if (snap2[0] > snap[0] or (snap[1] and snap2[1] > snap[1])):
        tok = db_helpers.ensure_site_token(uid)
        await message.answer(
            _tr("agent.project_updated"),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=_tr("agent.open_site"), url=f"{config.PUBLIC_URL}/site/{tok}"),
                InlineKeyboardButton(text=_tr("agent.download_archive"), callback_data="zipall"),
            ]]),
        )
    await _follow_up(message)


def _auto_profile(user_id: int, text: str) -> list[str]:
    """Извлечь память только из текста самого пользователя, без истории и модели."""
    try:
        return memory_mod.remember_explicit(user_id, text)
    except Exception as exc:
        log.warning("memory extraction failed: %s", exc)
        return []


async def _deliver_llm(message: Message, status: Message, request: str, result: str, user_id: int):
    """Короткий ответ — одним сообщением в чат.
    Длинный — одно сообщение с превью + кнопка «Полный ответ»: мини-приложение
    открывается внутри Telegram, там запрос, весь ответ и копирование."""
    rid = db.save_long_answer(user_id, request, result)
    parts = split_llm_answer(result)

    if config.WEBAPP_READY and len(parts) > 1:
        preview = _preview_html(result)
        url = f"{config.PUBLIC_URL}/app/{rid}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=_tr("answer.full"), web_app=WebAppInfo(url=url))
        ]])
        try:
            await status.edit_text(
                preview + "\n\n<i>" + _tr("answer.long") + "</i>",
                reply_markup=kb,
            )
            return
        except TelegramBadRequest:
            pass  # фолбэк ниже: разрежем в чат

    await _edit_html(status, parts[0])
    for p in parts[1:]:
        await asyncio.sleep(0.35)
        await _send_html(message, p)


# ---------------------------------------------------- фото-потоки (анализ/арт)

# Фото, ждущее текстовой инструкции (режим Картинка, фото пришло без подписи).
# uid -> (байты ≤1280px JPEG, monotonic-время). TTL 10 минут (баг 25.12:
# art_photo_ready ставился, но нигде не читался — инструкция уходила в чат).
_ART_PHOTO: dict[int, tuple[bytes, float]] = {}


def _art_photo_put(uid: int, data) -> None:
    """Фото/альбом, ждущие текстовой инструкции. data — bytes или список bytes."""
    now = time.monotonic()
    for k in [k for k, (_, t) in _ART_PHOTO.items() if now - t > 600]:
        _ART_PHOTO.pop(k, None)
    _ART_PHOTO[uid] = ((data if isinstance(data, list) else [data]), now)


# Последний результат перерисовки («Картинка» помнит контекст, одобрено юзером):
# следующая текстовая инструкция («И фотореализма добавь») продолжает правку.
_ART_LAST: dict[int, tuple[bytes, float]] = {}


def _art_last_put(uid: int, data: bytes) -> None:
    now = time.monotonic()
    for k in [k for k, (_, t) in _ART_LAST.items() if now - t > 1800]:
        _ART_LAST.pop(k, None)
    _ART_LAST[uid] = (data, now)


# --- бесплатные инструменты изображений (аналог утилит «списка», урок 21) ---
_TOOL_BG_RE = re.compile(
    r"(убр\w*\s+(этот\s+)?фон|убер\w*\s+(этот\s+)?фон|удал\w*\s+(этот\s+)?фон|без\s+фона|выреж\w*|"
    r"сдела\w*\s+прозрачн\w*|прозрачн\w*\s+фон|фон\s+прозрачн)", re.IGNORECASE)
_TOOL_UP_RE = re.compile(
    r"(улучш\w*|повыс\w*\s+качеств|апскейл|upscale|сдела\w*\s+четче|детализ|"
    r"увелич\w*\s+(разрешен\w*|качеств\w*))", re.IGNORECASE)

# Глаголы правки фото: ими отличаем инструкцию «вставь 1 фото…» от вопроса
_EDIT_CMD_RE = re.compile(
    r"(встав|замени|перерис|передел|перенес|поменя|исправ|убери|убрал|удал|добав|налож|"
    r"улучш|сдела|отредактир|обои|сочнее|четче|ярче)", re.IGNORECASE)


def _auto_mode(prompt: str, *, photo: bool = False, image_context: bool = False) -> str:
    """Choose the concrete pipeline for one prompt without locking the chat mode."""
    text = (prompt or "").strip()
    if _IMAGE_INTENT_RE.search(text):
        return "image"
    if _CODE_INTENT_RE.search(text):
        return "code"
    if (photo or image_context) and _EDIT_CMD_RE.search(text):
        return "image"
    return "text"


def _tool_kb(language: str | None = None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=_tr("photo.enhance", language), callback_data="imgtool:up"),
        InlineKeyboardButton(text=_tr("photo.remove_bg", language), callback_data="imgtool:bg"),
    ]])


def _pick_insert_photo(instr: str, photos: list[bytes]) -> int:
    """Номер фото из инструкции («вставь 1 фото…») → индекс; без номера/кривого — 0."""
    m = re.search(r"(\d+)\s*(?:-?го\s+)?(?:фото|фотк|картинк|снимок|изображени)", (instr or "").lower())
    if m:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(photos):
            return idx
    return 0


async def _run_photo_tool(message: Message, uid: int, kind: str, data: bytes) -> None:
    """Выполняет инструмент и отправляет результат (PNG-документом для альфы)."""
    language = _language_for(uid)
    status: Message = await message.answer(
        _tr("photo.bg_working" if kind == "bg" else "photo.up_working", language)
    )
    if kind == "bg":
        out = await asyncio.to_thread(remove_bg, data)
        if not out:
            await status.edit_text(_tr("photo.bg_failed", language))
            return
        await status.delete()
        await message.answer_document(
            BufferedInputFile(out, filename="transparent.png"),
            caption=_tr("photo.bg_done", language),
            reply_markup=_tool_kb(language),
        )
    else:
        out = await asyncio.to_thread(enhance_image, data)
        await status.delete()
        await message.answer_photo(
            BufferedInputFile(out, filename="enhanced.jpg"),
            caption=_tr("photo.up_done", language),
            reply_markup=_tool_kb(language),
        )
    _art_last_put(uid, out)  # результат доступен следующему инструменту/правке


# Telegram присылает альбом (media_group) как НЕСКОЛЬКО сообщений, подпись —
# только на одном (баг 26.12: «Фото получено…» на первом фото, генерация —
# с половиной набора). Буферизуем по media_group_id и обрабатываем целиком.
_ALBUMS: dict[str, tuple[list[bytes], list[Message], float]] = {}


async def _album_add(message: Message, bot: Bot, state: FSMContext) -> None:
    key = f"{message.from_user.id}:{message.media_group_id}"
    raw = await _download_photo_message(message, bot)
    entry = _ALBUMS.get(key)
    if entry is None:
        entry = ([], [], 0.0)
        _ALBUMS[key] = entry
        asyncio.create_task(_album_flush(key, bot, state))
    entry[0].append(raw)
    entry[1].append(message)


async def _album_flush(key: str, bot: Bot, state: FSMContext) -> None:
    await asyncio.sleep(1.4)  # ждём остальные фото альбома
    entry = _ALBUMS.pop(key, None)
    if not entry:
        return
    raw_list, msgs, _ = entry
    uid = msgs[0].from_user.id
    caption = next((m.caption for m in msgs if m.caption), "").strip()
    rep_msg = next((m for m in msgs if m.caption), msgs[0])
    photos = [_shrink_for_vision(b) for b in raw_list]
    row = db.ensure_user(uid)
    mode = (await state.get_data()).get("mode") or db.get_mode(uid)

    if not caption:
        if mode == "image":
            _art_photo_put(uid, photos)
            await rep_msg.answer(_tr("photo.received", _language_for(uid), count=len(photos)))
        else:
            await _handle_photo_analysis(rep_msg, bot, images=photos)
        return

    # инструменты работают и на альбоме: применяем к выбранному фото
    if _TOOL_BG_RE.search(caption) or (_TOOL_UP_RE.search(caption) and mode != "image"):
        kind = "bg" if _TOOL_BG_RE.search(caption) else "up"
        await _run_photo_tool(rep_msg, uid, kind, photos[_pick_insert_photo(caption, photos)])
        return

    if mode in ("auto", "text"):
        mode = _auto_mode(caption, photo=True)
    if mode == "image":
        await _handle_photo_edit(rep_msg, bot, state, photos=photos, instr=caption)
    else:
        await _handle_photo_analysis(rep_msg, bot, images=photos)


async def _try_photo_tool(message: Message, bot: Bot, mode: str) -> bool:
    """Фото с подписью-командой инструмента? («убери фон», «улучши качество»).
    True = обработано. В режиме 🖼 Картинка «улучш…» не перехватываем — там
    полноценная AI-перерисовка; «убери фон» работает всегда."""
    cap = (message.caption or "").strip()
    if not (message.photo and cap):
        return False
    is_bg = bool(_TOOL_BG_RE.search(cap))
    is_up = bool(_TOOL_UP_RE.search(cap)) and mode != "image"
    if not (is_bg or is_up):
        return False
    uid = message.from_user.id
    raw = _shrink_for_vision(await _download_photo_message(message, bot))
    await _run_photo_tool(message, uid, "bg" if is_bg else "up", raw)
    return True


@router.callback_query(F.data.in_({"imgtool:bg", "imgtool:up"}))
async def cb_imgtool(cb: CallbackQuery, state: FSMContext):
    kind = cb.data.split(":", 1)[1]
    uid = cb.from_user.id
    src = _ART_LAST.get(uid)
    if not src:
        await cb.answer(_tr("photo.tool_missing", _language_for(uid)), show_alert=True)
        return
    await cb.answer()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)  # кнопка одноразовая
    except TelegramBadRequest:
        pass
    msg = cb.message.model_copy(update={"from_user": cb.from_user, "photo": None, "caption": None, "text": None, "voice": None, "audio": None})
    await _run_photo_tool(msg, uid, kind, src[0])


async def _handle_photo_edit(message: Message, bot: Bot, state: FSMContext,
                             photo_bytes: bytes | None = None, instr: str | None = None,
                             photos: list[bytes] | None = None):
    """Фото→Арт: фото/альбом + инструкция -> трансформация (image-to-image).
    Несколько фото: режиссёр строит КОМПОЗИЦИЮ, референс генератору — фото,
    номер которого указан в инструкции («вставь 1 фото…»), иначе первое."""
    uid = message.from_user.id
    user_row = db.ensure_user(uid)
    language = _language_for(uid)
    status: Message = await message.answer(_tr("photo.looking", language))
    try:
        if photos is None:
            if photo_bytes is None:
                photo_bytes = _shrink_for_vision(await _download_photo_message(message, bot))
            photos = [photo_bytes]
        instr = (instr or (message.caption or "") or (message.text or "")).strip()
        if not instr:
            _art_photo_put(uid, photos)
            await state.update_data(mode="photoedit", art_photo_ready=True)
            await status.delete()
            await message.answer(_tr("photo.received_one", language))
            return

        tier = norm_tier(user_row["model"])
        art_prompt = await run_with_eta(
            status,
            transform_prompt(photos, instr, memory=user_row["memory"]),
            total=25,
            label=_tr("photo.prompt_building", language),
        )
        pick = _pick_insert_photo(instr, photos)
        ref_bytes = photos[pick]
        ref_url = None
        try:  # публичная ссылка на референс: резерв умеет img2img по URL
            pid = photos.save_photo(uid, ref_bytes)
            tok = db.get_current_chat_token(uid)
            if tok:
                ref_url = f"{config.PUBLIC_URL}/chat/{tok}/photo/{pid}"
        except Exception as e:
            log.warning("ref_url не собрался: %s", e)
        img_bytes, model = await run_with_eta(
            status,
            create_image(art_prompt, ref_image=ref_bytes, ref_url=ref_url, tier=tier),
            total=60,
            label=_tr("photo.draw", language),
        )
        await _send_picture(message, status, img_bytes, model, instr)
        _art_last_put(uid, img_bytes)  # следующая инструкция продолжает эту правку
        # остаёмся в режиме Картинка (раньше state.clear() выкидывал юзера из потока:
        # «И фотореализма добавь» уходило в текстовый чат — скрин IMG_2531)
        await state.set_state(Wait.prompt)
        await state.update_data(mode="image")
    except ProviderError as e:
        logging.warning("Каскад картинок исчерпан: %s", e)
        await status.edit_text(_tr("photo.generators_busy", language))
    except Exception as e:
        logging.warning("Сбой в режиме картинки: %s", e)
        await status.edit_text(_tr("photo.draw_error", language))


async def _photo_auto_retry(message: Message, status: Message, image_bytes: bytes,
                            q: str, row, tier: str) -> None:
    """One background photo-analysis retry after the fixed vision route fails."""
    from providers.qwen import ProviderError, analyze_photo

    await asyncio.sleep(42)
    try:
        result = await run_with_eta(
            status,
            analyze_photo(image_bytes, q, memory=row["memory"], tier=tier,
                          history=db.get_history(message.from_user.id)),
            total=120, label=_tr("photo.retry", _language_for(message.from_user.id)),
        )
        db.add_history(message.from_user.id, "user", f"[фото] {q}")
        db.add_history(message.from_user.id, "assistant", result)
        parts = split_llm_answer(result)
        await _edit_html(status, parts[0])
        for p in parts[1:]:
            await _send_html(message, p)
        await _follow_up(message)
    except Exception as e:
        logging.warning("Фото-ретрай тоже исчерпан: %s", e)
        try:
            await status.edit_text(_tr("photo.retry_failed", _language_for(message.from_user.id)))
        except Exception:
            pass


async def _handle_photo_analysis(message: Message, bot: Bot | None = None,
                                 images: list[bytes] | None = None):
    bot = bot or message.bot
    row = db.ensure_user(message.from_user.id)
    album_images = images
    language = _language_for(message.from_user.id)
    status: Message = await message.answer(_tr("photo.analysis_looking", language))
    try:
        image_bytes = _shrink_for_vision(await _download_photo_message(message, bot))
        q = (message.caption or "").strip() or _tr("photo.default_question", language)
        tier = norm_tier(row["model"])
        history = db.get_history(message.from_user.id)  # контекст диалога!
        result = await run_with_eta(
            status,
            analyze_photo(image_bytes, q, memory=row["memory"], tier=tier, history=history,
                          images=album_images),
            total=eta_seconds("photo", tier),
            label=_tr("photo.analyzing", language),
        )
        # фото и ответ остаются в диалоге — следующие сообщения знают про фото
        _pid = photos.save_photo(message.from_user.id, image_bytes)
        db.add_history(message.from_user.id, "user", f"[фото:{_pid}] {q}")
        db.add_history(message.from_user.id, "assistant", result)
        parts = split_llm_answer(result)
        await _edit_html(status, parts[0])
        for p in parts[1:]:
            await _send_html(message, p)
        await _follow_up(message)
    except ProviderError as e:
        logging.warning("Fixed vision route unavailable: %s", e)
        # Одна повторная попытка того же media pipeline (Carbon reader → executor).
        # Скрытый fallback на другой провайдер не добавляется.
        await status.edit_text(_tr("photo.busy_retry", language))
        asyncio.create_task(_photo_auto_retry(message, status, image_bytes, q, row, tier))
    except Exception as e:
        logging.warning("Сбой анализа фото: %s", e)
        await status.edit_text(_tr("photo.error", language))


# ------------------------------------------------------------------ генерация

async def _handle_video_message(message: Message, bot: Bot, media=None):
    """Process a Telegram video without changing the fixed text-tier routes."""
    uid = message.from_user.id
    language = _language_for(uid)
    media = media or message.video or message.animation or message.video_note
    if media is None:
        return
    if (media.file_size or 0) > media_pipeline.MAX_VIDEO_BYTES:
        await message.answer(_tr("video.too_large", language))
        return
    status: Message = await message.answer(_tr("video.processing", language))
    try:
        tg_file = await bot.get_file(media.file_id)
        buffer = io.BytesIO()
        await bot.download_file(tg_file.file_path, buffer)
        data = buffer.getvalue()
        if len(data) > media_pipeline.MAX_VIDEO_BYTES:
            raise media_pipeline.MediaError("video is too large")
        frames, audio = await asyncio.to_thread(media_pipeline.preprocess_video, data)

        transcript = ""
        audio_note = ""
        if audio:
            try:
                transcript = await transcribe_voice(audio, "audio/wav")
            except Exception as exc:
                log.warning("video audio transcription failed: %s", type(exc).__name__)
                audio_note = _tr("video.audio_unavailable", language)

        row = db.ensure_user(uid)
        tier = norm_tier(row["model"])
        question = (message.caption or "").strip() or _tr("video.default_question", language)
        result = await run_with_eta(
            status,
            analyze_video(
                frames, question, memory=row["memory"], tier=tier,
                history=db.get_history(uid), audio_transcript=transcript,
                audio_note=audio_note,
            ),
            total=120,
            label=_tr("photo.analyzing", language),
        )
        markers = []
        for frame in frames:
            try:
                markers.append(f"[фото:{photos.save_photo(uid, frame)}]")
            except Exception as exc:
                log.warning("could not save video frame: %s", type(exc).__name__)
        db.add_history(uid, "user", (" ".join(markers) + " " + question).strip())
        db.add_history(uid, "assistant", result)
        await _deliver_llm(message, status, f"🎬 {question}", result, uid)
        await _follow_up(message)
    except media_pipeline.MediaError as exc:
        key = "video.too_large" if ("large" in str(exc) or "long" in str(exc)) else "video.no_frames"
        await status.edit_text(_tr(key, language))
    except ProviderNotConfigured:
        await status.edit_text(_tr("error.provider_unconfigured", language))
    except ProviderError as exc:
        log.warning("video analysis failed: %s", exc)
        await status.edit_text(_tr("video.error", language))
    except Exception as exc:
        log.warning("video processing failed: %s", type(exc).__name__)
        await status.edit_text(_tr("video.error", language))


@router.message(F.video | F.animation | F.video_note)
async def on_video(message: Message, bot: Bot):
    await _handle_video_message(message, bot)


@router.message(F.voice | F.audio)
async def on_voice(message: Message, state: FSMContext, bot: Bot, media=None):
    """Голосовые и аудио → whisper распознаёт → работает как обычный текстовый запрос."""
    row = db.ensure_user(message.from_user.id)
    language = _language_for(message.from_user.id)
    status: Message = await message.answer(_tr("voice.listening", language))
    try:
        f = media or message.voice or message.audio
        tg_file = await bot.get_file(f.file_id)
        buf = await bot.download_file(tg_file.file_path)
        raw = buf.read()
        data = await raw if asyncio.iscoroutine(raw) else raw
        mime = getattr(f, "mime_type", None) or "audio/ogg"
        txt = await run_with_eta(
            status,
            transcribe_voice(data, mime),
            total=25,
            label=_tr("voice.recognizing", language),
        )
        if not (txt or "").strip().strip(".,!?—-… «»\"'"):
            await status.edit_text(_tr("voice.not_understood", language))
            return
        await status.edit_text(_tr("voice.said", language, text=html.escape(txt[:180])))
        msg2 = message.model_copy(update={"text": txt, "voice": None, "audio": None, "document": None})
        await state.set_state(Wait.prompt)
        prev_mode = (await state.get_data()).get("mode") or (row["mode"] if "mode" in row.keys() else "text")
        if prev_mode in ("auto", "text"):
            vmode = "auto"       # unified chat routes each transcribed prompt
        elif _IMAGE_INTENT_RE.search(txt):
            vmode = "image"      # голосом попросил картинку → рисуем
        elif prev_mode in ("image", "agent", "code"):
            vmode = prev_mode    # выбранный режим уважаем
        else:
            vmode = "text"
        await state.update_data(mode=vmode)
        db.set_mode(message.from_user.id, vmode)
        await on_prompt(msg2, state, bot)
    except ProviderNotConfigured:
        await status.edit_text(_tr("voice.unavailable", language))
    except ProviderError as e:
        logging.warning("STT routes unavailable: %s", e)
        await status.edit_text(_tr("voice.failed", language))
    except Exception as e:
        logging.warning("Сбой обработки голосового: %s", e)
        await status.edit_text(_tr("voice.error", language))


@router.message(Wait.prompt, ~F.text.startswith("/"))
async def on_prompt(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    mode = data.get("mode") or "auto"
    if mode == "agent":
        # Ignoring the optional offer must also remove its old inline button.
        await _dismiss_agent_github_offer(message, state, bot)
    row = db.ensure_user(message.from_user.id)
    tier = norm_tier(row["model"])
    language = _language_for(message.from_user.id)

    # Автопамять читаем только из сообщения пользователя (текст или подпись фото).
    # Ответы бота и история не участвуют: память не пополняется догадками.
    source_text = (message.text or message.caption or "").strip()
    if source_text:
        added_facts = _auto_profile(message.from_user.id, source_text)
        if added_facts:
            # The current turn must see the fact immediately, not only on the
            # next message.  Re-read the user row after remembering it.
            row = db.ensure_user(message.from_user.id)

    # фото: инструменты («убери фон»/«улучши») раньше всего, затем перерисовка/анализ
    if message.photo and message.media_group_id:
        await _album_add(message, bot, state)
        return
    if message.photo:
        if await _try_photo_tool(message, bot, mode):
            return
        if mode in ("auto", "text"):
            mode = _auto_mode(source_text, photo=True)
        if mode == "image":
            await _handle_photo_edit(message, bot, state)
        else:
            await _handle_photo_analysis(message, bot)
        return

    # инструкция к фото, которое пришло БЕЗ подписи (Картинка: фото, потом текст):
    # раньше art_photo_ready ставился, но нигде не читался — текст уходил в чат.
    # ГАРД 27.12: вопрос (есть «?», нет глагола правки) — НЕ инструкция: отвечаем
    # текстом, ожидающее фото остаётся ждать настоящую правку
    _txt = (message.text or "").strip()
    if data.get("art_photo_ready") and _txt:
        _is_q = ("?" in _txt and not _EDIT_CMD_RE.search(_txt)
                 and not _IMAGE_INTENT_RE.search(_txt))
        pend = None if _is_q else _ART_PHOTO.pop(message.from_user.id, None)
        if pend:
            await _handle_photo_edit(message, bot, state, photos=pend[0],
                                     instr=_txt)
            return

    prompt = (message.text or "").strip()
    if not prompt:
        await message.answer(_tr("prompt.empty", language))
        return

    # The unified chat chooses a concrete pipeline for this message only.
    # Keep ``auto`` in state/db so the next prompt is routed independently.
    if mode == "auto":
        last = _ART_LAST.get(message.from_user.id)
        image_context = bool(last and time.monotonic() - last[1] <= 1800)
        mode = _auto_mode(prompt, image_context=image_context)
    # Явный режим Text остаётся текстовым для обычных сообщений. Не меняем
    # состояние пользователя по одному регулярному выражению: это ломало
    # следующий запрос и возвращало совет «выбери режим Картинка».

    label = {
        "text": _tr("status.thinking", language),
        "code": _tr("status.code_writing", language),
        "image": _tr("photo.draw", language),
        "agent": _tr("agent.working_label", language),
    }.get(mode, _tr("status.thinking", language))
    status: Message = await message.answer(
        _tr("status.eta", language, label=label, seconds=eta_seconds(mode, tier))
    )

    try:
        if mode in ("text", "code"):
            # запрос явно про интернет -> мостик к агенту (у Текста сети нет)
            if mode == "text" and _SEARCH_INTENT_RE.search(prompt):
                db_helpers.set_user_setting(message.from_user.id, "pending_agent_prompt", prompt[:4000])
                await status.edit_text(
                    _tr("search.bridge", language),
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                        [InlineKeyboardButton(text=_tr("search.to_agent", language), callback_data="runagent")],
                        [InlineKeyboardButton(text=_tr("search.without_agent", language), callback_data="noauth")],
                        [InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")],
                    ]),
                )
                return
            await _run_text_task(message, status, prompt, mode, row["memory"], tier, label)
            return

        if mode == "agent":
            await _run_agent_task(message, status, prompt, tier, label)
            return

        if mode == "image":
            # ГАРД 27.12: вопрос в режиме Картинки — отвечаем как Текст (не рисуем,
            # не правим): «а сколько стоит айфон 15?» не должен становиться картинкой
            if ("?" in prompt and not _EDIT_CMD_RE.search(prompt)
                    and not _IMAGE_INTENT_RE.search(prompt)):
                await _run_text_task(message, status, prompt, "text", row["memory"], tier, _tr("status.thinking", language))
                return
            # «Картинка» помнит контекст: есть последняя правка → текст продолжает её
            # («И фотореализма добавь» — новая итерация поверх результата, скрин IMG_2531)
            last = _ART_LAST.get(message.from_user.id)
            if last and time.monotonic() - last[1] <= 1800:
                await _handle_photo_edit(message, bot, state,
                                         photo_bytes=last[0], instr=prompt)
                return
            history = db.get_history(message.from_user.id)
            ref = None
            if _SELF_REF_RE.search(prompt):
                ref = await _bot_avatar_bytes(message.bot)
            full_prompt = await refine_image_prompt(
                prompt, history, memory=row["memory"],
                ref_note=("The bot's CURRENT avatar photo is attached as the reference "
                          "image — design the new avatar/logo based on it, keeping its "
                          "recognizable core, unless the user asks for a completely "
                          "different style." if ref else ""),
            )
            db.add_history(message.from_user.id, "user", prompt)
            asyncio.create_task(_autoname_chat(message.from_user.id, f"{_tr('photo.image_prefix', language)}{prompt}"))
            img_bytes, model = await run_with_eta(
                status,
                create_image(full_prompt, ref_image=ref, tier=tier),
                total=eta_seconds("image", tier),
                label=label,
            )
            _gpid = photos.save_photo(message.from_user.id, img_bytes)
            db.add_history(message.from_user.id, "assistant", f"[картинка:{_gpid}] {prompt}")
            await _send_picture(message, status, img_bytes, model, prompt)
            await _follow_up(message)
            return

    except ProviderNotConfigured:
        await status.edit_text(_tr("error.provider_unconfigured", language))
    except ProviderError as e:
        logging.warning("Пул исчерпан: %s", e)
        await status.edit_text(_tr("error.provider_busy", language))
    except Exception as e:
        logging.warning("Сбой обработки запроса: %s", e)
        await status.edit_text(_tr("error.processing", language))


# ------------------------------------------------- фото вне режимов = анализ

@router.message(F.photo)
async def on_photo(message: Message, state: FSMContext, bot: Bot):
    source_text = (message.text or message.caption or "").strip()
    if source_text:
        _auto_profile(message.from_user.id, source_text)
    data = await state.get_data()
    mode = data.get("mode") or db.get_mode(message.from_user.id)
    if message.media_group_id:
        await _album_add(message, bot, state)
        return
    if await _try_photo_tool(message, bot, mode):
        return
    if mode in ("auto", "text"):
        mode = _auto_mode(source_text, photo=True)
    if mode == "image":
        # слияние Фото→Арт: в режиме Картинка фото с подписью перерисовывается
        await _handle_photo_edit(message, bot, state)
        return
    await _handle_photo_analysis(message, bot)


# ---------------------------------------------------------------------- админ

def _mask(key: str) -> str:
    return f"{key[:8]}…{key[-4:]}" if len(key) > 14 else _tr("common.key_missing")


def _admin(m: Message) -> bool:
    return m.from_user.id in config.ADMIN_IDS


@router.message(Command("stats", ignore_case=True))
async def adm_stats(message: Message):
    if not _admin(message):
        return
    s = db.stats()
    await message.answer(_tr("admin.stats", **s))


@router.message(Command("user", ignore_case=True))
async def adm_user(message: Message):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
        await message.answer(_tr("admin.user_format", language))
        return
    info = db.user_info(int(parts[1]))
    if not info:
        await message.answer(_tr("admin.user_not_found", language))
        return
    await message.answer(_tr(
        "admin.user_info", language,
        id=info["user_id"], created=html.escape(info["created_at"] or ""),
        model=html.escape(info["model"] or ""), chat=html.escape(info["current_chat"]),
        chats=info["chats"], messages=info["messages"],
    ))


@router.message(Command("broadcast", ignore_case=True))
async def adm_broadcast(message: Message, bot: Bot):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    text = (message.text or "").partition(" ")[2].strip()
    if not text:
        await message.answer(_tr("admin.broadcast_format", language))
        return
    ids = db.all_user_ids()
    status: Message = await message.answer(_tr("admin.broadcast_started", language, count=len(ids)))
    ok = fail = 0
    for uid in ids:
        try:
            await bot.send_message(uid, f"📣 <b>ARMANI AI</b>\n\n{text}")
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.1)  # лимит Telegram ~30 сообщ/сек
    await status.edit_text(_tr("admin.broadcast_done", language, ok=ok, fail=fail))


@router.message(Command("sys", ignore_case=True))
async def adm_sys(message: Message):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    from providers.qwen import provider_chain

    engine = "CheapToken + cheapdev (fixed)"
    key = effective_text_key()
    cf_state = _tr("common.key_missing" if not config.CF_READY else "common.unavailable", language)
    if config.CF_READY:
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                r = await client.get(config.CF_WORKER_URL.replace("/ai/image", "/health"))
            cf_state = _tr("admin.sys_image_active", language) if r.status_code == 200 else f"HTTP {r.status_code}"
        except Exception as e:
            cf_state = _tr("common.unavailable", language) + f" ({type(e).__name__})"
    webapp_state = config.PUBLIC_URL if config.WEBAPP_READY else _tr("common.disabled", language)
    tier_rows = []
    for tier_id, t in config.TIERS.items():
        chain = provider_chain(tier_id)
        model = chain[0][2] if chain else _tr("common.key_missing", language)
        tier_rows.append(f"{t['label']} {t['emoji']}→{model}")
    tiers = " · ".join(tier_rows)
    await message.answer(_tr(
        "admin.sys", language,
        engine=engine, key=_mask(key), image=cf_state, miniapp=webapp_state,
        db=config.DB_PATH, tiers=tiers, admins=", ".join(str(i) for i in config.ADMIN_IDS),
    ))


@router.message(Command("tokens", ignore_case=True))
async def adm_tokens(message: Message):
    if not _admin(message):
        return
    left = db.tokens_remaining()
    used = db.tokens_used_total()
    pct = round(used / db.TOKEN_PACK * 100, 1) if db.TOKEN_PACK else 0
    await message.answer(_tr(
        "admin.tokens", _language_for(message.from_user.id),
        left=f"{left:,}".replace(",", " "), pack=f"{db.TOKEN_PACK:,}".replace(",", " "),
        used=f"{used:,}".replace(",", " "), pct=pct,
    ))


@router.message(Command("settokens", ignore_case=True))
async def adm_settokens(message: Message):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer(_tr("admin.settokens_format", language))
        return
    db.set_tokens_remaining(int(parts[1]))
    await message.answer(_tr(
        "admin.settokens_done", language,
        count=f"{int(parts[1]):,}".replace(",", " "),
    ))


@router.message(Command("tiers", ignore_case=True))
async def adm_tiers(message: Message):
    """Команда 1: сколько осталось на Flash/Neon/Carbon (кто отвечает и его лимит)."""
    if not _admin(message):
        return
    from providers.qwen import tiers_quota_text
    await message.answer(tiers_quota_text())


@router.message(Command("keys", ignore_case=True))
async def adm_keys(message: Message):
    """Admin-only report of API usage by provider key and model."""
    language = _language_for(message.from_user.id)
    if not _admin(message):
        await message.answer(_tr("admin.admin_only", language))
        return
    try:
        from providers.qwen import keys_quota_text

        text = keys_quota_text()
    except Exception as exc:
        logging.warning("keys report failed: %s", type(exc).__name__)
        await message.answer(_tr("admin.keys_error", language))
        return
    await message.answer(text)


@router.message(Command("apis", ignore_case=True))
async def adm_apis(message: Message):
    if not _admin(message):
        return
    from providers.qwen import pool_status
    await message.answer(pool_status())


def _redact_admin_text(text: str, *secrets: str) -> str:
    """Keep provider errors and model answers from echoing credentials."""
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(secret, "[redacted]")
    return result


async def _test_admin_key(base: str, model: str, key: str, language: str) -> str:
    """Test one exact fixed model without changing the active route."""
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.post(
            f"{base}/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": _tr("admin.key_test_prompt", language)}],
                "max_tokens": 32,
            },
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:120]}")
    data = response.json()
    answer = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "")
    if not str(answer).strip():
        raise RuntimeError("empty response")
    return str(answer)


@router.message(Command("addapi", ignore_case=True))
async def adm_addapi(message: Message):
    """Проверить и сохранить провайдера в архиве.

    Фиксированные маршруты tier не меняются; активный routing берётся только из config/env.
    """
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    import httpx as _httpx
    from urllib.parse import urlparse as _urlparse
    from providers.qwen import _db_extra_providers, _save_extra_providers

    parts = (message.text or "").split()
    if len(parts) not in (4, 5):
        await message.answer(_tr("admin.addapi_format", language))
        return
    base, key, model = parts[1].rstrip("/"), parts[2], parts[3]
    parsed = _urlparse(base)
    label = parts[4] if len(parts) == 5 else parsed.netloc.split(".")[0]
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        await message.answer(_tr("admin.base_invalid", language))
        return
    status: Message = await message.answer(_tr("admin.checking_provider", language))
    try:
        async with _httpx.AsyncClient(timeout=30) as c:
            r = await c.post(
                f"{base}/chat/completions",
                json={"model": model, "messages": [{"role": "user", "content": _tr("admin.provider_ping", language)}], "max_tokens": 16},
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:120]}")
        answer = (r.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
    except Exception as e:
        await status.edit_text(_tr(
            "admin.provider_error", language,
            error=html.escape(_redact_admin_text(e, key)[:180]),
        ))
        return
    extras = [p_ for p_ in _db_extra_providers() if p_["label"] != label]
    extras.insert(0, {"label": label, "base": base, "key": key,
                      "models": {"flash": model, "neon": model, "carbon": model}})
    _save_extra_providers(extras)
    await status.edit_text(_tr(
        "admin.provider_added", language,
        label=html.escape(label),
        answer=html.escape(_redact_admin_text(answer, key)[:40]),
        model=html.escape(model),
    ))


@router.message(Command("setmodel", ignore_case=True))
async def adm_setmodel(message: Message):
    """Уточнить модель провайдера на уровне: /setmodel <имя> <flash|neon|carbon> <модель>."""
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    from providers.qwen import _db_extra_providers, _save_extra_providers

    parts = (message.text or "").split()
    if len(parts) != 4:
        await message.answer(_tr("admin.setmodel_format", language))
        return
    label, tier, model = parts[1], parts[2], parts[3]
    if tier not in ("flash", "neon", "carbon"):
        await message.answer(_tr("admin.tier_invalid", language))
        return
    extras = _db_extra_providers()
    for p_ in extras:
        if p_["label"] == label:
            p_.setdefault("models", {})[tier] = model
            _save_extra_providers(extras)
            await message.answer(_tr(
                "admin.model_updated", language,
                label=html.escape(label), tier=tier, model=html.escape(model),
                models=html.escape(str(p_["models"])),
            ))
            return
    await message.answer(_tr("admin.provider_missing", language, label=html.escape(label)))


@router.message(Command("delapi", ignore_case=True))
async def adm_delapi(message: Message):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    from providers.qwen import _db_extra_providers, _save_extra_providers

    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer(_tr("admin.delapi_format", language))
        return
    extras = _db_extra_providers()
    left = [p_ for p_ in extras if p_["label"] != parts[1]]
    if len(left) == len(extras):
        await message.answer(_tr("admin.provider_missing", language, label=html.escape(parts[1])))
        return
    _save_extra_providers(left)
    await message.answer(_tr("admin.provider_deleted", language, label=html.escape(parts[1])))


@router.message(Command("invite", ignore_case=True))
async def adm_invite(message: Message):
    """Одноразовая ссылка: при новом /invite прежняя (неиспользованная) гаснет."""
    if not _admin(message):
        return
    import secrets

    code = secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:10].upper()
    db.create_invite(code)
    await message.answer(_tr(
        "admin.invite", _language_for(message.from_user.id),
        code=code, master=config.INVITE_CODE,
    ))


# ------------------------------------------------------- привязка сервисов

SERVICE_INFO = {
    "github": {
        "title": "🐙 GitHub",
        "key": "github_pat",
        "keys": ("github_pat",),
        "desc_key": "service.github_desc",
    },
    "gmail": {
        "title": "📧 Gmail",
        "key": "gmail_app_password",
        "keys": ("gmail_app_password", "gmail_email"),
        "desc_key": "service.gmail_desc",
    },
    "gdrive": {
        "title": "📁 Google Drive",
        "key": "gdrive_sa_json",
        "keys": ("gdrive_sa_json", "gdrive_folder"),
        "desc_key": "service.gdrive_desc",
    },
}


def _services_kb(user_id: int) -> InlineKeyboardMarkup:
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    language = _language_for(user_id)
    s = db_helpers.list_user_settings(user_id)
    rows = []
    for svc, info in SERVICE_INFO.items():
        linked = bool(s.get("gdrive_oauth_refresh")) if svc == "gdrive" else all(
            s.get(k) for k in info.get("keys", (info["key"],) if info["key"] else ())
        )
        mark = "✓ " if linked else ""
        status = _tr("services.linked_status" if linked else "services.unlinked_status", language)
        rows.append([InlineKeyboardButton(
            text=f"{mark}{info['title']} — {status}",
            callback_data=f"svc:{svc}",
        )])
    rows.append([InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _services_text(user_id: int, language: str | None = None, compact: bool = False) -> str:
    language = language or _language_for(user_id)
    settings = db_helpers.list_user_settings(user_id)
    linked = [
        svc for svc, info in SERVICE_INFO.items()
        if (bool(settings.get("gdrive_oauth_refresh")) if svc == "gdrive" else all(
            settings.get(k) for k in info.get("keys", ())
        ))
    ]
    parts = [_tr("services.title", language), _tr("services.intro", language)]
    if not compact:
        parts.append(_tr("services.linked", language, count=len(linked)))
    parts.extend([
        _tr("services.github", language),
        _tr("services.gmail", language),
        _tr("services.drive", language),
    ])
    if not compact:
        parts.append(_tr("services.choose", language))
    return "\n\n".join(parts)


@router.message(Command("services", ignore_case=True))
async def cmd_services(message: Message, state: FSMContext):
    await state.clear()
    language = _language_for(message.from_user.id)
    await message.answer(
        _services_text(message.from_user.id, language),
        reply_markup=_services_kb(message.from_user.id),
    )


@router.callback_query(F.data == "filesui")
async def cb_filesui(cb: CallbackQuery):
    await cb.answer()
    await cmd_files(cb.message)


@router.callback_query(F.data == "svcopen")
async def cb_svcopen(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    language = _language_for(cb.from_user.id)
    await cb.answer()
    try:
        await cb.message.edit_text(
            _services_text(cb.from_user.id, language, compact=True),
            reply_markup=_services_kb(cb.from_user.id),
        )
    except TelegramBadRequest:
        await cb.message.answer(
            _tr("services.title", language),
            reply_markup=_services_kb(cb.from_user.id),
        )


@router.callback_query(F.data == "svc:noop")
async def cb_svc_noop(cb: CallbackQuery):
    await cb.answer(_tr("services.soon", _language_for(cb.from_user.id)))
    return


@router.callback_query(F.data.startswith("svc:"))
async def cb_svc(cb: CallbackQuery, state: FSMContext):
    language = _language_for(cb.from_user.id)
    svc = cb.data.split(":", 1)[1]
    info = SERVICE_INFO.get(svc)
    if not info or info["key"] is None:
        await cb.answer()
        return
    if svc == "gmail":
        await state.set_state(ServiceEmail.input)
    elif svc == "gdrive":
        if config.GOOGLE_READY:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text=_tr("service.google_login", language),
                    url=f"{config.PUBLIC_URL}/oauth/google/start?uid={cb.from_user.id}",
                )],
                [InlineKeyboardButton(text=_tr("service.google_other", language), callback_data="svc:gdrive_sa")],
                [InlineKeyboardButton(text=_tr("common.back", language), callback_data="menu")],
            ])
            await cb.message.answer(
                _tr("service.google_title", language) + "\n" + _tr("service.google_help", language),
                reply_markup=kb,
            )
            await cb.answer()
            return
        await state.set_state(ServiceFile.input)
    elif svc == "gdrive_sa":
        await state.set_state(ServiceFile.input)
        svc = "gdrive"
    else:
        await state.set_state(ServiceToken.input)
    await state.update_data(service=svc)
    await cb.answer()
    await cb.message.answer(
        f"{info['title']}\n\n{_tr(info['desc_key'], language)}\n\n"
        + _tr("service.send_value", language)
    )


def _imap_check(email: str, pwd: str) -> str | None:
    """Реальный вход в Gmail IMAP. None — успех, иначе текст ошибки."""
    import imaplib

    try:
        m = imaplib.IMAP4_SSL("imap.gmail.com")
        m.login(email, pwd)
        m.logout()
        return None
    except imaplib.IMAP4.error as e:
        msg = str(e)
        low = msg.lower()
        if "application-specific" in low or "web login required" in low:
            return _tr("service.gmail.error_2fa")
        if "invalid credentials" in low or "authenticationfailed" in low:
            return _tr("service.gmail.error_credentials")
        return _tr("service.gmail.error_login", error=msg[:90])
    except Exception as e:
        return _tr("service.gmail.error_connection", error=type(e).__name__)


def _gdrive_verify(sa_json: str, folder_id: str) -> str | None:
    """Проверка ключа + доступа к папке. None — успех, иначе текст ошибки."""
    import json as _json
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request

    try:
        info = _json.loads(sa_json)
    except Exception:
        return _tr("service.drive.verify_json")
    if "client_email" not in info or "private_key" not in info:
        return _tr("service.drive.verify_fields")
    try:
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive"]
        )
        creds.refresh(Request())
    except Exception as e:
        return _tr("service.drive.verify_activation", error=type(e).__name__)
    r = httpx.get(
        f"https://www.googleapis.com/drive/v3/files/{folder_id}",
        params={"fields": "id,name", "supportsAllDrives": "true"},
        headers={"Authorization": f"Bearer {creds.token}"},
        timeout=30,
    )
    if r.status_code != 200:
        return _tr("service.drive.verify_folder", email=info["client_email"])
    return None


def _extract_folder_id(text: str) -> str:
    import re as _re

    m = _re.search(r"/folders/([\w-]{20,})", text)
    return m.group(1) if m else text.strip()


@router.message(ServiceFolder.input)
async def on_service_folder(message: Message, state: FSMContext):
    language = _language_for(message.from_user.id)
    raw = (message.text or "").strip()
    fid = _extract_folder_id(raw)
    data = await state.get_data()
    sa_json = data.get("gdrive_sa", "")
    sa_email = data.get("gdrive_sa_email", "")
    if not sa_json:
        await state.clear()
        await message.answer(_tr("service.drive.context_lost", language))
        return
    thinking = await message.answer(_tr("service.drive.checking", language))
    err = await asyncio.to_thread(_gdrive_verify, sa_json, fid)
    try:
        await thinking.edit_text(
            _tr("service.drive.folder_found", language) if not err else "✕ " + err
        )
    except TelegramBadRequest:
        pass
    if err:
        return
    db_helpers.set_user_setting(message.from_user.id, "gdrive_sa_json", sa_json)
    db_helpers.set_user_setting(message.from_user.id, "gdrive_folder", fid)
    await state.clear()
    await message.answer(
        _tr("service.drive.connected", language, folder=html.escape(fid[:20])),
        reply_markup=main_menu(language),
    )


@router.message(ServiceFile.input)
async def on_service_file(message: Message, state: FSMContext, bot: Bot):
    import io as _io
    import json as _json

    language = _language_for(message.from_user.id)
    payload = None
    if message.document:
        if (message.document.file_size or 0) > 131072:
            await message.answer(_tr("service.drive.file_large", language))
            return
        f = await bot.get_file(message.document.file_id)
        buf = _io.BytesIO()
        await bot.download_file(f.file_path, buf)
        payload = buf.getvalue().decode("utf-8", errors="replace")
    elif message.text and message.text.strip().startswith("{"):
        payload = message.text.strip()
    else:
        await message.answer(_tr("service.drive.send_json", language))
        return
    try:
        info = _json.loads(payload)
    except Exception:
        await message.answer(_tr("service.drive.invalid_json", language))
        return
    if "client_email" not in info or "private_key" not in info:
        await message.answer(_tr("service.drive.missing_fields", language))
        return
    await state.update_data(gdrive_sa=payload, gdrive_sa_email=info["client_email"], service="gdrive")
    await state.set_state(ServiceFolder.input)
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await message.answer(_tr(
        "service.drive.key_accepted", language,
        email=html.escape(info["client_email"]),
    ))


@router.message(ServiceEmail.input)
async def on_service_email(message: Message, state: FSMContext):
    language = _language_for(message.from_user.id)
    email = (message.text or "").strip().lower()
    if "@" not in email or "." not in email.rsplit("@", 1)[-1]:
        await message.answer(_tr("service.email_invalid", language))
        return
    await state.update_data(gmail_email=email, service="gmail")
    await state.set_state(ServiceToken.input)
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await message.answer(_tr(
        "service.gmail.email_saved", language, email=html.escape(email)
    ))


@router.message(ServiceToken.input)
async def on_service_token(message: Message, state: FSMContext):
    language = _language_for(message.from_user.id)
    data = await state.get_data()
    svc = data.get("service")
    info = SERVICE_INFO.get(svc)
    token = (message.text or "").strip()
    if not info or not token:
        await message.answer(_tr("service.value_empty", language))
        return

    if svc == "github":
        try:
            r = httpx.get(
                "https://api.github.com/user",
                headers={"Authorization": f"token {token}", "User-Agent": "ARMANI"},
                timeout=20,
            )
        except Exception as e:
            await message.answer(_tr("service.github.error", language, error=type(e).__name__))
            return
        if r.status_code != 200:
            await message.answer(_tr(
                "service.github.invalid_token", language, status=r.status_code
            ))
            return
        who = r.json().get("login", "?")
        db_helpers.set_user_setting(message.from_user.id, info["key"], token)
        return_to_agent = bool(data.get("return_to_agent"))
        if return_to_agent:
            # The PAT input fields and the old instruction buttons are finished;
            # restore the mode that opened the offer for the next Agent task.
            await _dismiss_agent_github_offer(message, state, getattr(message, "bot", None))
            await state.clear()
            await state.set_state(Wait.prompt)
            await state.update_data(
                mode="agent", agent_github_prompt=False, agent_github_prompt_message_id=None,
            )
            db.set_mode(message.from_user.id, "agent")
            text = (
                _tr("service.github.connected", language, who=html.escape(who))
                + "\n\n"
                + _tr("agent.github_ready", language)
            )
        else:
            # /services keeps its original behaviour and returns to the menu.
            await state.clear()
            text = _tr("service.github.connected", language, who=html.escape(who))
        try:
            await message.delete()
        except TelegramBadRequest:
            pass
        await message.answer(text, reply_markup=main_menu(language))
        return

    # ---- gmail: пароль + реальная проверка входом ----
    email = data.get("gmail_email", "")
    if not email:
        await state.set_state(ServiceEmail.input)
        await message.answer(_tr("service.gmail.first_email", language))
        return
    clean = "".join(c for c in token if c.isalnum())
    if len(clean) == 32:
        candidates = [clean[:16], clean[16:]]
    elif len(clean) == 16:
        candidates = [clean]
    else:
        await message.answer(_tr("service.gmail.invalid_password", language))
        return
    err = None
    accepted = None
    for cand in candidates:
        err = _imap_check(email, cand)
        if err is None:
            accepted = cand
            break
    if accepted is None:
        await message.answer(_tr("service.gmail.check", language, error=err or _tr("common.error", language)))
        return
    db_helpers.set_user_setting(message.from_user.id, "gmail_app_password", accepted)
    db_helpers.set_user_setting(message.from_user.id, "gmail_email", email)
    await state.clear()
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    note = _tr("service.gmail.note32", language) if len(candidates) > 1 else ""
    await message.answer(
        _tr("service.gmail.connected", language, email=html.escape(email), note=note),
        reply_markup=main_menu(language),
    )


# ------------------------------------------------------- документы (PDF/DOCX/TXT)

def _extract_doc_text(name: str, payload: bytes) -> str | None:
    low = name.lower()
    try:
        if low.endswith(".pdf"):
            from pypdf import PdfReader
            from io import BytesIO as _BIO

            reader = PdfReader(_BIO(payload))
            pages = [(pg.extract_text() or "") for pg in reader.pages[:60]]
            return "\n".join(pages).strip() or None
        if low.endswith((".docx", ".doc")):
            from docx import Document as _Doc
            from io import BytesIO as _BIO2

            d = _Doc(_BIO2(payload))
            parts = [p.text for p in d.paragraphs[:2000]]
            for t in d.tables[:40]:
                for row in t.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
            return "\n".join(x for x in parts if x).strip() or None
        if low.endswith((".txt", ".md", ".csv", ".py", ".js", ".html", ".css", ".json", ".log", ".xml", ".yaml", ".yml")):
            return payload.decode("utf-8", errors="replace").strip() or None
    except Exception:
        return None
    return None


def _document_media_kind(doc) -> str | None:
    """Route audio/video sent as documents to the media pipeline."""
    mime = (getattr(doc, "mime_type", "") or "").lower()
    name = (getattr(doc, "file_name", "") or "").lower()
    if mime.startswith("video/") or name.endswith((".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg")):
        return "video"
    if mime.startswith("audio/") or name.endswith((".ogg", ".mp3", ".m4a", ".wav", ".flac", ".opus", ".aac", ".wma")):
        return "audio"
    return None


@router.message(F.document)
async def on_document(message: Message, bot: Bot, state: FSMContext):
    import tempfile

    language = _language_for(message.from_user.id)
    doc = message.document
    media_kind = _document_media_kind(doc)
    if media_kind == "video":
        await _handle_video_message(message, bot, media=doc)
        return
    if media_kind == "audio":
        await on_voice(message, state, bot, media=doc)
        return
    name = doc.file_name or _tr("common.document", language)
    if doc.file_size and doc.file_size > 10_000_000:
        await message.answer(_tr("document.too_large", language))
        return
    thinking: Message = await message.answer(_tr("document.reading", language))
    f = await bot.get_file(doc.file_id)
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        await bot.download_file(f.file_path, tmp)
        path = tmp.name
    try:
        payload = open(path, "rb").read()
    finally:
        import os as _os

        _os.unlink(path)
    text = _extract_doc_text(name, payload)
    if text is None:
        try:
            await thinking.edit_text(_tr(
                "document.unsupported", language,
                extension=html.escape(name.rsplit(".", 1)[-1]),
            ))
        except TelegramBadRequest:
            pass
        return
    text = text[:40000]
    doc_id = db.save_doc(message.from_user.id, name, text)
    question = (message.caption or "").strip()
    if question:
        _auto_profile(message.from_user.id, question)
    if not question:
        question = _tr("document.default_question", language)
    try:
        await thinking.edit_text(_tr(
            "document.read_status", language,
            name=html.escape(name), size=len(text) // 1024,
        ))
    except TelegramBadRequest:
        pass
    uid = message.from_user.id
    row = db.ensure_user(uid)
    tier = norm_tier(row["model"])
    result = await chat(
        _tr(
            "document.chat_prompt", language,
            name=name, text=text[:15000], question=question,
        ),
        mode="text",
        memory=db.get_memory(uid),
        history=db.get_history(uid),
        tier=tier,
    )
    db.add_history(uid, "user", f"[документ: {name}] {question}")
    db.add_history(uid, "assistant", result)
    await _deliver_llm(message, thinking, f"📄 {name}: {question}", result, uid)
    await message.answer(
        _tr("document.saved", language, id=doc_id),
        reply_markup=main_menu(language),
    )
    await _follow_up(message)


@router.message(Command("allow", ignore_case=True))
async def adm_allow(message: Message):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
        await message.answer(_tr("admin.allow_format", language))
        return
    db.approve_user(int(parts[1]))
    await message.answer(_tr("admin.access_opened", language, id=parts[1]))


@router.message(Command("deny", ignore_case=True))
async def adm_deny(message: Message):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
        await message.answer(_tr("admin.deny_format", language))
        return
    db.revoke_user(int(parts[1]))
    await message.answer(_tr("admin.access_closed", language, id=parts[1]))


USERS_PAGE_SIZE = 10


def _format_users_page(rows: list[dict], total: int, approved_total: int, page: int, pages: int, language: str | None = None) -> str:
    """Компактный HTML-список без имён/ID, которых нет в БД."""
    language = language or i18n.current_language()
    lines = [
        _tr("admin.users.title", language, total=total),
        _tr("admin.users.open", language, open=approved_total, page=page, pages=pages),
    ]
    if not rows:
        lines.append(_tr("admin.users.empty", language))
    for row in rows:
        name = " ".join(
            str(row.get(key) or "").strip() for key in ("first_name", "last_name")
        ).strip() or _tr("admin.users.name_missing", language)
        username = str(row.get("username") or "").strip().lstrip("@")
        identity = f"@{html.escape(username)}" if username else _tr("admin.users.username_missing", language)
        uid = int(row["user_id"])
        if uid in config.ADMIN_IDS:
            status = _tr("admin.users.admin", language)
        elif row.get("approved"):
            status = _tr("admin.users.open_status", language)
        else:
            status = _tr("admin.users.closed_status", language)
        lines.append(f"▸ <b>{html.escape(name)}</b> · ID <code>{uid}</code>")
        lines.append(f"  {identity} · {status}")
    lines.append(_tr("admin.users.footer", language))
    if page < pages:
        lines.append(_tr("admin.users.next", language, page=page + 1))
    return "\n".join(lines)


async def _refresh_user_profiles(bot: Bot, rows: list[dict]) -> None:
    """Дозаполнить старые записи, не превышая 10 Bot API-запросов на страницу."""
    if bot is None:
        return
    for row in rows:
        try:
            chat = await asyncio.wait_for(bot.get_chat(row["user_id"]), timeout=4)
            chat_type = getattr(chat, "type", None)
            if chat_type is not None and getattr(chat_type, "value", chat_type) != "private":
                continue
            db.update_profile(
                row["user_id"],
                username=getattr(chat, "username", None),
                first_name=getattr(chat, "first_name", None),
                last_name=getattr(chat, "last_name", None),
            )
        except Exception:
            # Бот мог быть заблокирован или профиль недоступен — показываем сохранённое.
            pass
        await asyncio.sleep(0.05)


@router.message(Command("users", ignore_case=True))
async def adm_users(message: Message, bot: Bot):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    parts = (message.text or "").split()
    if len(parts) > 2 or (len(parts) == 2 and not parts[1].isdigit()):
        await message.answer(_tr("admin.users.format", language))
        return
    page = max(1, int(parts[1])) if len(parts) == 2 else 1
    total = db.user_count()
    pages = max(1, (total + USERS_PAGE_SIZE - 1) // USERS_PAGE_SIZE)
    if page > pages:
        await message.answer(_tr("admin.users.no_page", language, page=page, pages=pages))
        return
    rows = db.list_users(limit=USERS_PAGE_SIZE, offset=(page - 1) * USERS_PAGE_SIZE)
    if rows:
        await _refresh_user_profiles(bot, rows)
        rows = db.list_users(limit=USERS_PAGE_SIZE, offset=(page - 1) * USERS_PAGE_SIZE)
    await message.answer(_format_users_page(rows, total, db.approved_count(), page, pages, language))


@router.message(Command("who", ignore_case=True))
async def adm_who(message: Message):
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    with db._lock:
        rows = db._get().execute(
            "SELECT user_id, created_at FROM users WHERE approved = 1 "
            "ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
    if not rows:
        await message.answer(_tr("admin.list_empty", language))
        return
    lines = "\n".join(f"▸ <code>{r['user_id']}</code> · {r['created_at']}" for r in rows)
    await message.answer(
        _tr("admin.who_title", language, count=len(rows)) + "\n" + lines + "\n"
        + _tr("admin.who_footer", language)
    )


@router.message(Command("addkey", ignore_case=True))
async def adm_addkey(message: Message):
    """Hot-swap a key for a fixed provider, never a fixed model/route.

    /addkey KEY [neon|cheaptoken]. The historical one-argument form defaults
    to Neon, except for the known sk-ct- CheapToken prefix. flash/carbon are
    accepted as aliases for the shared CheapToken key.
    """
    if not _admin(message):
        return
    language = _language_for(message.from_user.id)
    from providers.qwen import fixed_route

    parts = (message.text or "").split()
    if len(parts) not in (2, 3) or len(parts[1]) < 8:
        await message.answer(_tr("admin.addkey_format", language))
        return
    new_key = parts[1]
    target = parts[2].lower() if len(parts) == 3 else (
        "cheaptoken" if new_key.startswith("sk-ct-") else "neon"
    )
    target = {
        "flash": "cheaptoken", "carbon": "cheaptoken", "ct": "cheaptoken",
        "cheapdev": "neon",
    }.get(target, target)
    if target not in ("neon", "cheaptoken"):
        await message.answer(_tr("admin.addkey_format", language))
        return

    route_tiers = ("flash", "carbon") if target == "cheaptoken" else ("neon",)
    setting = "cheaptoken_api_key" if target == "cheaptoken" else "text_api_key"
    status: Message = await message.answer(_tr("admin.checking_key", language))
    try:
        answers = []
        for tier in route_tiers:
            route = fixed_route(tier)
            if route is None or not route[0] or not route[2]:
                raise ProviderNotConfigured()
            base, _old_key, model, _label = route
            # Test before writing: a bad key can never temporarily displace the
            # working key, and a failed attempt needs no destructive rollback.
            answers.append(await _test_admin_key(base, model, new_key, language))
        db.admin_set_setting(setting, new_key)
    except Exception as e:
        await status.edit_text(_tr(
            "admin.key_failed", language,
            error=html.escape(_redact_admin_text(e, new_key)[:120]),
        ))
        return
    answer = _redact_admin_text(" | ".join(answers), new_key)
    await status.edit_text(_tr(
        "admin.key_replaced_fixed", language, target=target,
        answer=html.escape(answer[:80]),
    ))


_SERVICE_MESSAGE_FIELDS = (
    "web_app_data", "pinned_message", "new_chat_members", "left_chat_member",
    "chat_owner_left", "chat_owner_changed", "new_chat_title", "new_chat_photo",
    "delete_chat_photo", "group_chat_created", "supergroup_chat_created",
    "channel_chat_created", "message_auto_delete_timer_changed",
    "migrate_to_chat_id", "migrate_from_chat_id", "invoice", "successful_payment",
    "refunded_payment", "chat_shared", "connected_website", "passport_data",
    "chat_background_set", "video_chat_scheduled", "video_chat_started",
    "video_chat_ended", "video_chat_participants_invited",
    "direct_message_price_changed", "paid_message_price_changed",
    "paid_messages_waived", "community_chat_added", "community_chat_removed",
    "community_chat_joined",
)


def _is_service_message(message: Message) -> bool:
    """Service updates must not produce a user-facing fallback answer."""
    return any(getattr(message, field, None) for field in _SERVICE_MESSAGE_FIELDS)


@router.message()
async def fallback(message: Message, state: FSMContext):
    """Сюда попадают только когда бот вне ожидания промпта.
    Текстовое сообщение от юзера — отвечаем в режиме текста (не теряем диалог)."""
    if _is_service_message(message):
        return
    if message.photo:
        await _handle_photo_analysis(message)
        return
    if message.text and not message.text.startswith("/"):
        # The unified chat is the default; no mode button is required.
        await state.set_state(Wait.prompt)
        await state.update_data(mode="auto")
        db.set_mode(message.from_user.id, "auto")
        await on_prompt(message, state, None)
        return
    await state.clear()
    language = _language_for(message.from_user.id)
    await message.answer(
        _tr("fallback.unknown", language),
        reply_markup=main_menu(language),
    )
