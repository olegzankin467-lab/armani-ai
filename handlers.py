"""ARMANI AI — Telegram-бот (паритет сайта armani-ai.pages.dev).

Уровни моделей Flash/Neon/Carbon, память (инструкции), чат-сессии с
переименованием/удалением/расшариванием, поиск в интернете, картинки и
фото→арт через FLUX.2, мини-приложение для длинных ответов, ETA-таймер.
"""

import asyncio
import logging

log = logging.getLogger("armani")
import html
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
import photos
import db_helpers
from providers import (
    ProviderError,
    effective_text_key,
    ProviderNotConfigured,
    analyze_photo,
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


class Memory(StatesGroup):
    input = State()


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


class AccessGate(BaseMiddleware):
    """Приватный режим: чужие апдейты молча игнорируются (токены не тратятся).

    Пропускаются: админы, одобренные (/allow или код-приглашение),
    и только /start у чужих — чтобы они могли ввести код.
    """

    async def __call__(self, handler, event: TgUpdate, data):
        if config.ACCESS_MODE != "private":
            return await handler(event, data)
        obj = (
            event.message
            or event.callback_query
            or event.my_chat_member
            or event.pre_checkout_query
            or event.chat_join_request
        )
        user = getattr(obj, "from_user", None)
        if user is None:
            return await handler(event, data)
        if _is_admin(user.id) or db.is_approved(user.id):
            return await handler(event, data)
        # чужой: пропускаем только /start (ввод кода-приглашения)
        if event.message and (event.message.text or "").startswith("/start"):
            return await handler(event, data)
        return  # всё остальное молча игнорируем




def norm_tier(model_in_db: str) -> str:
    if model_in_db in config.TIERS:
        return model_in_db
    return config.TIER_BY_LEGACY.get(model_in_db, config.DEFAULT_TIER)


# ------------------------------------------------------------------ клавиатуры

UNNAMED_TITLES = ("New chat", "Мой чат")


def _is_unnamed(title: str) -> bool:
    return title in UNNAMED_TITLES or title.startswith("Чат ·") or title.startswith("Чат ")


async def _autoname_chat(user_id: int, prompt: str):
    """Нейронка даёт чату короткое точное имя по первому сообщению (New chat → «Поиск о Роналду»)."""
    try:
        chat_id = db.get_current_chat(user_id)
        chat_row = db.get_chat(chat_id)
        if not chat_row or not _is_unnamed(chat_row["title"]):
            return
        name = await chat(
            "Придумай очень короткое и точное название для этого диалога (2–4 слова). "
            "Только название: без кавычек, без точки в конце. "
            "Примеры: «Поиск о Роналду», «Рецепт пирога», «Код для C#».\n\n"
            f"Первое сообщение пользователя: {prompt[:500]}",
            mode="text", memory="", history=None, tier="flash",
        )
        name = name.strip().strip('\"«»„““').splitlines()[0][:60]
        if name:
            db.rename_chat(user_id, chat_id, name)
    except Exception:
        pass  # имя не критично — останется New chat


def return_kb() -> InlineKeyboardMarkup:
    """Кнопка возврата в меню — под подсказками."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ В меню", callback_data="menu")
    ]])


def main_menu() -> InlineKeyboardMarkup:
    """Главное меню: широкие стандартные кнопки Telegram, без декоративных перегрузок."""
    history_button = (
        InlineKeyboardButton(
            text="🗂 История",
            web_app=WebAppInfo(url=f"{config.PUBLIC_URL}/chatsapp"),
        )
        if config.WEBAPP_READY and config.PUBLIC_URL
        else InlineKeyboardButton(text="🗂 История", callback_data="history")
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💬 Текст", callback_data="mode:text")],
            [InlineKeyboardButton(text="💻 Код", callback_data="mode:code")],
            [InlineKeyboardButton(text="🎨 Картинка", callback_data="mode:image")],
            [InlineKeyboardButton(text="🤖 Агент", callback_data="mode:agent")],
            [InlineKeyboardButton(text="⚙️ Модель", callback_data="models")],
            [history_button],
            [InlineKeyboardButton(text="🧠 Память", callback_data="meminfo")],
            [InlineKeyboardButton(text="📁 Файлы", callback_data="filesui")],
            [InlineKeyboardButton(text="🔗 Сервисы", callback_data="svcopen")],
        ]
    )


def _tier_menu_parts(tier: str) -> tuple[dict, str, str]:
    """Надписи только для пользовательского меню; административные коэффициенты остаются в TIERS."""
    t = config.TIERS[tier]
    return t, t["emoji"], t.get("menu_mult", t["mult"])


def models_keyboard(current: str) -> InlineKeyboardMarkup:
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
    rows.append([InlineKeyboardButton(text="↩️ В меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def history_keyboard(user_id: int) -> InlineKeyboardMarkup:
    """Единственный вход к чатам: мини-ап с вкладками (весь менеджмент там)."""
    if config.WEBAPP_READY and config.PUBLIC_URL:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="🗂 История чатов",
                web_app=WebAppInfo(url=f"{config.PUBLIC_URL}/chatsapp"),
            )
        ]])
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🗂 Чаты недоступны (нет мини-апа)", callback_data="noop")
    ]])


def memory_keyboard(has_memory: bool) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="✏️ Изменить", callback_data="memory_edit")]]
    if has_memory:
        rows.append([InlineKeyboardButton(text="🗑 Очистить", callback_data="memory_clear")])
    rows.append([InlineKeyboardButton(text="↩️ В меню", callback_data="menu")])
    rows.append([
        InlineKeyboardButton(
            text="🗂 История",
            web_app=WebAppInfo(url=f"{config.PUBLIC_URL}/chatsapp"),
        ) if config.WEBAPP_READY and config.PUBLIC_URL else InlineKeyboardButton(text="🗂 История", callback_data="history")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


_IMAGE_INTENT_RE = re.compile(
    # «нарисуй/нарисовать …» — глагол рисования сам по себе (кроме вопроса «как нарисовать»)
    r"(?<!как )(?<!Как )\b(нарисуй|нарисуйте|нарисовать)\b"
    # остальные глаголы-команды — только рядом с «картинкой/изображением/…»
    r"|\b(сгенерируй|сгенерируйте|создай|создайте|сделай|сделайте|покажи|покажите|хочу|нужна|нужен)\b[^.]{0,60}?"
    r"\b(картинк|изображени|рисунок|рисов|пейзаж|портрет|логотип|лого\b|аватарк|аватар|аву\b|ава\b|иконк|обои|арт\b|фото)",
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


MODE_INFO = {
    "text": "💬 Текст\n\nПришли вопрос — отвечу с учётом памяти и контекста чата.",
    "code": "💻 Код\n\nПришли задачу — напишу код.",
    "image": "🎨 Картинка\n\nОпиши, что нарисовать.\nИли пришли фото с подписью, что сделать — перерисую.",
    "agent": "🤖 Агент\n\nАвтономный исполнитель: сам планирует шаги, пишет и проверяет код, "
             "ищет в интернете, ведёт заметки, работает с GitHub (после привязки).\n\n"
             "Примеры: «сделай сайт-визитку кофейни», «найди цены на турки и сравни», "
             "«напиши и протестируй функцию…»",
}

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


def _split_plain(text: str) -> list[str]:
    """Обычный текст: markdown -> HTML, режем по строкам, если не влезает."""
    esc = _md_to_html(text)
    if len(esc) <= HTML_LIMIT:
        return [esc] if esc.strip() else []
    out: list[str] = []
    buf = ""
    for ln in esc.split("\n"):
        if buf and len(buf) + len(ln) + 1 > HTML_LIMIT:
            out.append(buf)
            buf = ln
        else:
            buf = f"{buf}\n{ln}" if buf else ln
    if buf.strip():
        out.append(buf)
    return out


def _split_block(lang: str, code: str) -> list[str]:
    """Код-блок: если не влезает — режем по строкам, каждый кусок со своими тегами."""
    whole = _fmt_block(lang, code)
    if len(whole) <= HTML_LIMIT:
        return [whole]
    chunks: list[str] = []
    buf = ""
    for ln in code.rstrip().split("\n"):
        cand = f"{buf}\n{ln}" if buf else ln
        if buf and len(html.escape(cand)) > HTML_LIMIT - 40:
            chunks.append(buf)
            buf = ln
        else:
            buf = cand
    if buf:
        chunks.append(buf)
    return [_fmt_block(lang, c) for c in chunks]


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
        merged[-1] += "\n\n… (ответ сокращён)"
    return merged or ["(пустой ответ)"]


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
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Продолжить", callback_data="follow:stay")],
        [InlineKeyboardButton(text="➕ Новый чат", callback_data="follow:new")],
        [InlineKeyboardButton(text="☰ Меню", callback_data="menu")],
    ])
    try:
        await message.answer("Что дальше?", reply_markup=kb)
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


MODE_EMOJI = {"text": "💬", "code": "💻", "image": "🎨", "agent": "🤖"}
MODE_LABEL = {
    "text": "Текст",
    "code": "Код",
    "image": "Генерация",
    "agent": "Агент",
}


def status_line(user_row) -> str:
    tier = norm_tier(user_row["model"])
    t = config.TIERS[tier]
    try:
        chat = db.get_chat(db.get_current_chat(user_row["user_id"]))
        chat_str = chat["title"] if chat else "—"
    except Exception:
        chat_str = "—"
    try:
        mode = user_row["mode"] if "mode" in user_row.keys() else "text"
    except Exception:
        mode = "text"
    return (
        f"{t['label']} {t['emoji']} · {chat_str} 📜"
        f" · {MODE_LABEL.get(mode, 'Текст')} {MODE_EMOJI.get(mode, '💬')}"
    )


# ------------------------------------------------------------- ETA-таймер

def eta_seconds(mode: str, tier: str) -> int:
    base = {"text": 15, "code": 18, "image": 40, "photo": 45, "agent": 90}.get(mode, 20)
    if mode in ("text", "code"):
        base *= {"flash": 1.0, "neon": 1.6, "carbon": 2.2}.get(tier, 1.0)
    return int(base)


async def run_with_eta(status: Message, coro, total: int, label: str = "⏳ Думаю"):
    """Вращает статус с обратным отсчётом, пока выполняется генерация."""
    task = asyncio.create_task(coro)
    t0 = time.monotonic()
    while True:
        done, _pending = await asyncio.wait({task}, timeout=5)
        if done:
            return task.result()
        elapsed = int(time.monotonic() - t0)
        left = max(0, total - elapsed)
        if left > 0:
            text = f"{label}… осталось ~{left} с"
        else:
            text = f"{label}… финализирую"
        try:
            await status.edit_text(text)
        except TelegramBadRequest:
            pass


# ---------------------------------------------------------------------- старт

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, command: CommandObject):
    await state.clear()
    uid = message.from_user.id
    # приватный режим: вход только по одноразовой ссылке-приглашению
    if config.ACCESS_MODE == "private" and not _is_admin(uid):
        payload = (command.args or "").strip()
        if payload and db.redeem_invite(payload, uid):
            db.approve_user(uid)
            await message.answer(
                "🔑 Приглашение принято — доступ открыт. Добро пожаловать!"
            )
        elif payload and payload == config.INVITE_CODE:
            db.approve_user(uid)
            await message.answer("🔑 Код принят — доступ открыт.")
        elif config.ACCESS_SILENT:
            return  # чужой без кода: бот молчит, будто не существует
        else:
            await message.answer(
                "🔒 <b>Приватный бот</b>\n\n"
                "Доступ — по личному приглашению владельца."
            )
            return
    row = db.ensure_user(uid)
    await message.answer(
        f"<b>ARMANI AI</b> · привет, {html.escape(message.from_user.first_name or '')}\n"
        f"{status_line(row)}\n\nВыбери режим:",
        reply_markup=main_menu(),
    )



@router.message(Command("new"))
async def cmd_new(message: Message, state: FSMContext):
    cid = db.create_chat(message.from_user.id)
    chat = db.get_chat(cid)
    _ART_LAST.pop(message.from_user.id, None)
    _ART_PHOTO.pop(message.from_user.id, None)  # /new = новый лист: ожидающее фото умирает (баг 27.12:
    # без очистки /new+Текст съедал вопрос как инструкцию правки старого фото)
    db.set_mode(message.from_user.id, "text")
    await state.clear()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    await message.answer(
        f"🆕 Новый чат создан: <b>{html.escape(chat['title'])}</b>\n"
        "Контекст чистый — просто пиши, я в режиме текста.",
        reply_markup=main_menu(),
    )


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


@router.message(Command("files"))
async def cmd_files(message: Message):
    from pathlib import Path as _P

    root = _P("/data/workspace") if _P("/data").is_dir() else _P("workspace")
    base = root / str(message.from_user.id)
    files = _workspace_files(message.from_user.id)
    if not files:
        await message.answer(
            "📁 Папка агента пуста.\n"
            "Когда агент создаёт файлы (сайты, код, картинки) — они появляются здесь, "
            "и их можно забрать кнопками."
        )
        return
    total_kb = sum(f.stat().st_size for f in files) // 1024
    rows = [
        [InlineKeyboardButton(text="📦 Скачать всё (архив)", callback_data="zipall")],
    ]
    if (base / "index.html").is_file() and config.PUBLIC_URL:
        tok = db_helpers.ensure_site_token(message.from_user.id)
        rows.append([InlineKeyboardButton(
            text="🌐 Открыть сайт (превью)",
            url=f"{config.PUBLIC_URL}/site/{tok}",
        )])
    rows += [
        [InlineKeyboardButton(
            text=f"📄 {str(f.relative_to(base))} ({f.stat().st_size // 1024} КБ)",
            callback_data=f"fl:{str(f.relative_to(base))}",
        )]
        for f in files
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=rows + [[InlineKeyboardButton(text="↩️ В меню", callback_data="menu")]])
    await message.answer(
        f"📁 <b>Файлы агента</b> ({len(files)} шт., {total_kb} КБ)\n"
        "Нажми на файл — пришлю его сюда:",
        reply_markup=kb,
    )


@router.callback_query(F.data == "runagent")
async def cb_runagent(cb: CallbackQuery, state: FSMContext):
    prompt = db_helpers.get_user_setting(cb.from_user.id, "pending_agent_prompt")
    db_helpers.delete_user_setting(cb.from_user.id, "pending_agent_prompt")
    if not prompt:
        await cb.answer("Задача не найдена — напиши её заново", show_alert=True)
        return
    await cb.answer()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    row = db.ensure_user(cb.from_user.id)
    tier = norm_tier(row["model"])
    status: Message = await cb.message.answer(f"🤖 Агент работает… ~{eta_seconds('agent', tier)} с")
    await _run_agent_task(cb.message, status, prompt, tier, "🤖 Агент работает", uid=cb.from_user.id)


@router.callback_query(F.data == "noauth")
async def cb_noauth(cb: CallbackQuery, state: FSMContext):
    prompt = db_helpers.get_user_setting(cb.from_user.id, "pending_agent_prompt")
    db_helpers.delete_user_setting(cb.from_user.id, "pending_agent_prompt")
    if not prompt:
        await cb.answer("Задача не найдена — напиши её заново", show_alert=True)
        return
    await cb.answer()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    row = db.ensure_user(cb.from_user.id)
    tier = norm_tier(row["model"])
    status: Message = await cb.message.answer("⏳ Думаю… ~15 с")
    await _run_text_task(cb.message, status, prompt, "text", row["memory"], tier, "⏳ Думаю", uid=cb.from_user.id)


@router.callback_query(F.data == "zipall")
async def cb_zipall(cb: CallbackQuery):
    data, n, total = await asyncio.to_thread(_build_zip_bytes, cb.from_user.id)
    if data is None:
        await cb.answer("Папка пуста" if n == 0 else "Слишком большой архив", show_alert=True)
        return
    from aiogram.types import BufferedInputFile

    await cb.answer()
    await cb.message.answer_document(
        BufferedInputFile(data, filename="armani-site.zip"),
        caption=f"📦 Все файлы проекта ({n} шт., {total // 1024} КБ)",
    )


@router.callback_query(F.data.startswith("fl:"))
async def cb_file(cb: CallbackQuery, bot: Bot):
    from pathlib import Path as _P

    from aiogram.types import FSInputFile

    rel = cb.data[3:]
    root = _P("/data/workspace") if _P("/data").is_dir() else _P("workspace")
    f = (root / str(cb.from_user.id) / rel).resolve()
    if not str(f).startswith(str((root / str(cb.from_user.id)).resolve())) or not f.is_file():
        await cb.answer("Файл не найден", show_alert=True)
        return
    await cb.answer()
    await cb.message.answer_document(FSInputFile(f), caption=f"📄 {rel}")


# ------------------------------------------------------- долгосрочная память

def _profile_add(user_id: int, fact: str) -> None:
    fact = fact.strip().lstrip("•-; ")[:300]
    if not fact:
        return
    cur = db.get_memory(user_id)
    low_cur = cur.lower()
    for piece in fact.split(";"):
        piece = piece.strip()[:300]
        if piece and piece.lower() not in low_cur:
            cur = (cur + "\n• " + piece).strip()[:2000]
            low_cur = cur.lower()
    db.set_memory(user_id, cur)


@router.message(Command("memory"))
async def cmd_memory(message: Message):
    mem = db.get_memory(message.from_user.id)
    if not mem:
        await message.answer(
            "🧠 <b>Долгосрочная память пуста</b>\n\n"
            "Бот запоминает важное о тебе сам по ходу chats, а ещё понимает команды:\n"
            "▸ «запомни я живу в Казани»\n"
            "▸ «запомни пиши кратко и по делу»"
        )
        return
    await message.answer(
        f"🧠 <b>Что бот помнит о тебе:</b>\n{mem}\n\n"
        "<i>/forget — забыть всё</i>"
    )


@router.message(Command("forget"))
async def cmd_forget(message: Message):
    db.set_memory(message.from_user.id, "")
    await message.answer("🧠 Память очищена — бот ничего о тебе не помнит.")


# ------------------------------------------------------- экспорт чата

@router.message(Command("export"))
async def cmd_export(message: Message):
    import tempfile
    import webapp as webapp_mod

    uid = message.from_user.id
    cid = db.get_current_chat(uid)
    chat_row = db.get_chat(cid)
    name = (chat_row["name"] if chat_row and chat_row["name"] else "Чат")[:60]
    history = db.get_history(uid, limit=200)
    if not history:
        await message.answer("Чат пуст — экспортировать нечего. Напиши что-нибудь сначала.")
        return
    rows: list[str] = []
    for m in history:
        if m["role"] == "user":
            rows.append(
                '<div class="msg user"><div class="who">👤 Ты</div>'
                f"<div>{html.escape((m.get('content') or '')[:4000])}</div></div>"
            )
        else:
            body = webapp_mod._answer_html((m.get("content") or "")[:8000])
            rows.append(f'<div class="msg bot"><div class="who">🤖 ARMANI</div><div>{body}</div></div>')
    page = (
        "<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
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
        f'<div class="sub">ARMANI AI · {len(history)} сообщений · экспорт из Telegram</div></div>'
        + "".join(rows) + "</body></html>"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(page)
        path = f.name
    from aiogram.types import FSInputFile

    await message.answer_document(
        FSInputFile(path, filename=f"armani-{name.replace(' ', '_')[:30]}.html"),
        caption=f"📜 Экспорт чата «{name}» — открой в браузере и поделись",
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменено.", reply_markup=main_menu())


# ---------------------------------------------------------------------- меню

@router.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    row = db.ensure_user(cb.from_user.id)
    try:
        await cb.message.edit_text(
            f"{status_line(row)}\n\nВыбери режим:",
            reply_markup=main_menu(),
        )
    except TelegramBadRequest:
        await cb.message.answer("Главное меню:", reply_markup=main_menu())
    await cb.answer()


@router.callback_query(F.data == "follow:stay")
async def cb_follow_stay(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.set_state(Wait.prompt)
    if "mode" not in data:
        await state.update_data(mode="text")
    await cb.answer("Продолжаем здесь")
    try:
        await cb.message.delete()  # убираем выбор, чтобы не мусорить
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "follow:new")
async def cb_follow_new(cb: CallbackQuery, state: FSMContext):
    cid = db.create_chat(cb.from_user.id)
    _ART_LAST.pop(cb.from_user.id, None)
    _ART_PHOTO.pop(cb.from_user.id, None)
    db.set_mode(cb.from_user.id, "text")
    await state.clear()
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    await cb.answer("Новый чат создан")
    try:
        await cb.message.edit_text("🆕 Новый чат создан — пиши вопрос.")
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "chatstab")
async def cb_chatstab(cb: CallbackQuery):
    """🗂 Панель чатов — мини-ап с настоящими вкладками-модулями."""
    if not config.WEBAPP_READY:
        await cb.answer("Мини-ап выключен", show_alert=True)
        return
    import webapp as _wa

    token = _wa.chats_token_create(cb.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🗂 Открыть панель чатов", url=f"{config.PUBLIC_URL}/chats/{token}"),
    ]])
    await cb.message.answer(
        "🗂 <b>Панель чатов</b>\n"
        "▸ вкладки сверху — тап → ты в том чате, видны только его сообщения\n"
        "▸ «Сделать текущим» — переключает контекст бота на выбранный чат\n"
        "▸ переименование/удаление — как раньше, в 📜 Истории",
        reply_markup=kb,
    )
    await cb.answer()


# ------------------------------------------------------- модель (Flash/Neon/Carbon)

def _tier_status_label(tier: str) -> str:
    t, emoji, menu_mult = _tier_menu_parts(tier)
    suffix = f" ({menu_mult})" if menu_mult else ""
    return f"{t['label']} {emoji}{suffix}"


def _carbon_password_valid(value: str) -> bool:
    expected = config.CARBON_PASSWORD
    if not expected:
        return False
    return secrets.compare_digest(value.strip().encode(), expected.encode())


@router.callback_query(F.data == "models")
async def cb_models(cb: CallbackQuery):
    row = db.ensure_user(cb.from_user.id)
    tier = norm_tier(row["model"])
    t = config.TIERS[tier]
    text = (
        f"Модель: сейчас <b>{_tier_status_label(tier)}</b>\n"
        f"{t['desc']}\n\nВыбери уровень:"
    )
    try:
        await cb.message.edit_text(text, reply_markup=models_keyboard(tier))
    except TelegramBadRequest:
        await cb.message.answer(text, reply_markup=models_keyboard(tier))
    await cb.answer()


@router.callback_query(F.data.startswith("setmodel:"))
async def cb_setmodel(cb: CallbackQuery, state: FSMContext):
    tier = cb.data.split(":", 1)[1]
    if tier not in config.TIERS:
        await cb.answer("Неизвестная модель", show_alert=True)
        return
    if tier == "carbon":
        if not config.CARBON_PASSWORD:
            await cb.answer("Доступ к Carbon не настроен", show_alert=True)
            return
        await state.clear()
        await state.set_state(CarbonPassword.code)
        prompt = "🔒 <b>Carbon</b>\n\nВведи пароль для доступа к модели. Отмена — /cancel"
        try:
            await cb.message.edit_text(prompt, reply_markup=return_kb())
        except TelegramBadRequest:
            await cb.message.answer(prompt, reply_markup=return_kb())
        await cb.answer("Введите пароль")
        return
    db.set_model(cb.from_user.id, tier)
    t = config.TIERS[tier]
    try:
        await cb.message.edit_text(
            f"✓ Уровень: <b>{_tier_status_label(tier)}</b>\n\n{t['desc']}",
            reply_markup=models_keyboard(tier),
        )
    except TelegramBadRequest:
        pass
    await cb.answer(f"Модель: {t['label']} {t['emoji']}")


@router.message(CarbonPassword.code)
async def on_carbon_password(message: Message, state: FSMContext):
    """Принимаем пароль отдельным FSM-состоянием, никогда не показываем его в ответе."""
    value = (message.text or "").strip()
    if not value:
        await message.answer("Введи пароль цифрами или /cancel")
        return
    if not _carbon_password_valid(value):
        await message.answer("🔒 Неверный пароль. Попробуй ещё раз или /cancel")
        return
    await state.clear()
    db.set_model(message.from_user.id, "carbon")
    # По возможности убираем сообщение с паролем из ленты; бот не обязан это делать.
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    t = config.TIERS["carbon"]
    await message.answer(
        f"✓ Доступ к <b>{t['label']}</b> открыт.\n\n{t['desc']}",
        reply_markup=models_keyboard("carbon"),
    )


# ------------------------------------------------------------- история (чаты)

@router.callback_query(F.data == "history")
async def cb_history(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    db.ensure_user(cb.from_user.id)
    current = db.get_chat(db.get_current_chat(cb.from_user.id))
    title = html.escape(current["title"]) if current else "—"
    try:
        await cb.message.edit_text(
            f"📜 Чаты · текущий: <b>{title}</b>\n"
            "Тапни чат — продолжить. ✏️ переименовать · 🗑 удалить · 📤 файл/ссылка",
            reply_markup=history_keyboard(cb.from_user.id),
        )
    except TelegramBadRequest:
        await cb.message.answer(
            "📜 История чатов:", reply_markup=history_keyboard(cb.from_user.id)
        )
    await cb.answer()


@router.callback_query(F.data == "chatnew")
async def cb_chatnew(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    cid = db.create_chat(cb.from_user.id)
    chat = db.get_chat(cid)
    _ART_LAST.pop(cb.from_user.id, None)
    _ART_PHOTO.pop(cb.from_user.id, None)
    db.set_mode(cb.from_user.id, "text")
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    await cb.answer("Новый чат создан")
    try:
        await cb.message.edit_text(
            f"🆕 Создан <b>{html.escape(chat['title'])}</b> — он теперь текущий.",
            reply_markup=history_keyboard(cb.from_user.id),
        )
    except TelegramBadRequest:
        pass

async def cb_chatopen(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    chat_id = int(cb.data.split(":", 1)[1])
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != cb.from_user.id:
        await cb.answer("Чат не найден", show_alert=True)
        return
    db.set_current_chat(cb.from_user.id, chat_id)
    db.set_mode(cb.from_user.id, "text")
    await state.set_state(Wait.prompt)
    await state.update_data(mode="text")
    await cb.answer(f"Открыт: {chat['title']}")
    try:
        await cb.message.edit_text(
            f"✓ Ты в чате <b>{html.escape(chat['title'])}</b> — пишешь сюда.",
            reply_markup=history_keyboard(cb.from_user.id),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("chatren:"))
async def cb_chatren(cb: CallbackQuery, state: FSMContext):
    chat_id = int(cb.data.split(":", 1)[1])
    await state.set_state(ChatRename.input)
    await state.update_data(chat_id=chat_id)
    await cb.message.answer("✏️ Напиши новое название чата одним сообщением.\n(/cancel — отмена)")
    await cb.answer()


@router.message(ChatRename.input)
async def on_chat_rename(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    if not text:
        await message.answer("Пришли название текстом или /cancel")
        return
    data = await state.get_data()
    db.rename_chat(message.from_user.id, data["chat_id"], text)
    await state.clear()
    await message.answer(
        f"✓ Переименовано: <b>{html.escape(text[:60])}</b>",
        reply_markup=main_menu(),
    )


@router.callback_query(F.data.startswith("chatdel:"))
async def cb_chatdel(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    chat_id = int(cb.data.split(":", 1)[1])
    db.delete_chat(cb.from_user.id, chat_id)
    await cb.answer("Чат удалён")
    try:
        await cb.message.edit_text(
            "🗑 Чат удалён.", reply_markup=history_keyboard(cb.from_user.id)
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("chatshare:"))
async def cb_chatshare(cb: CallbackQuery, bot: Bot):
    chat_id = int(cb.data.split(":", 1)[1])
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != cb.from_user.id:
        await cb.answer("Чат не найден", show_alert=True)
        return
    txt = db.chat_export_text(chat_id)
    doc = BufferedInputFile(txt.encode("utf-8"), filename=f"chat-{chat_id}.txt")
    await bot.send_document(cb.from_user.id, document=doc, caption=f"📜 Чат «{chat['title']}»")
    if config.WEBAPP_READY:
        url = f"{config.PUBLIC_URL}/chat/{chat['share_token']}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔗 Открыть как страницу", url=url)
        ]])
        await cb.message.answer("Или поделись ссылкой — страница чата в мини-приложении:", reply_markup=kb)
    await cb.answer()


# ------------------------------------------------------- память (как на сайте)

@router.callback_query(F.data == "memory")
async def cb_memory(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    row = db.ensure_user(cb.from_user.id)
    mem = row["memory"]
    mem_text = html.escape(mem) if mem else "пусто"
    text = (
        f"🧠 Память — указания для всех чатов и генераций фото.\n"
        f"Сейчас: <b>{mem_text}</b>"
    )
    try:
        await cb.message.edit_text(text, reply_markup=memory_keyboard(bool(mem)))
    except TelegramBadRequest:
        await cb.message.answer(text, reply_markup=memory_keyboard(bool(mem)))
    await cb.answer()


@router.callback_query(F.data == "memory_edit")
async def cb_memory_edit(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Memory.input)
    await cb.message.answer(
        "✏️ Напиши инструкции одним сообщением.\n\n"
        "Например: «Отвечай кратко», «Я из Москвы», «Зовите меня Дима», "
        "«Всегда добавляй эмодзи».\n\n(/cancel — отмена)"
    )
    await cb.answer()


@router.message(Memory.input)
async def on_memory_input(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    if not text:
        await message.answer("Пришли текст инструкций или /cancel")
        return
    db.set_memory(message.from_user.id, text[:1000])
    await state.clear()
    await message.answer(
        f"🧠 Память сохранена:\n\n«{html.escape(text[:1000])}»\n\n"
        "Теперь я учитываю это во всех чатах и при генерации фото.",
        reply_markup=main_menu(),
    )


@router.callback_query(F.data == "memory_clear")
async def cb_memory_clear(cb: CallbackQuery):
    db.set_memory(cb.from_user.id, "")
    try:
        await cb.message.edit_text("🧠 Память очищена.")
    except TelegramBadRequest:
        pass
    await cb.answer("Память очищена")


# ------------------------------------------------------------- выбор режима

@router.callback_query(F.data.startswith("mode:"))
async def cb_mode(cb: CallbackQuery, state: FSMContext):
    mode = cb.data.split(":", 1)[1]
    if mode not in MODE_INFO:
        await cb.answer("Неизвестный режим", show_alert=True)
        return
    if mode != "image":
        _ART_LAST.pop(cb.from_user.id, None)  # смена режима = контекст правки закрыт
        _ART_PHOTO.pop(cb.from_user.id, None)
        await state.update_data(art_photo_ready=None)
    await state.set_state(Wait.prompt)
    await state.update_data(mode=mode)
    db.set_mode(cb.from_user.id, mode)
    try:
        await cb.message.edit_text(MODE_INFO[mode], reply_markup=return_kb())
    except TelegramBadRequest:
        await cb.message.answer(MODE_INFO[mode], reply_markup=return_kb())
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


def _fmt_steps(steps: list[str]) -> list[str]:
    """Шаги агента → компактный читаемый лог без сырых URL и каш."""
    out: list[str] = []
    fails: list[str] = []
    for s in steps:
        tool = s.split("(", 1)[0].strip()
        low = s.lower()
        icon = _TOOL_ICON.get(tool, "⚙️")
        # настоящие сбои (честная «не найдено» — нормальный результат, не сбой)
        bad = any(w in low for w in (
            "ошибка инструмента", "не удался", "crash", "403", "422", "424",
            "429", "timeout", "заблокиров", "капч", "error:", "failed:", "⚠️",
        ))
        if bad:
            fails.append(tool)
            continue
        m_url = re.search(r"https?://([^/\s)]+)", s)
        domain = m_url.group(1)[:40] if m_url else ""
        if tool in ("web_fetch", "web_search", "deep_research"):
            line = f"{tool} → {domain}" if domain and tool == "web_fetch" else tool
            if "не найдено" in low or "не наш" in low:
                line += " → источников не нашёл (честный итог)"
            elif "источников не найдено" in low:
                line += " → источников не нашёл (честный итог)"
        else:
            line = re.sub(r"https?://\S+", "", s)
            line = re.sub(r"\s{2,}", " ", line).strip()
        out.append(f"{icon} {line[:80]}")
    if fails:
        uniq = sorted(set(fails))
        out.append("⚠️ " + ", ".join(uniq) + " — часть источников не ответила, но работа продолжена")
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
    """Сложная задача (регекс или >700 символов) с flash/neon автоматически
    поднимается до carbon: платный qwen4-max первым, gpt-oss-120b и gemini-pro
    подстраховкой. Выбранный carbon не трогаем, простые запросы не удорожаем."""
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
    непотоковый путь каскада. Сложные задачи авто-эскалируются на carbon."""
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
    if len(db.get_history(uid)) % 6 == 0:
        asyncio.create_task(_auto_profile(uid))
    try:
        await _deliver_llm(message, status, prompt, result, uid)
    except Exception as e:
        log.warning("deliver fail: %s", e)
        try:
            await message.answer(html.escape((result or "Пустой ответ")[:3500]))
        except Exception:
            pass
    await _follow_up(message)


async def _run_agent_task(message: Message, status: Message, prompt: str, tier: str, label: str, uid: int | None = None):
    """Полный агентный цикл: задача -> шаги -> финал. ВСЁ со страховками.
    Агентные задачи сложные по определению — эскалация на carbon."""
    uid = uid or message.from_user.id
    tier = _escalate_tier(prompt, tier)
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
        result, steps = f"⚠️ Агент упал с ошибкой ({type(e).__name__}). Попробуй ещё раз — задача не потеряна.", []
    result = result or "⚠️ Агент вернул пустой ответ — попробуй переформулировать."
    db.add_history(uid, "user", f"[агент] {prompt}")
    db.add_history(uid, "assistant", result)
    if steps:
        await _safe_edit(status, "🤖 Как работал агент:\n" + "\n".join(f"▸ {s}" for s in _fmt_steps(steps[-12:])))
        await asyncio.sleep(0.3)  # Telegram применяет правки по порядку
    try:
        await _deliver_llm(message, status, f"🤖 Агент: {prompt}", result, uid)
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
            "📦 <b>Проект обновлён</b> — забирай как удобно:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🖥 Открыть сайт", url=f"{config.PUBLIC_URL}/site/{tok}"),
                InlineKeyboardButton(text="📦 Скачать архив", callback_data="zipall"),
            ]]),
        )
    await _follow_up(message)


async def _auto_profile(user_id: int):
    """Фоновое извлечение постоянных фактов о юзере из свежего диалога (flash, дёшево)."""
    try:
        hist = db.get_history(user_id, limit=6)
        if not hist:
            return
        convo = "\n".join(f"{'ЮЗЕР' if m['role']=='user' else 'БОТ'}: {(m.get('content') or '')[:300]}" for m in hist)
        r = await chat(
            "Из диалога извлеки ТОЛЬКО устойчивые факты О ПОЛЬЗОВАТЕЛЕ, полезные для будущих ответов "
            "(город, профессия, предпочтения в стиле ответов, постоянные проекты, известные данные). "
            "Временные/случайные вещи игнорируй. Если фактов нет — верни ровно NOTHING. "
            "Формат: факты через ; без вступлений. Диалог:\n" + convo,
            mode="text", tier="flash",
        )
        r = (r or "").strip()
        if r and r.upper() != "NOTHING" and len(r) < 800:
            _profile_add(user_id, r)
    except Exception:
        pass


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
            InlineKeyboardButton(text="📄 Полный ответ", web_app=WebAppInfo(url=url))
        ]])
        try:
            await status.edit_text(
                preview + "\n\n<i>▸ Ответ длинный — целиком в мини-приложении</i>",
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
    r"(встав|замени|перерис|перенес|поменя|исправ|убери|убрал|удал|добав|налож|"
    r"улучш|сдела|отредактир|обои|сочнее|четче|ярче)", re.IGNORECASE)

_TOOL_KB = InlineKeyboardMarkup(inline_keyboard=[[
    InlineKeyboardButton(text="✨ Улучшить", callback_data="imgtool:up"),
    InlineKeyboardButton(text="🧹 Убрать фон", callback_data="imgtool:bg"),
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
    status: Message = await message.answer("🧹 Убираю фон…" if kind == "bg" else "✨ Улучшаю качество…")
    if kind == "bg":
        out = await asyncio.to_thread(remove_bg, data)
        if not out:
            await status.edit_text(
                "🧹 Фон слишком пёстрый — вырезать без косяков не смогу.\n"
                "Попробуй фото с однотонным фоном или пришли это же фото в режиме 🖼 Картинка."
            )
            return
        await status.delete()
        await message.answer_document(
            BufferedInputFile(out, filename="transparent.png"),
            caption="🧹 Фон убран — PNG с прозрачностью",
            reply_markup=_TOOL_KB,
        )
    else:
        out = await asyncio.to_thread(enhance_image, data)
        await status.delete()
        await message.answer_photo(
            BufferedInputFile(out, filename="enhanced.jpg"),
            caption="✨ Готово: апскейл ×2 + детализация",
            reply_markup=_TOOL_KB,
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
            await rep_msg.answer(f"📷 Фото получены ({len(photos)} шт). Напиши, что с ними сделать.")
        else:
            await _handle_photo_analysis(rep_msg, bot, images=photos)
        return

    # инструменты работают и на альбоме: применяем к выбранному фото
    if _TOOL_BG_RE.search(caption) or (_TOOL_UP_RE.search(caption) and mode != "image"):
        kind = "bg" if _TOOL_BG_RE.search(caption) else "up"
        await _run_photo_tool(rep_msg, uid, kind, photos[_pick_insert_photo(caption, photos)])
        return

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
        await cb.answer("Фото не найдено — пришли его заново (или прошло >30 мин)", show_alert=True)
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
    status: Message = await message.answer("🎨 Смотрю фото…")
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
            await message.answer("Фото получено. Напиши, что с ним сделать.")
            return

        tier = norm_tier(user_row["model"])
        art_prompt = await run_with_eta(
            status,
            transform_prompt(photos, instr, memory=user_row["memory"]),
            total=25,
            label="📝 Составляю промпт",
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
            create_image(art_prompt, ref_image=ref_bytes, ref_url=ref_url),
            total=60,
            label="🎨 Рисую",
        )
        await _send_picture(message, status, img_bytes, model, instr)
        _art_last_put(uid, img_bytes)  # следующая инструкция продолжает эту правку
        # остаёмся в режиме Картинка (раньше state.clear() выкидывал юзера из потока:
        # «И фотореализма добавь» уходило в текстовый чат — скрин IMG_2531)
        await state.set_state(Wait.prompt)
        await state.update_data(mode="image")
    except ProviderError as e:
        logging.warning("Каскад картинок исчерпан: %s", e)
        await status.edit_text(
            "🎨 Все генераторы картинок сейчас перегружены.\n"
            "Попробуй ещё раз через пару минут — обычно это помогает."
        )
    except Exception as e:
        logging.warning("Сбой в режиме картинки: %s", e)
        await status.edit_text(
            "🎨 Что-то пошло не так при рисовании. Попробуй ещё раз — "
            "если повторится, нажми 🆕 Новый чат и отправь запрос заново."
        )


async def _photo_auto_retry(message: Message, status: Message, image_bytes: bytes,
                            q: str, row, tier: str) -> None:
    """Одна фоновая попытка анализа фото через ~42с после исчерпания каскада."""
    from providers.qwen import ProviderError, analyze_photo

    await asyncio.sleep(42)
    try:
        result = await run_with_eta(
            status,
            analyze_photo(image_bytes, q, memory=row["memory"], tier=tier,
                          history=db.get_history(message.from_user.id)),
            total=120, label="🔍 Вторая попытка",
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
            await status.edit_text(
                "🔍 Не получилось рассмотреть фото и со второй попытки.\n"
                "Отправь его ещё раз через пару минут."
            )
        except Exception:
            pass


async def _handle_photo_analysis(message: Message, bot: Bot | None = None,
                                 images: list[bytes] | None = None):
    bot = bot or message.bot
    row = db.ensure_user(message.from_user.id)
    album_images = images
    status: Message = await message.answer("⏳ Смотрю…")
    try:
        image_bytes = _shrink_for_vision(await _download_photo_message(message, bot))
        q = (message.caption or "").strip() or "Опиши, что на изображении, и дай полезные комментарии."
        tier = norm_tier(row["model"])
        history = db.get_history(message.from_user.id)  # контекст диалога!
        result = await run_with_eta(
            status,
            analyze_photo(image_bytes, q, memory=row["memory"], tier=tier, history=history,
                          images=album_images),
            total=eta_seconds("photo", tier),
            label="🔍 Анализирую фото",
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
        logging.warning("Vision-каскад исчерпан: %s", e)
        # авто-ретрай через ~42с: квоты gemini обновляются поминутно, дешёвые
        # модели успевают отдохнуть — чаще всего вторая попытка отвечает
        await status.edit_text("🔍 Нейросети перегружены — попробую ещё раз сам через ~40 с…")
        asyncio.create_task(_photo_auto_retry(message, status, image_bytes, q, row, tier))
    except Exception as e:
        logging.warning("Сбой анализа фото: %s", e)
        await status.edit_text(
            "🔍 Что-то пошло не так с фото. Попробуй отправить его ещё раз."
        )


# ------------------------------------------------------------------ генерация

@router.message(F.voice | F.audio)
async def on_voice(message: Message, state: FSMContext, bot: Bot):
    """Голосовые и аудио → whisper распознаёт → работает как обычный текстовый запрос."""
    row = db.ensure_user(message.from_user.id)
    status: Message = await message.answer("🎙 Слушаю…")
    try:
        f = message.voice or message.audio
        tg_file = await bot.get_file(f.file_id)
        buf = await bot.download_file(tg_file.file_path)
        raw = buf.read()
        data = await raw if asyncio.iscoroutine(raw) else raw
        mime = getattr(f, "mime_type", None) or "audio/ogg"
        txt = await run_with_eta(
            status,
            transcribe_voice(data, mime),
            total=25,
            label="🎙 Распознаю речь",
        )
        if not (txt or "").strip().strip(".,!?—-… «»\"'"):
            await status.edit_text("🎙 Не разобрал речь — скажи ещё раз, чуть ближе к микрофону.")
            return
        await status.edit_text(f"🎙 Ты сказал: «{html.escape(txt[:180])}»")
        msg2 = message.model_copy(update={"text": txt, "voice": None, "audio": None})
        await state.set_state(Wait.prompt)
        prev_mode = (await state.get_data()).get("mode") or (row["mode"] if "mode" in row.keys() else "text")
        if _IMAGE_INTENT_RE.search(txt):
            vmode = "image"      # голосом попросил картинку → рисуем
        elif prev_mode in ("image", "agent", "code"):
            vmode = prev_mode    # выбранный режим уважаем
        else:
            vmode = "text"
        await state.update_data(mode=vmode)
        db.set_mode(message.from_user.id, vmode)
        await on_prompt(msg2, state, bot)
    except ProviderNotConfigured:
        await status.edit_text("🎙 Распознавание речи недоступно — напиши запрос текстом.")
    except ProviderError as e:
        logging.warning("STT каскад исчерпан: %s", e)
        await status.edit_text("🎙 Не получилось разобрать речь. Попробуй ещё раз или напиши текстом.")
    except Exception as e:
        logging.warning("Сбой обработки голосового: %s", e)
        await status.edit_text("🎙 Что-то пошло не так с голосовым. Напиши запрос текстом — отвечу как обычно.")


@router.message(Wait.prompt, ~F.text.startswith("/"))
async def on_prompt(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    mode = data.get("mode", "text")
    row = db.ensure_user(message.from_user.id)
    tier = norm_tier(row["model"])

    # фото: инструменты («убери фон»/«улучши») раньше всего, затем перерисовка/анализ
    if message.photo and message.media_group_id:
        await _album_add(message, bot, state)
        return
    if message.photo:
        if await _try_photo_tool(message, bot, mode):
            return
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
        await message.answer("Пришли промпт текстом.")
        return

    # «сгенерируй картинку…» из текста или голоса — молча едем в режим Картинка
    if mode == "text" and _IMAGE_INTENT_RE.search(prompt):
        mode = "image"
        await state.update_data(mode="image")
        db.set_mode(message.from_user.id, "image")

    # «запомни …» — прямая запись в долгосрочную память
    if mode in ("text", "code", "agent") and prompt.lower().startswith("запомни"):
        fact = prompt[7:].strip()
        if fact:
            _profile_add(message.from_user.id, fact)
            await message.answer(f"🧠 Запомнил: <b>{fact[:200]}</b>\n<i>буду учитывать всегда (/memory — что помню)</i>")
            await _follow_up(message)
            return

    label = {
        "text": "⏳ Думаю",
        "code": "⏳ Пишу код",
        "image": "🎨 Рисую",
        "agent": "🤖 Агент работает",
    }.get(mode, "⏳ Думаю")
    status: Message = await message.answer(f"{label}… ~{eta_seconds(mode, tier)} с")

    try:
        if mode in ("text", "code"):
            # запрос явно про интернет -> мостик к агенту (у Текста сети нет)
            if mode == "text" and _SEARCH_INTENT_RE.search(prompt):
                db_helpers.set_user_setting(message.from_user.id, "pending_agent_prompt", prompt[:4000])
                await status.edit_text(
                    "🔍 Это запрос в интернет.\n"
                    "У обычного Текста доступа к сети нет — честно признаю, вместо выдумок.\n"
                    "Интернет умеет 🤖 Агент: поищет, откроет источники, даст ссылки.",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                        [InlineKeyboardButton(text="🤖 Передать агенту", callback_data="runagent")],
                        [InlineKeyboardButton(text="✏️ Ответить без интернета", callback_data="noauth")],
                        [InlineKeyboardButton(text="↩️ В меню", callback_data="menu")],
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
                await _run_text_task(message, status, prompt, "text", row["memory"], tier, "⏳ Думаю")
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
            asyncio.create_task(_autoname_chat(message.from_user.id, f"Картинка: {prompt}"))
            img_bytes, model = await run_with_eta(
                status,
                create_image(full_prompt, ref_image=ref),
                total=eta_seconds("image", tier),
                label=label,
            )
            _gpid = photos.save_photo(message.from_user.id, img_bytes)
            db.add_history(message.from_user.id, "assistant", f"[картинка:{_gpid}] {prompt}")
            await _send_picture(message, status, img_bytes, model, prompt)
            await _follow_up(message)
            return

    except ProviderNotConfigured:
        await status.edit_text("⚙️ Нейросеть ещё не подключена: админ не добавил API-ключ.")
    except ProviderError as e:
        logging.warning("Пул исчерпан: %s", e)
        await status.edit_text(
            "⏳ Все нейросети сейчас перегружены.\n"
            "Отправь запрос ещё раз через минуту — отвечу как обычно."
        )
    except Exception as e:
        logging.warning("Сбой обработки запроса: %s", e)
        await status.edit_text(
            "⏳ Секунда тишины — сервис задумался.\n"
            "Попробуй отправить сообщение ещё раз."
        )


# ------------------------------------------------- фото вне режимов = анализ

@router.message(F.photo)
async def on_photo(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    mode = data.get("mode") or db.get_mode(message.from_user.id)
    if message.media_group_id:
        await _album_add(message, bot, state)
        return
    if await _try_photo_tool(message, bot, mode):
        return
    if mode == "image":
        # слияние Фото→Арт: в режиме Картинка фото с подписью перерисовывается
        await _handle_photo_edit(message, bot, state)
        return
    await _handle_photo_analysis(message, bot)


# ---------------------------------------------------------------------- админ

def _mask(key: str) -> str:
    return f"{key[:8]}…{key[-4:]}" if len(key) > 14 else "не задан"


def _admin(m: Message) -> bool:
    return m.from_user.id in config.ADMIN_IDS


@router.message(Command("stats"))
async def adm_stats(message: Message):
    if not _admin(message):
        return
    s = db.stats()
    await message.answer(
        "📊 <b>Статистика ARMANI AI</b>\n\n"
        f"▸ Пользователей: <b>{s['users']}</b> (сегодня +{s['users_today']})\n"
        f"▸ Чатов создано: <b>{s['chats']}</b>\n"
        f"▸ Сообщений в истории: <b>{s['messages']}</b>\n"
        f"▸ Длинных ответов (мини-ап): <b>{s['long_answers']}</b>"
    )


@router.message(Command("user"))
async def adm_user(message: Message):
    if not _admin(message):
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
        await message.answer("Формат: <code>/user id_пользователя</code>")
        return
    info = db.user_info(int(parts[1]))
    if not info:
        await message.answer("Пользователь не найден.")
        return
    mem = info["memory"] or "пусто"
    await message.answer(
        f"👤 <b>Юзер {info['user_id']}</b>\n"
        f"▸ С нами с: {info['created_at']}\n"
        f"▸ Модель: <b>{info['model']}</b>\n"
        f"▸ Текущий чат: {html.escape(info['current_chat'])}\n"
        f"▸ Чатов: {info['chats']} · сообщений: {info['messages']}\n"
        f"▸ Память: <i>{html.escape(mem[:200])}</i>"
    )


@router.message(Command("broadcast"))
async def adm_broadcast(message: Message, bot: Bot):
    if not _admin(message):
        return
    text = (message.text or "").partition(" ")[2].strip()
    if not text:
        await message.answer(
            "Формат: <code>/broadcast текст рассылки</code>\n"
            "Сообщение уйдёт всем пользователям бота."
        )
        return
    ids = db.all_user_ids()
    status: Message = await message.answer(f"📣 Рассылка на {len(ids)} пользователей…")
    ok = fail = 0
    for uid in ids:
        try:
            await bot.send_message(uid, f"📣 <b>ARMANI AI</b>\n\n{text}")
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.1)  # лимит Telegram ~30 сообщ/сек
    await status.edit_text(
        f"✓ Рассылка завершена: доставлено <b>{ok}</b>, не доставлено <b>{fail}</b>."
    )


@router.message(Command("sys"))
async def adm_sys(message: Message):
    if not _admin(message):
        return
    engine = "Gemini" if config.GEMINI_READY else "Qwen (cheapdev.store)"
    key = effective_text_key()
    cf_state = "не подключён"
    if config.CF_READY:
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                r = await client.get(config.CF_WORKER_URL.replace("/ai/image", "/health"))
            cf_state = "FLUX.2 активен" if r.status_code == 200 else f"HTTP {r.status_code}"
        except Exception as e:
            cf_state = f"недоступен ({type(e).__name__})"
    webapp_state = config.PUBLIC_URL if config.WEBAPP_READY else "выключен"
    tiers = " · ".join(
        f"{t['label']} {t['emoji']}→{t['qwen'].replace('qwen', 'q')}"
        for t in config.TIERS.values()
    )
    await message.answer(
        "🛠 <b>Состояние систем</b>\n\n"
        f"▸ Движок текста: <b>{engine}</b>\n"
        f"▸ Ключ текста: <code>{_mask(key)}</code>\n"
        f"▸ Картинка (осн. канал): {cf_state}\n"
        f"▸ Мини-ап: {webapp_state}\n"
        f"▸ База: <code>{config.DB_PATH}</code>\n"
        f"▸ Уровни: {tiers}\n"
        f"▸ Админы: {', '.join(str(i) for i in config.ADMIN_IDS)}"
    )


@router.message(Command("tokens"))
async def adm_tokens(message: Message):
    if not _admin(message):
        return
    left = db.tokens_remaining()
    used = db.tokens_used_total()
    pct = round(used / db.TOKEN_PACK * 100, 1) if db.TOKEN_PACK else 0
    await message.answer(
        "🎟 <b>Токены нейросети</b>\n\n"
        f"▸ Остаток (оценка): <b>~{left:,}</b> из {db.TOKEN_PACK:,}\n".replace(",", " ")
        + f"▸ Потрачено ботом: ~{used:,} ({pct}%)\n".replace(",", " ")
        + "▸ Счётчик считает usage из ответов API (с 18.12).\n"
        "▸ Точный остаток: слово «остаток» в чате заказа 66431490177 на Маркете.\n"
        "Сверил? Внеси: <code>/settokens точное_число</code>"
    )


@router.message(Command("settokens"))
async def adm_settokens(message: Message):
    if not _admin(message):
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer(
            "Формат: <code>/settokens 4200000</code> — вносит точный остаток "
            "(узнай словом «остаток» в чате заказа на Маркете)."
        )
        return
    db.set_tokens_remaining(int(parts[1]))
    await message.answer(
        f"✓ Остаток зафиксирован: <b>{int(parts[1]):,}</b> токенов.".replace(",", " ")
    )


@router.message(Command("tiers"))
async def adm_tiers(message: Message):
    """Команда 1: сколько осталось на Flash/Neon/Carbon (кто отвечает и его лимит)."""
    if not _admin(message):
        return
    from providers.qwen import tiers_quota_text
    await message.answer(tiers_quota_text())


@router.message(Command("keys"))
async def adm_keys(message: Message):
    """Команда 2: остаток лимита отдельно по каждому ключу."""
    if not _admin(message):
        return
    from providers.qwen import keys_quota_text
    await message.answer(keys_quota_text())


@router.message(Command("apis"))
async def adm_apis(message: Message):
    if not _admin(message):
        return
    from providers.qwen import pool_status
    await message.answer(pool_status())


@router.message(Command("addapi"))
async def adm_addapi(message: Message):
    """Добавить провайдера в пул: /addapi <base> <ключ> <модель> [имя].
    Модель ставится на все уровни; уточнить: /setmodel имя tier модель."""
    if not _admin(message):
        return
    import json as _json
    import httpx as _httpx
    from urllib.parse import urlparse as _urlparse
    from providers.qwen import _db_extra_providers, _save_extra_providers, healthy_chain

    parts = (message.text or "").split()
    if len(parts) not in (4, 5):
        await message.answer(
            "Формат: <code>/addapi base ключ модель [имя]</code>\n\n"
            "Примеры:\n"
            "<code>/addapi https://generativelanguage.googleapis.com/v1beta/openai AIza… gemini-3.8-flash</code>\n"
            "<code>/addapi https://api.x.ai/v1 xai-… grok-4-fast grok</code>\n\n"
            "▸ Провайдер встаёт ПЕРВЫМ в пул на всех уровнях (Flash/Neon/Carbon)\n"
            "▸ Модель на конкретный уровень: <code>/setmodel имя tier модель</code>\n"
            "▸ Список пула: /apis · удалить: <code>/delapi имя</code>"
        )
        return
    base, key, model = parts[1].rstrip("/"), parts[2], parts[3]
    label = parts[4] if len(parts) == 5 else _urlparse(base).netloc.split(".")[0]
    if not base.startswith("http"):
        await message.answer("✕ base должен начинаться с http(s)://")
        return
    status: Message = await message.answer("⏳ Проверяю провайдера тестовым запросом…")
    try:
        async with _httpx.AsyncClient(timeout=30) as c:
            r = await c.post(
                f"{base}/chat/completions",
                json={"model": model, "messages": [{"role": "user", "content": "пинг"}], "max_tokens": 16},
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:120]}")
        answer = (r.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
    except Exception as e:
        await status.edit_text(f"✕ Провайдер не отвечает: {html.escape(str(e)[:180])}")
        return
    extras = [p_ for p_ in _db_extra_providers() if p_["label"] != label]
    extras.insert(0, {"label": label, "base": base, "key": key,
                      "models": {"flash": model, "neon": model, "carbon": model}})
    _save_extra_providers(extras)
    tiers_now = {t: healthy_chain(t)[0][3] for t in ("flash", "neon", "carbon")}
    await status.edit_text(
        f"✓ Провайдер <b>{html.escape(label)}</b> добавлен и отвечает «{html.escape(str(answer)[:40])}»\n"
        f"▸ Модель <code>{html.escape(model)}</code> на всех уровнях (уточнить: /setmodel)\n"
        f"▸ Сейчас первый в цепочке: {', '.join(f'{t}→{l}' for t, l in tiers_now.items())}"
    )


@router.message(Command("setmodel"))
async def adm_setmodel(message: Message):
    """Уточнить модель провайдера на уровне: /setmodel <имя> <flash|neon|carbon> <модель>."""
    if not _admin(message):
        return
    from providers.qwen import _db_extra_providers, _save_extra_providers

    parts = (message.text or "").split()
    if len(parts) != 4:
        await message.answer("Формат: <code>/setmodel имя tier модель</code> (tier: flash/neon/carbon)")
        return
    label, tier, model = parts[1], parts[2], parts[3]
    if tier not in ("flash", "neon", "carbon"):
        await message.answer("✕ tier должен быть flash, neon или carbon")
        return
    extras = _db_extra_providers()
    for p_ in extras:
        if p_["label"] == label:
            p_.setdefault("models", {})[tier] = model
            _save_extra_providers(extras)
            await message.answer(
                f"✓ {html.escape(label)} · {tier} → <code>{html.escape(model)}</code>\n"
                f"Модели уровня: {html.escape(str(p_['models']))}"
            )
            return
    await message.answer(f"✕ Провайдер «{html.escape(label)}» не найден. Список: /apis")


@router.message(Command("delapi"))
async def adm_delapi(message: Message):
    if not _admin(message):
        return
    from providers.qwen import _db_extra_providers, _save_extra_providers

    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer("Формат: <code>/delapi имя</code> (список имён: /apis)")
        return
    extras = _db_extra_providers()
    left = [p_ for p_ in extras if p_["label"] != parts[1]]
    if len(left) == len(extras):
        await message.answer(f"✕ «{html.escape(parts[1])}» не найден. Список: /apis")
        return
    _save_extra_providers(left)
    await message.answer(f"✓ Провайдер «{html.escape(parts[1])}» удалён из пула")


@router.message(Command("invite"))
async def adm_invite(message: Message):
    """Одноразовая ссылка: при новом /invite прежняя (неиспользованная) гаснет."""
    if not _admin(message):
        return
    import secrets

    code = secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:10].upper()
    db.create_invite(code)
    await message.answer(
        "🎟 <b>Одноразовая ссылка-приглашение</b>\n\n"
        f"<code>https://t.me/ai_gemi_superbot?start={code}</code>\n\n"
        "▸ Сработает для первого, кто её откроет\n"
        "▸ Сгенерируешь новую — эта погаснет (если не использована)\n"
        f"▸ Вечный код (для себя): <code>/start {config.INVITE_CODE}</code>"
    )


# ------------------------------------------------------- привязка сервисов

SERVICE_INFO = {
    "github": {
        "title": "🐙 GitHub",
        "key": "github_pat",
        "keys": ("github_pat",),
        "desc": (
            "<b>Как получить токен (2 минуты):</b>\n"
            "1. Открой ссылку — страница «Generate new token» откроется уже с нужным "
            "доступом (repo) и названием:\n"
            "https://github.com/settings/tokens/new?scopes=repo&amp;description=ARMANI%20AI\n"
            "2. Прокрути вниз → зелёная кнопка <b>Generate token</b>\n"
            "3. Скопируй токен (вида <code>ghp_...</code>) и пришли его следующим сообщением.\n\n"
            "/cancel — отмена"
        ),
    },
    "gmail": {
        "title": "📧 Gmail",
        "key": "gmail_app_password",
        "keys": ("gmail_app_password", "gmail_email"),
        "desc": (
            "<b>Как привязать Gmail (3 шага):</b>\n\n"
            "1️⃣ Включи двухэтапную аутентификацию, если ещё выключена:\n"
            "https://myaccount.google.com/security\n\n"
            "2️⃣ Открой страницу «Пароли приложений» (без 2FA она не откроется):\n"
            "https://myaccount.google.com/apppasswords\n"
            "Введи название (например ARMANI) → <b>Создать</b>. Google покажет пароль: "
            "16 символов четырьмя группами вида <code>abcd efgh ijkl mnop</code>. "
            "Страницу не закрывай — пароль понадобится на следующем шаге.\n\n"
            "3️⃣ Пришли сюда свой Gmail-адрес (например <code>ivan@gmail.com</code>) — "
            "после этого спрошу сам пароль и проверю вход.\n\n"
            "/cancel — отмена"
        ),
    },
    "gdrive": {
        "title": "📁 Google Drive",
        "key": "gdrive_sa_json",
        "keys": ("gdrive_sa_json", "gdrive_folder"),
        "desc": (
            "<b>Как привязать Google Drive (~5 минут, один раз):</b>\n\n"
            "1️⃣ Создай проект в Google Cloud (бесплатно):\n"
            "https://console.cloud.google.com/projectcreate\n"
            "Назови как угодно, например <code>armani-bot</code>.\n\n"
            "2️⃣ Включи Drive API (кнопка «Включить»):\n"
            "https://console.cloud.google.com/apis/library/drive.googleapis.com\n\n"
            "3️⃣ Создай сервисный аккаунт и ключ:\n"
            "https://console.cloud.google.com/iam-admin/serviceaccounts\n"
            "→ <b>+ Создать сервисный аккаунт</b> → имя <code>armani</code> → Готово\n"
            "→ открой его → вкладка <b>Ключи</b> → <b>Добавить ключ</b> → <b>JSON</b> → "
            "скачается файл <code>.json</code>\n\n"
            "📎 <b>Пришли мне этот JSON-файл документом</b> (скрепка → Файл) — дальше я всё скажу сам."
        ),
    },
}


def _services_kb(user_id: int) -> InlineKeyboardMarkup:
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    s = db_helpers.list_user_settings(user_id)
    rows = []
    for svc, info in SERVICE_INFO.items():
        linked = bool(s.get("gdrive_oauth_refresh")) if svc == "gdrive" else all(
            s.get(k) for k in info.get("keys", (info["key"],) if info["key"] else ())
        )
        mark = "✓ " if linked else ""
        rows.append([InlineKeyboardButton(
            text=f"{mark}{info['title']} — {'привязан' if linked else 'привязать'}",
            callback_data=f"svc:{svc}",
        )])
    rows.append([InlineKeyboardButton(text="↩️ В меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("services"))
async def cmd_services(message: Message, state: FSMContext):
    await state.clear()
    s = db_helpers.list_user_settings(message.from_user.id)
    linked = [
        svc for svc, i in SERVICE_INFO.items()
        if bool(s.get("gdrive_oauth_refresh")) and svc == "gdrive"
        or svc != "gdrive" and all(s.get(k) for k in i.get("keys", ()))
    ]
    await message.answer(
        "🔗 <b>Привязанные сервисы</b>\n\n"
        "Аккаунты агент использует сам при задачах.\n"
        f"Сейчас привязано: <b>{len(linked)}</b>\n\n"
        "› 🐙 GitHub — репозитории, файлы, коммиты\n"
        "› 📧 Gmail — чтение, поиск, отправка писем\n"
        "› 📁 Google Drive — файлы в твою папку\n\n"
        "<i>Выбери сервис:</i>",
        reply_markup=_services_kb(message.from_user.id),
    )


@router.callback_query(F.data == "meminfo")
async def cb_meminfo(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    mem = db.get_memory(cb.from_user.id)
    body = (
        "🧠 <b>Долгосрочная память</b>\n\n"
        + (mem if mem else "Пока пусто — бот запоминает важное сам по ходу общения.")
        + "\n\n› «запомни я живу в Казани» — добавить факт\n"
        + "› /memory — что помню\n› /forget — забыть всё"
    )
    await cb.answer()
    try:
        await cb.message.edit_text(body, reply_markup=return_kb())
    except TelegramBadRequest:
        await cb.message.answer(body, reply_markup=return_kb())


@router.callback_query(F.data == "filesui")
async def cb_filesui(cb: CallbackQuery):
    await cb.answer()
    await cmd_files(cb.message)


@router.callback_query(F.data == "svcopen")
async def cb_svcopen(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.answer()
    try:
        await cb.message.edit_text(
            "🔗 <b>Привязанные сервисы</b>\n\n"
            "Аккаунты агент использует сам при задачах.\n\n"
            "› 🐙 GitHub — репозитории, файлы, коммиты\n"
            "› 📧 Gmail — чтение, поиск, отправка писем\n"
            "› 📁 Google Drive — файлы в твою папку",
            reply_markup=_services_kb(cb.from_user.id),
        )
    except TelegramBadRequest:
        await cb.message.answer(
            "🔗 <b>Привязанные сервисы</b>",
            reply_markup=_services_kb(cb.from_user.id),
        )


@router.callback_query(F.data == "svc:noop")
async def cb_svc_noop(cb: CallbackQuery):
    await cb.answer("Скоро — следи за обновлениями")
    return


@router.callback_query(F.data.startswith("svc:"))
async def cb_svc(cb: CallbackQuery, state: FSMContext):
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
                    text="🔗 Войти через Google",
                    url=f"{config.PUBLIC_URL}/oauth/google/start?uid={cb.from_user.id}",
                )],
                [InlineKeyboardButton(text="🛠 Другой способ (сервисный аккаунт)", callback_data="svc:gdrive_sa")],
                [InlineKeyboardButton(text="↩️ В меню", callback_data="menu")],
            ])
            await cb.message.answer(
                "📁 <b>Google Drive — привязка в один клик:</b>\n"
                "Жми «Войти через Google» → выбери аккаунт → «Разрешить». Всё.\n\n"
                "⚠️ Если Google покажет «Приложение не проверено»: жми\n"
                "«Дополнительные настройки» → «Перейти на страницу приложения (небезопасно)».\n"
                "Это твоё же приложение — экран появляется, пока Google не проверил его (до 1 мин в консоли).\n\n"
                "На Диске появится папка <b>ARMANI</b> — туда агент будет класть файлы.",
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
        f"{info['title']} — привязка:\n\n{info['desc']}\n\n"
        "(просто пришли значение следующим сообщением, /cancel — отмена)"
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
            return "Gmail отклонил вход: двухэтапная аутентификация не включена или это не App Password."
        if "invalid credentials" in low or "authenticationfailed" in low:
            return "Gmail отклонил вход: адрес или пароль неверны."
        return f"Gmail отклонил вход ({msg[:90]})."
    except Exception as e:
        return f"Не удалось связаться с Gmail ({type(e).__name__}). Попробуй ещё раз."


def _gdrive_verify(sa_json: str, folder_id: str) -> str | None:
    """Проверка ключа + доступа к папке. None — успех, иначе текст ошибки."""
    import json as _json
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request

    try:
        info = _json.loads(sa_json)
    except Exception:
        return "Это не JSON-ключ Google. Скачай файл с вкладки «Ключи» сервисного аккаунта."
    if "client_email" not in info or "private_key" not in info:
        return "В файле нет client_email/private_key — это не ключ сервисного аккаунта. Скачай JSON с вкладки «Ключи»."
    try:
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive"]
        )
        creds.refresh(Request())
    except Exception as e:
        return f"Ключ не активировался ({type(e).__name__}). Проверь, что Drive API включён."
    r = httpx.get(
        f"https://www.googleapis.com/drive/v3/files/{folder_id}",
        params={"fields": "id,name", "supportsAllDrives": "true"},
        headers={"Authorization": f"Bearer {creds.token}"},
        timeout=30,
    )
    if r.status_code != 200:
        return ("Не вижу папку: поделись ею с сервисным аккаунтом (Редактор) и пришли ссылку ещё раз. "
                f"Проверь адрес: {info['client_email']}")
    return None


def _extract_folder_id(text: str) -> str:
    import re as _re

    m = _re.search(r"/folders/([\w-]{20,})", text)
    return m.group(1) if m else text.strip()


@router.message(ServiceFolder.input)
async def on_service_folder(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    fid = _extract_folder_id(raw)
    data = await state.get_data()
    sa_json = data.get("gdrive_sa", "")
    sa_email = data.get("gdrive_sa_email", "")
    if not sa_json:
        await state.clear()
        await message.answer("Контекст потерялся — начни заново: /services → Google Drive.")
        return
    thinking = await message.answer("⏳ Проверяю доступ к папке…")
    err = await asyncio.to_thread(_gdrive_verify, sa_json, fid)
    try:
        await thinking.edit_text(f"{'✓ Папка найдена.' if not err else '✕ ' + err}")
    except TelegramBadRequest:
        pass
    if err:
        return
    db_helpers.set_user_setting(message.from_user.id, "gdrive_sa_json", sa_json)
    db_helpers.set_user_setting(message.from_user.id, "gdrive_folder", fid)
    await state.clear()
    await message.answer(
        f"✓ 📁 Google Drive привязан (папка <b>{fid[:20]}…</b>).\n"
        "Агент теперь умеет: класть файлы в папку (со ссылками), показывать содержимое, читать файлы.",
        reply_markup=main_menu(),
    )


@router.message(ServiceFile.input)
async def on_service_file(message: Message, state: FSMContext, bot: Bot):
    import io as _io
    import json as _json

    payload = None
    if message.document:
        if (message.document.file_size or 0) > 131072:
            await message.answer("Файл слишком большой — нужен именно ключ JSON (пару КБ).")
            return
        f = await bot.get_file(message.document.file_id)
        buf = _io.BytesIO()
        await bot.download_file(f.file_path, buf)
        payload = buf.getvalue().decode("utf-8", errors="replace")
    elif message.text and message.text.strip().startswith("{"):
        payload = message.text.strip()
    else:
        await message.answer("Пришли JSON-ключ документом (скрепка → Файл) или вставь его текст. /cancel — отмена.")
        return
    try:
        info = _json.loads(payload)
    except Exception:
        await message.answer("Это не JSON-ключ. Скачай файл с вкладки «Ключи → Добавить ключ → JSON» и пришли документом.")
        return
    if "client_email" not in info or "private_key" not in info:
        await message.answer("В файле нет client_email/private_key — это не ключ сервисного аккаунта.")
        return
    await state.update_data(gdrive_sa=payload, gdrive_sa_email=info["client_email"], service="gdrive")
    await state.set_state(ServiceFolder.input)
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await message.answer(
        f"✓ Ключ принят, аккаунт: <code>{info['client_email']}</code>\n\n"
        "<b>Последний шаг — папка:</b>\n"
        "1. Открой Google Drive → создай папку (например <code>ARMANI</code>)\n"
        "2. Правой кнопкой по папке → <b>Настроить доступ</b>\n"
        f"3. Добавь <code>{info['client_email']}</code> как <b>Редактор</b>\n"
        "4. Пришли мне ссылку на папку (или просто скопируй её ID из адресной строки)"
    )


@router.message(ServiceEmail.input)
async def on_service_email(message: Message, state: FSMContext):
    email = (message.text or "").strip().lower()
    if "@" not in email or "." not in email.rsplit("@", 1)[-1]:
        await message.answer(
            "Это не похоже на email. Пришли адрес вида <code>ivan@gmail.com</code>, или /cancel."
        )
        return
    await state.update_data(gmail_email=email, service="gmail")
    await state.set_state(ServiceToken.input)
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await message.answer(
        f"Адрес записал: <b>{email}</b>\n\n"
        "Теперь пришли <b>App Password</b> — те самые 16 символов со страницы Google.\n"
        "• Можно с пробелами — сам их уберу\n"
        "• Если вставилось 32 символа — похоже, вставилось дважды: проверю обе половины входом\n\n"
        "/cancel — отмена"
    )


@router.message(ServiceToken.input)
async def on_service_token(message: Message, state: FSMContext):
    data = await state.get_data()
    svc = data.get("service")
    info = SERVICE_INFO.get(svc)
    token = (message.text or "").strip()
    if not info or not token:
        await message.answer("Пришли значение текстом или /cancel")
        return

    if svc == "github":
        try:
            r = httpx.get(
                "https://api.github.com/user",
                headers={"Authorization": f"token {token}", "User-Agent": "ARMANI"},
                timeout=20,
            )
        except Exception as e:
            await message.answer(f"GitHub не ответил ({type(e).__name__}). Попробуй ещё раз или /cancel.")
            return
        if r.status_code != 200:
            await message.answer(
                f"✕ Токен не работает (HTTP {r.status_code}). Открой ссылку из инструкции заново, "
                "создай новый токен и пришли его. Или /cancel."
            )
            return
        who = r.json().get("login", "?")
        db_helpers.set_user_setting(message.from_user.id, info["key"], token)
        await state.clear()
        try:
            await message.delete()
        except TelegramBadRequest:
            pass
        await message.answer(
            f"✓ 🐙 GitHub привязан (аккаунт <b>{who}</b>).\n"
            "Агент теперь умеет: читать/создавать репо, класть файлы, коммитить.",
            reply_markup=main_menu(),
        )
        return

    # ---- gmail: пароль + реальная проверка входом ----
    email = data.get("gmail_email", "")
    if not email:
        await state.set_state(ServiceEmail.input)
        await message.answer("Сначала пришли Gmail-адрес (например <code>ivan@gmail.com</code>).")
        return
    clean = "".join(c for c in token if c.isalnum())
    if len(clean) == 32:
        candidates = [clean[:16], clean[16:]]
    elif len(clean) == 16:
        candidates = [clean]
    else:
        await message.answer(
            "✕ Не похоже на App Password. Google показывает ровно <b>16 символов</b> "
            "четырьмя группами (например <code>abcd efgh ijkl mnop</code>).\n"
            "Открой страницу Паролей приложений заново и скопируй пароль целиком. Или /cancel."
        )
        return
    err = None
    accepted = None
    for cand in candidates:
        err = _imap_check(email, cand)
        if err is None:
            accepted = cand
            break
    if accepted is None:
        await message.answer(
            f"✕ {err}\n\nПроверь: 2FA включена? Пароль скопирован целиком (16 символов)? "
            "Попробуй ещё раз или /cancel."
        )
        return
    db_helpers.set_user_setting(message.from_user.id, "gmail_app_password", accepted)
    db_helpers.set_user_setting(message.from_user.id, "gmail_email", email)
    await state.clear()
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    note = "\n(в твоём сообщении было 32 символа — взял рабочую половину, вход проверен)" if len(candidates) > 1 else ""
    await message.answer(
        f"✓ 📧 Gmail привязан: <b>{email}</b>{note}\n"
        "Агент теперь умеет: читать последние письма, искать по ящику, отправлять письма.",
        reply_markup=main_menu(),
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


@router.message(F.document)
async def on_document(message: Message, bot: Bot, state: FSMContext):
    import tempfile

    doc = message.document
    name = doc.file_name or "документ"
    if doc.file_size and doc.file_size > 10_000_000:
        await message.answer("Файл больше 10 МБ — не потяну. Пришли поменьше.")
        return
    thinking: Message = await message.answer("📄 Читаю документ…")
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
            await thinking.edit_text(
                f"✕ Формат «{name.rsplit('.', 1)[-1]}» пока не умею. Поддерживаю: PDF, DOCX, TXT, CSV, MD, код и конфиги."
            )
        except TelegramBadRequest:
            pass
        return
    text = text[:40000]
    doc_id = db.save_doc(message.from_user.id, name, text)
    question = (message.caption or "").strip()
    if not question:
        question = "Кратко: что это за документ, структура и главные пункты. По-русски."
    try:
        await thinking.edit_text(f"📄 <b>{html.escape(name)}</b> прочитан ({len(text) // 1024} КБ текста)\n⏳ Анализирую…")
    except TelegramBadRequest:
        pass
    uid = message.from_user.id
    row = db.ensure_user(uid)
    tier = norm_tier(row["model"])
    result = await chat(
        f"Документ «{name}»:\n\n{text[:15000]}\n\nВопрос пользователя: {question}",
        mode="text",
        memory=db.get_memory(uid),
        history=db.get_history(uid),
        tier=tier,
    )
    db.add_history(uid, "user", f"[документ: {name}] {question}")
    db.add_history(uid, "assistant", result)
    await _deliver_llm(message, thinking, f"📄 {name}: {question}", result, uid)
    await message.answer(
        f"✓ Документ сохранён (id {doc_id}) — агент может читать его по запросу. "
        "Задай вопрос по нему следующим сообщением или напиши агенту.",
        reply_markup=main_menu(),
    )
    await _follow_up(message)


@router.message(Command("allow"))
async def adm_allow(message: Message):
    if not _admin(message):
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
        await message.answer(
            "Формат: <code>/allow id_пользователя</code> — открывает доступ."
        )
        return
    db.approve_user(int(parts[1]))
    await message.answer(f"✓ Доступ открыт: <b>{parts[1]}</b>")


@router.message(Command("deny"))
async def adm_deny(message: Message):
    if not _admin(message):
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
        await message.answer(
            "Формат: <code>/deny id_пользователя</code> — закрывает доступ "
            "(история сохраняется)."
        )
        return
    db.revoke_user(int(parts[1]))
    await message.answer(f"✓ Доступ закрыт: <b>{parts[1]}</b>")


@router.message(Command("who"))
async def adm_who(message: Message):
    if not _admin(message):
        return
    with db._lock:
        rows = db._get().execute(
            "SELECT user_id, created_at FROM users WHERE approved = 1 "
            "ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
    if not rows:
        await message.answer("Список пуст.")
        return
    lines = "\n".join(f"▸ <code>{r['user_id']}</code> · {r['created_at']}" for r in rows)
    await message.answer(
        f"👥 <b>Доступ открыт ({len(rows)}):</b>\n{lines}\n\n"
        "Новая одноразовая ссылка: /invite\n"
        "Закрыть доступ: /deny id"
    )


@router.message(Command("addkey"))
async def adm_addkey(message: Message):
    if not _admin(message):
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].startswith(("tpk_", "sk-", "AI")):
        await message.answer(
            "Формат: <code>/addkey новый_ключ</code>\n"
            "Заменяет ключ текстовой нейросети (cheapdev/Gemini) на лету, без передеплоя. "
            "Ключ проверяется тестовым запросом."
        )
        return
    new_key = parts[1]
    status: Message = await message.answer("⏳ Проверяю ключ тестовым запросом…")
    old = effective_text_key()
    try:
        import db as _db

        _db.admin_set_setting("text_api_key", new_key)
        result = await chat(
            "Ответь одним словом: работает?",
            mode="text", memory="", history=None, tier="flash",
        )
        await status.edit_text(
            f"✓ Ключ заменён и работает. Ответ модели: «{html.escape(result[:50])}»"
        )
    except Exception as e:
        # откат на старый ключ
        try:
            import db as _db

            _db.admin_set_setting("text_api_key", old)
        except Exception:
            pass
        await status.edit_text(
            f"✕ Новый ключ не работает ({html.escape(str(e)[:120])}). Старый возвращён."
        )


@router.message()
async def fallback(message: Message, state: FSMContext):
    """Сюда попадают только когда бот вне ожидания промпта.
    Текстовое сообщение от юзера — отвечаем в режиме текста (не теряем диалог)."""
    if message.photo:
        await _handle_photo_analysis(message)
        return
    if message.text and not message.text.startswith("/"):
        # держим диалог без явного выбора режима
        await state.set_state(Wait.prompt)
        await state.update_data(mode="text")
        db.set_mode(message.from_user.id, "text")
        await on_prompt(message, state, None)
        return
    await state.clear()
    await message.answer(
        "Не понял. Выбери действие в меню — или пришли фото, опишу его:",
        reply_markup=main_menu(),
    )
