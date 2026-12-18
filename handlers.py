"""Все хэндлеры бота: меню, режимы, оплата видео, админ-команды."""

import html
import re

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    URLInputFile,
)

import config
import db
from providers import (
    ProviderError,
    ProviderNotConfigured,
    generate_code,
    generate_image,
    generate_text,
    generate_video,
)

router = Router()


class Wait(StatesGroup):
    prompt = State()


# ------------------------------------------------------------------ клавиатуры

def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📝 Текст", callback_data="mode:text"),
                InlineKeyboardButton(text="💻 Код", callback_data="mode:code"),
            ],
            [
                InlineKeyboardButton(text="🖼 Картинка", callback_data="mode:image"),
                InlineKeyboardButton(
                    text=f"🎬 Видео · {config.VIDEO_PRICE_RUB} ₽",
                    callback_data="mode:video",
                ),
            ],
            [InlineKeyboardButton(text="💰 Баланс", callback_data="balance")],
        ]
    )


def buy_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"⭐ Купить 1 генерацию — {config.STARS_PRICE} звёзд",
                    callback_data="buy_video",
                )
            ],
            [InlineKeyboardButton(text="↩️ В меню", callback_data="menu")],
        ]
    )


MODE_INFO = {
    "text": "📝 <b>Текст</b>\n\nПришли промпт — я напишу текст, пост, ответ на вопрос или переведу.",
    "code": "💻 <b>Код</b>\n\nОпиши задачу — напишу код с пояснениями на любом языке.",
    "image": "🖼 <b>Картинка</b>\n\nОпиши, что нарисовать — пришлю изображение 1024×1024.",
    "video": f"🎬 <b>Видео</b>\n\nОпиши сцену — сделаю ролик 5 секунд, 480p.\nЦена: <b>{config.VIDEO_PRICE_RUB} ₽</b> за генерацию.",
}

CODE_BLOCK_RE = re.compile(r"```(\w+)?\n(.*?)```", re.DOTALL)


def format_llm(text: str) -> str:
    """Готовит ответ модели к отправке в HTML-режиме Telegram.

    ```-блоки превращаем в <pre>, остальное экранируем, чтобы
    угловые скобки из ответа модели не ломали разметку.
    """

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


# ---------------------------------------------------------------------- старт

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    db.ensure_user(message.from_user.id)
    await message.answer(
        f"👋 Привет, <b>{html.escape(message.from_user.first_name or '')}</b>!\n\n"
        "Я — нейро-бот 🤖 Выбери, что создать:",
        reply_markup=main_menu(),
    )


@router.message(Command("balance"))
async def cmd_balance(message: Message):
    row = db.ensure_user(message.from_user.id)
    await message.answer(
        f"💰 Твой баланс: <b>{row['videos']}</b> видеогенераций.\n\n"
        "Текст, код и картинки — без доплаты, ты оплачиваешь только API-баланс.\n"
        f"Видео — <b>{config.VIDEO_PRICE_RUB} ₽</b> за генерацию.",
        reply_markup=main_menu(),
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Ок, отменено.", reply_markup=main_menu())


# ---------------------------------------------------------------------- меню

@router.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await cb.message.edit_reply_markup(reply_markup=main_menu())
    except TelegramBadRequest:
        await cb.message.answer("Главное меню:", reply_markup=main_menu())
    await cb.answer()


@router.callback_query(F.data == "balance")
async def cb_balance(cb: CallbackQuery):
    row = db.ensure_user(cb.from_user.id)
    await cb.message.answer(
        f"💰 Твой баланс: <b>{row['videos']}</b> видеогенераций.",
        reply_markup=main_menu(),
    )
    await cb.answer()


# ------------------------------------------------------------- выбор режима

@router.callback_query(F.data.startswith("mode:"))
async def cb_mode(cb: CallbackQuery, state: FSMContext):
    mode = cb.data.split(":", 1)[1]
    if mode not in MODE_INFO:
        await cb.answer("Неизвестный режим", show_alert=True)
        return

    if mode == "video":
        row = db.ensure_user(cb.from_user.id)
        if row["videos"] <= 0:
            await cb.message.answer(
                MODE_INFO[mode]
                + f"\n\n⚠️ У тебя <b>0</b> генераций. Купи кредит — {config.VIDEO_PRICE_RUB} ₽:",
                reply_markup=buy_keyboard(),
            )
            await cb.answer()
            return
        await cb.message.answer(MODE_INFO[mode] + "\n\n✅ Кредит уже оплачен. Пришли промпт:")
    else:
        await cb.message.answer(MODE_INFO[mode] + "\n\nПришли промпт:")

    await state.set_state(Wait.prompt)
    await state.update_data(mode=mode)
    await cb.answer()


# --------------------------------------------------------------- покупка видео

@router.callback_query(F.data == "buy_video")
async def cb_buy(cb: CallbackQuery):
    await cb.message.answer_invoice(
        title="🎬 Видеогенерация",
        description=f"1 генерация видео ({config.VIDEO_PRICE_RUB} ₽) — 5 сек, 480p",
        payload="video_credit_1",
        currency="XTR",  # Telegram Stars
        prices=[LabeledPrice(label="1 видеогенерация", amount=config.STARS_PRICE)],
    )
    await cb.answer()


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=True)


@router.message(F.successful_payment)
async def on_paid(message: Message):
    new_balance = db.add_videos(message.from_user.id, 1)
    await message.answer(
        f"✅ Оплата получена: <b>+1</b> видеогенерация.\n"
        f"💰 Теперь у тебя <b>{new_balance}</b> генераций.\n\n"
        "🎬 Жми «Видео» в меню и пришли промпт:",
        reply_markup=main_menu(),
    )


# ------------------------------------------------------------------ генерация

@router.message(Wait.prompt)
async def on_prompt(message: Message, state: FSMContext):
    data = await state.get_data()
    mode = data.get("mode", "text")
    prompt = (message.text or "").strip()
    status: Message = await message.answer("⏳ Генерирую, подожди…")

    video_paid = False
    try:
        if mode == "text":
            result = await generate_text(prompt)
            await status.edit_text(format_llm(result)[:4000])
            return

        if mode == "code":
            result = await generate_code(prompt)
            await status.edit_text(format_llm(result)[:4000])
            return

        if mode == "video":
            if not db.try_use_video(message.from_user.id):
                await status.edit_text(
                    f"❌ Кредитов нет. Купи генерацию — {config.VIDEO_PRICE_RUB} ₽:",
                    reply_markup=buy_keyboard(),
                )
                return
            video_paid = True

        if mode == "image":
            urls = await generate_image(prompt)
            await status.delete()
            await message.answer_photo(
                photo=URLInputFile(urls[0]), caption=html.escape(prompt[:200])
            )
            return

        if mode == "video":
            url = await generate_video(prompt)
            await status.edit_text("⬇️ Скачиваю видео…")
            tmp = f"/tmp/video_{message.from_user.id}.mp4"
            async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                with open(tmp, "wb") as f:
                    f.write(resp.content)
            await status.delete()
            await message.answer_video(
                video=FSInputFile(tmp), caption=html.escape(prompt[:200])
            )
            return

    except ProviderNotConfigured:
        if video_paid:
            db.refund_video(message.from_user.id)
        await status.edit_text(
            "⚙️ Нейросеть ещё не подключена: админ не добавил API-ключ.\n"
            "Он появится совсем скоро — попробуй позже!"
        )
    except ProviderError as e:
        if video_paid:
            db.refund_video(message.from_user.id)
        await status.edit_text(
            f"❌ Ошибка генерации:\n<code>{html.escape(str(e)[:500])}</code>"
        )
    except Exception as e:  # сеть и прочее неожиданное
        if video_paid:
            db.refund_video(message.from_user.id)
        await status.edit_text(
            f"❌ Что-то сломалось: <code>{html.escape(str(e)[:300])}</code>"
        )


@router.message(F.text.startswith("/give"))
async def cmd_give(message: Message):
    if message.from_user.id not in config.ADMIN_IDS:
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[1].lstrip("-").isdigit() or not parts[2].lstrip("-").isdigit():
        await message.answer(
            "Формат: <code>/give user_id количество</code>\n"
            "Например: <code>/give 123456789 1</code>"
        )
        return
    new_balance = db.add_videos(int(parts[1]), int(parts[2]))
    await message.answer(
        f"✅ Готово. Баланс {parts[1]}: <b>{new_balance}</b> генераций."
    )


@router.message(F.text.startswith("/stats"))
async def cmd_stats(message: Message):
    if message.from_user.id not in config.ADMIN_IDS:
        return
    s = db.stats()
    await message.answer(
        f"📊 Пользователей: <b>{s['users']}</b>\n"
        f"🎬 Генераций видео всего: <b>{s['videos']}</b>"
    )


@router.message()
async def fallback(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Не понял 🙂 Выбери действие в меню:", reply_markup=main_menu()
    )
