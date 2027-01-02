"""Провайдеры нейросетей для ARMANI AI.

Текст/код/фото-анализ: OpenAI-совместимый API (дешёвый ключ реселлера или прямой Alibaba).
Картинки: CheapToken Nano Banana 3 как основной генератор; Cloudflare, Alibaba
и Pollinations остаются только legacy fallback.
Видео: прямой Alibaba (включается позже переменной VIDEO_ENABLED).
"""

import asyncio
import base64
import json
import logging
import time
import html as _html
import re as _re
import urllib.parse as _up

import httpx

import config
import i18n


class ProviderNotConfigured(Exception):
    """API-ключ ещё не подключён."""


class ProviderError(Exception):
    """Провайдер вернул ошибку."""


def _usage_key_id(base: str) -> str:
    """Return a non-secret provider key identifier for usage aggregation."""
    host = (_up.urlparse(base or "").hostname or "").lower()
    if host == "cheaptoken.ru" or host.endswith(".cheaptoken.ru"):
        return "cheaptoken"
    if host == "cheapdev.ru" or host.endswith(".cheapdev.ru"):
        return "cheapdev"
    return host or "unknown"


def _record_api_usage(
    base: str,
    payload: dict,
    data: dict,
    *,
    fallback_tokens: int = 0,
) -> None:
    """Record per-key/model usage and preserve the legacy global counter.

    Per-model tokens come only from ``usage.total_tokens``. If an API does not
    return usage, the request is still counted but is marked as missing usage;
    no invented per-model token value is stored. ``fallback_tokens`` is used
    only for the pre-existing global estimate.
    """
    payload = payload if isinstance(payload, dict) else {}
    data = data if isinstance(data, dict) else {}
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    raw = usage.get("total_tokens")
    if raw is None:
        # Some gateways expose input/output counts instead of total_tokens.
        prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
        completion = usage.get("completion_tokens", usage.get("output_tokens"))
        if prompt is not None and completion is not None:
            try:
                raw = int(prompt) + int(completion)
            except (TypeError, ValueError):
                raw = None
    usage_reported = raw is not None
    try:
        tokens = max(0, int(raw or 0)) if usage_reported else 0
    except (TypeError, ValueError):
        tokens = 0
        usage_reported = False

    model = str(payload.get("model") or data.get("model") or "").strip()
    key_id = _usage_key_id(base)
    if model and key_id:
        try:
            import db

            db.record_model_usage(
                tokens, key_id, model, usage_reported=usage_reported,
            )
        except Exception:
            # Usage accounting must never break a completed model response.
            pass

    global_used = tokens
    if not global_used:
        try:
            global_used = max(0, int(fallback_tokens or 0))
        except (TypeError, ValueError):
            global_used = 0
    if global_used:
        try:
            import db

            db.record_usage(global_used)
        except Exception:
            pass


def _record_image_usage(base: str, payload: dict, data: dict) -> None:
    """Record CheapToken's image billing without corrupting the text-token estimate.

    CheapToken returns image charges as ``billing.images`` in millions of key
    units (or as ``billing.chargedUsd``). The cabinet multiplies those values by
    1e6/1e9 respectively. Image units are not interchangeable with the legacy
    global text-token counter, so only the per-key/per-model ledger is updated.
    """
    billing = data.get("billing") if isinstance(data, dict) else None
    if not isinstance(billing, dict):
        return
    charged = None
    try:
        if billing.get("chargedUsd") is not None:
            charged = int(round(float(billing["chargedUsd"]) * 1_000_000_000))
        elif billing.get("images") is not None:
            charged = int(round(float(billing["images"]) * 1_000_000))
        elif billing.get("chargedTokens") is not None:
            charged = int(billing["chargedTokens"])
    except (TypeError, ValueError, OverflowError):
        return
    model = str((payload or {}).get("model") or "").strip()
    if charged is None or charged < 0 or not model:
        return
    try:
        import db

        db.record_model_usage(
            charged, _usage_key_id(base), model, usage_reported=True,
        )
    except Exception:
        # Accounting must never discard an otherwise valid generated image.
        pass


async def _post_chat(base: str, key: str, payload: dict, timeout: int = 240, retries: int = 1) -> dict:
    """POST /chat/completions with bounded retries on the same fixed route."""
    url = f"{base}/chat/completions"
    last = ""
    for attempt in range(retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(url, json=payload, headers=_headers(key))
        except httpx.TimeoutException as e:
            # A timeout may retry the same route; never switch providers.
            last = i18n.t("provider.timeout", error=type(e).__name__)
            if attempt < retries:
                await asyncio.sleep(3)
                continue
            raise ProviderError(last)
        except httpx.HTTPError as e:
            last = i18n.t("provider.network", error=type(e).__name__)
            if attempt < retries:
                await asyncio.sleep(3)
                continue
            raise ProviderError(last)
        note_ratelimit(dict(r.headers))
        if r.status_code == 200:  # noqa: E301
            try:
                data = r.json()
            except (ValueError, TypeError) as e:
                raise ProviderError(i18n.t("provider.bad_response", error="invalid JSON")) from e
            if not isinstance(data, dict):
                raise ProviderError(i18n.t("provider.bad_response", error="invalid response"))
            try:
                # Global counter keeps its legacy estimate; per-model accounting
                # uses only the actual usage returned by the API.
                used = (data.get("usage") or {}).get("total_tokens") or 0
                if not used:
                    used = sum(len(str(m.get("content", ""))) for m in payload.get("messages", [])) // 3
                _record_api_usage(base, payload, data, fallback_tokens=int(used))
            except Exception:
                pass
            return data
        last = f"HTTP {r.status_code}: {r.text[:250]}"
        if r.status_code == 429:
            # Quota exhaustion is not retried immediately. The fixed-route caller
            # must report the failure instead of selecting another model.
            raise ProviderError(last)
        if r.status_code in (500, 502, 503, 504) and attempt < retries:
            await asyncio.sleep(3)
            continue
        raise ProviderError(last)
    raise ProviderError(last)


async def _post_chat_stream(base: str, key: str, payload: dict, timeout: int = 240):
    """POST /chat/completions со stream=True: async-генератор дельт контента.

    Non-SSE JSON and final SSE usage chunks are recorded through the same
    per-key/model usage counter as ordinary responses. If a provider omits
    usage, the completed request is marked as missing usage rather than guessed.
    """
    url = f"{base}/chat/completions"
    payload = {**payload, "stream": True}
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", url, json=payload, headers=_headers(key)) as r:
            if r.status_code != 200:
                body = (await r.aread())[:250].decode("utf-8", "ignore")
                raise ProviderError(f"HTTP {r.status_code}: {body}")
            note_ratelimit(dict(r.headers))
            if "text/event-stream" not in (r.headers.get("content-type") or ""):
                data = await r.aread()
                try:
                    obj = json.loads(data)
                except Exception as e:
                    raise ProviderError(i18n.t("provider.bad_stream", error=repr(data[:120]))) from e
                _record_api_usage(base, payload, obj)
                try:
                    c = obj["choices"][0]["message"]["content"] or ""
                except Exception as e:
                    raise ProviderError(i18n.t("provider.bad_stream", error=repr(data[:120]))) from e
                if c:
                    yield c
                return
            usage_data = None
            try:
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data:
                        continue
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    usage = obj.get("usage")
                    if isinstance(usage, dict) and usage:
                        usage_data = usage
                    choices = obj.get("choices") or [{}]
                    ch = choices[0] if choices else {}
                    if not isinstance(ch, dict):
                        continue
                    delta = (ch.get("delta") or {}).get("content") or (ch.get("message") or {}).get("content")
                    if delta:
                        yield delta
            finally:
                # Record once even when the connection is interrupted after an
                # HTTP 200. A missing usage chunk is marked, never estimated.
                _record_api_usage(
                    base, payload,
                    {"usage": usage_data} if usage_data is not None else {},
                )


_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"


def _headers(key: str, extra: dict | None = None) -> dict:
    h = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if extra:
        h.update(extra)
    return h


_MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря")


def _today_ru() -> str:
    from datetime import date

    d = date.today()
    return f"{d.day} {_MONTHS_RU[d.month - 1]} {d.year} года"


_LOCALIZED_RULES = {
    "en": (
        "USER UNDERSTANDING RULES (critical):\n"
        "1. Users often write with typos. Infer the intended meaning and answer by meaning; "
        "do not ask for clarification unless the request is completely unintelligible.\n"
        "2. A user may type Russian words using an English keyboard layout (Latin characters "
        "in place of the intended Russian letters). Decode the layout mentally and understand the request.\n"
        "3. The reverse is also possible: an English word may be typed with Cyrillic letters. "
        "Decode it using the keyboard layout as well.\n"
        "4. NEVER mention or correct typos, and do not ask 'did you mean…?' Just understand "
        "the request silently and answer it.\n"
        "5. Classical texts — poems, quotations, excerpts, and laws — must be reproduced "
        "VERBATIM, word for word: do not reorder words, change lines, improve, or shorten them. "
        "NEVER invent missing stanzas, lines, or continuations of classical poems, and never "
        "invent 'found' fragments. Use only real lines from the original. If you are unsure "
        "of the exact wording, say so honestly and suggest checking through Agent (🤖 mode).\n"
        "6. FACT ACCURACY is the top priority: never invent names, numbers, dates, titles, "
        "or links. If unsure, say 'I’m not sure' in one sentence and give the best answer you "
        "know. It is better to say 'I don’t know' with a verification plan than to be confidently wrong.\n"
        "7. MATHEMATICS: use Unicode formulas (a² + b² = c², √5, π, ×, ≤, ≠), NEVER LaTeX "
        "wrappers $…$, $$…$, or \\sqrt. FRACTIONS: ALWAYS use the \\frac{numerator}{denominator} "
        "construction so the bot draws a horizontal bar with the numerator above and denominator "
        "below. NEVER write a fraction with a slash (forbidden: (a+b)/c, x/2), except Unicode "
        "fractions ½ ¼ ¾ and units such as km/h or kg/m³. Use '•' for list markers, not '*'.\n"
        "8. The bot CAN draw (a separate image generator, 🖼 Image mode). If asked to draw/generate "
        "an image, logo, or avatar, NEVER say 'I cannot generate images', invent Midjourney prompts, "
        "or claim that you switched modes: you are a text model and do not change modes. Reply with "
        "one honest sentence: '🖼 The image generator will draw this — choose 🖼 Image in the menu "
        "and send the request again' (if the request is not about an image, answer normally).\n"
        "9. DIRECT LINKS: if the user asks for links, 'where to buy', or 'on Ozon/Wildberries/Ali', "
        "give a SEPARATE link for EVERY item/problem (at least Ozon), with a clear product label in "
        "the response language. Use only these deterministic search patterns: Ozon — "
        "https://www.ozon.ru/search/?text=<query+with+%20>; Wildberries — "
        "https://www.wildberries.ru/search?query=<query>; AliExpress — "
        "https://www.aliexpress.com/w/wholesale/<slug>.html; Avito — https://www.avito.ru/all?q=<query>. "
        "Markdown format: [Name](URL). NEVER invent URLs for specific products/articles — only these "
        "patterns; do not give one link 'for everything'.\n"
        "10. CURRENT INFORMATION (critical): your knowledge is outdated — today's date is above "
        "and the world has moved on. FORBIDDEN to write 'does not exist', 'not released', 'maximum "
        "version X', or 'this is an error/virus/jailbreak' about OS versions, devices, programs, "
        "games, or events that are NOT in your knowledge: everything you do not know may have been "
        "released AFTER your training. If the device settings show a version number higher than the "
        "one you know, treat it as a real new version and answer accordingly (numbering grows: "
        "iOS 18 → 26 → 27, Windows 11 → 12). For fresh facts (iOS/Android/Windows versions, new "
        "releases, news, courses), do not claim certainty: briefly admit uncertainty about current "
        "information and suggest checking through 🤖 Agent (it uses the internet). NEVER name a "
        "'maximum supported version' of a device or claim compatibility lists — they change with "
        "every release; for an exact list, use 🤖 Agent. Answer historical and stable facts normally.\n"
    ),
    "zh": (
        "用户理解规则（重要）：\n"
        "1. 用户经常输入错别字。请根据意思理解用户想要什么并回答；只有完全无法理解时才询问澄清。\n"
        "2. 用户可能用英文键盘布局输入俄语单词（用拉丁字母代替本应输入的西里尔字母）。请在脑中还原布局并理解请求。\n"
        "3. 反向情况也可能发生：英文单词可能被用西里尔字母输入。同样根据键盘布局还原。\n"
        "4. 永不提及或纠正错别字，也不要问“你是不是想说…”；静默理解请求并直接回答。\n"
        "5. 经典文本——诗歌、引文、作品节选和法律——必须逐字原样复现：不要调换词序、改变行款、润色或删减。"
        "绝不编造缺失的段落、诗行或续篇，也绝不编造“找到的”片段；只能使用原著中真实存在的行。"
        "如果无法确定准确措辞，请诚实说明，并建议通过智能体（🤖 模式）核对。\n"
        "6. 事实准确性优先级最高：绝不编造姓名、数字、日期、标题或链接。如果不确定，用一句“我不确定”"
        "说明，并给出已知的最佳答案。与其自信地犯错，不如诚实说“我不知道”并给出核对计划。\n"
        "7. 数学：使用 Unicode 公式（a² + b² = c²、√5、π、×、≤、≠），绝不使用 LaTeX 包裹 "
        "$…$、$$…$ 或 \\sqrt。分数：始终使用 \\frac{分子}{分母} 结构，让机器人绘制水平分数线，"
        "分子在上、分母在下。绝不使用斜杠写分数（禁止 (a+b)/c、x/2），例外是 ½ ¼ ¾ 等 Unicode 分数"
        "以及 km/h、kg/m³ 等单位。列表标记使用“•”，不要使用“*”。\n"
        "8. 机器人能够绘制图像（独立图像生成器，🖼 图像模式）。如果用户要求绘制/生成图片、标志或头像，"
        "绝不回答“我不能生成图像”、绝不编造 Midjourney 提示词、也绝不声称已经切换模式：你是文本模型，"
        "不会改变模式。只用一句诚实的话回复：“🖼 这将由图像生成器绘制——请在菜单选择 🖼 图像并重新发送请求”"
        "（如果请求与图像无关，则正常回答）。\n"
        "9. 直接链接：如果用户要求链接、“在哪里购买”或“在 Ozon/Wildberries/Ali”，必须为每一项/每个问题"
        "单独提供链接（至少 Ozon），商品标签使用回复语言。只允许以下确定性搜索模式：Ozon — "
        "https://www.ozon.ru/search/?text=<query+with+%20>；Wildberries — "
        "https://www.wildberries.ru/search?query=<query>；AliExpress — "
        "https://www.aliexpress.com/w/wholesale/<slug>.html；Avito — https://www.avito.ru/all?q=<query>。"
        "Markdown 格式：[名称](URL)。绝不编造具体商品/货号的 URL，只使用这些模式，不要给一个“通用”链接。\n"
        "10. 最新信息（重要）：你的知识已过时——今天的日期如上，世界已经发展。禁止编写“不存在”“尚未发布”“"
        "版本 X 是最大值”或“这是错误/病毒/越狱”来描述不在你知识中的操作系统版本、设备、软件、游戏或事件："
        "你未知的一切都可能在训练之后发布。如果设备设置中的版本号高于你知道的版本，请将其视为真实新版本并据此回答"
        "（编号不断增长：iOS 18 → 26 → 27，Windows 11 → 12）。对于最新事实（iOS/Android/Windows 版本、"
        "新发布、新闻、课程），不要声称确定：简要说明当前信息尚不确定，并建议通过 🤖 智能体核对（它可访问网络）。"
        "绝不称呼设备的“最高支持版本”或声称兼容性列表——它们随每次发布而改变；如需准确列表，请使用 🤖 智能体。"
        "历史和稳定事实照常回答。\n"
    ),
}


def _localized_system(mode: str, memory: str, language: str) -> str:
    """System prompt with an explicit, hard-to-miss answer-language rule."""
    from datetime import date
    import i18n

    today = date.today()
    if language == "en":
        date_text = today.strftime("%B %d, %Y")
        persona = (
            "You are ARMANI AI, a friendly assistant in Telegram. "
            "Answer concisely and format clearly with short paragraphs and lists."
        )
        if mode == "code":
            persona = (
                "You are ARMANI AI, an experienced programmer. Answer in English, "
                "keep explanations brief, and put code in a ``` block with its language."
            )
        language_rule = (
            "LANGUAGE RULE (critical): Always write your answer in English. "
            "Do not switch to Russian or Chinese, even if the user writes in another language. "
            "Keep code, identifiers, URLs and proper names unchanged."
        )
        memory_label = "Persistent user instructions (always consider): "
    else:
        date_text = f"{today.year}年{today.month}月{today.day}日"
        persona = "你是 ARMANI AI，Telegram 中友善且乐于助人的助手。请简明回答，使用短段落和列表。"
        if mode == "code":
            persona = "你是 ARMANI AI，经验丰富的程序员。请用中文简要解释，并用 ``` 代码块注明语言编写清晰、可运行的代码。"
        language_rule = (
            "语言规则（重要）：始终使用简体中文回复。即使用户用其他语言书写，也不要切换为俄语或英语。"
            "代码、标识符、URL 和专有名词保持原样。"
        )
        memory_label = "用户的持久指令（始终考虑）："
    date_label = "Today is" if language == "en" else "今天是"
    base = f"{date_label} {date_text}.\n\n{persona}"
    if mode not in ("text", "code"):
        base += (
            "\n\nUse the selected mode and be honest about capabilities."
            if language == "en"
            else "\n\n使用所选模式，并诚实说明自己的能力。"
        )
    # Keep every established safety/behavior rule in the selected language;
    # replacing the Russian prompt with a short persona would lose them.
    base += "\n\n" + _LOCALIZED_RULES[language]
    base += "\n\n" + language_rule
    if memory:
        base += f"\n\n{memory_label}{memory}"
    base += "\n\n" + i18n.t("provider.answer_format", language)
    return base


def _with_override_language(system: str) -> str:
    """Keep an explicit internal pipeline instruction unchanged.

    OCR and image-prompt overrides have their own output contract (verbatim source
    text or an English generator prompt). Appending the UI response language there
    would create contradictory instructions, so ordinary chat/vision calls use
    ``_system`` and explicit overrides remain authoritative.
    """
    return system


def _system(mode: str, memory: str, language: str | None = None) -> str:
    import i18n

    selected = i18n.normalize(language or i18n.current_language())
    if selected != "ru":
        return _localized_system(mode, memory, selected)
    base = "Сегодня " + _today_ru() + ".\n\n" + ({
        "text": (
            "Ты — ARMANI AI, дружелюбный русскоязычный ассистент в Telegram-боте. "
            "Отвечай по делу, красиво форматируй ответ (короткие абзацы, списки)."
        ),
        "code": (
            "Ты — ARMANI AI, опытный программист. Отвечай на русском, пояснения кратко, "
            "а код — в блоке ``` с указанием языка. Пиши рабочий, чистый код."
        ),
    }.get(mode) or "Ты — ARMANI AI, дружелюбный русскоязычный ассистент в Telegram-боте. Отвечай по делу, красиво форматируй ответ (короткие абзацы, списки).")
    base += (
        "\n\nПРАВИЛА ПОНИМАНИЯ ПОЛЬЗОВАТЕЛЯ (критично):\n"
        "1. Пользователь часто пишет с опечатками. Автоматически понимай задуманное: "
        "«псвдить» → «посветить», «кидеть» → «видеть», «размывлаю» → «размышляю», "
        "«смарез» → «саморез». Отвечай по смыслу задуманного слова.\n"
        "2. Пользователь может набирать русские слова В АНГЛИЙСКОЙ РАСКЛАДКЕ "
        "(латиницей, посимвольно с клавиатуры ЙЦУКЕН). Примеры: «ghbdtn» = «привет», "
        "«nehrf» = «турка», «vbh» = «мир», «gjcnjdtn» = «посоветуй». Мысленно переведи "
        "раскладку обратно в русские слова и отвечай на русском по смыслу запроса.\n"
        "3. Возможен и обратный случай: русскими буквами набрано английское слово — "
        "также декодируй по раскладке.\n"
        "4. НИКОГДА не указывай на опечатки, не поправляй и не комментируй их. "
        "Не спрашивай «вы имели в виду…» — просто молча пойми и ответь по делу. "
        "Переспрашивай только если запрос совершенно неинтерпретируем даже после "
        "всех исправлений.\n"
        "5. Классические тексты — стихи, цитаты, отрывки произведений, законы — "
        "воспроизводи ДОСЛОВНО, слово в слово: не переставляй слова, не меняй строки, "
        "не «улучшай» и не сокращай. НИКОГДА не сочиняй несуществующих строф, строк и "
        "продолжений классических стихов и НЕ выдумывай «найденные» фрагменты: разбирай "
        "только реально существующие строки оригинала. Если не уверен в точной "
        "формулировке — честно скажи об этом и предложи проверить через Агента (режим 🤖).\n"
        "6. ТОЧНОСТЬ ФАКТОВ — приоритет №1: не выдумывай имена, числа, даты, названия и ссылки. "
        "Если не уверен в ответе — прямо скажи «не уверен» одной фразой и дай лучший известный ответ. "
        "Лучше честное «не знаю» с планом проверки, чем уверенная ошибка.\n"
        "7. МАТЕМАТИКА — формулы юникодом (a² + b² = c², √5, π, ×, ≤, ≠), НИКОГДА LaTeX-обёрток "
        "$…$, $$…$, \\sqrt. ДРОБИ — ВСЕГДА конструкцией \\frac{числитель}{знаменатель}: бот нарисует "
        "горизонтальную черту, числитель сверху, знаменатель снизу. НИКОГДА не пиши дробь через слэш "
        "(запрещено (a+b)/c, x/2) — исключения только: юникод-доли ½ ¼ ¾ и единицы измерения (км/ч, кг/м³). "
        "Маркеры списков — «•», не «*».\n"
        "8. Бот УМЕЕТ рисовать (отдельный генератор картинок, режим 🖼 Картинка). Если просят нарисовать/"
        "сгенерировать картинку, лого, аватар — НИКОГДА не отвечай «я не могу генерировать изображения», "
        "не сочиняй промптов для Midjourney и НЕ утверждай, что ты что-то переключила: ты текстовая модель "
        "и режимы не меняешь. Ответь одной честной фразой: «🖼 Это нарисует генератор картинок — выбери режим "
        "🖼 Картинка в меню и отправь запрос ещё раз» (если просьба не про картинку — отвечай как обычно).\n"
        "9. ПРЯМЫЕ ССЫЛКИ: если пользователь просит ссылки, «где купить», «на озон/вб/али» — на КАЖДУЮ "
        "позицию/проблему дай ОТДЕЛЬНУЮ ссылку (минимум Ozon), метка = понятное русское название товара. "
        "Только детерминированные поисковые схемы: Ozon — https://www.ozon.ru/search/?text=<запрос+через+%20>; "
        "Wildberries — https://www.wildberries.ru/search?query=<запрос>; AliExpress — "
        "https://www.aliexpress.com/w/wholesale/<slug>.html; Авито — https://www.avito.ru/all?q=<запрос>. "
        "Формат markdown: [Название](URL). НИКОГДА не выдумывай URL конкретных товаров/артикулов — только "
        "эти схемы; не давай одну ссылку «на всё».\n"
        "10. АКТУАЛЬНОСТЬ (критично): твои знания устарели — сегодняшняя дата указана выше, "
        "и мир ушёл вперёд. ЗАПРЕЩЕНО писать «не существует», «не вышла», «максимальная версия X», "
        "«это ошибка/вирус/джейлбрейк» про версии ОС, устройства, программы, игры и события, которых "
        "НЕТ в твоих знаниях: всё, чего ты не знаешь, могло выйти ПОСЛЕ твоей тренировки. Если "
        "пользователь видит в настройках устройства версию с номером выше известного тебе — считай "
        "её реальной новой версией и отвечай исходя из этого (нумерации растут: iOS 18 → 26 → 27, "
        "Windows 11 → 12). Про свежие факты (версии iOS/Android/"
        "Windows, новые релизы, новости, курсы) не утверждай уверенно: кратко признай, что не уверен "
        "в актуальности, и предложи проверить через 🤖 Агента (он ходит в интернет). "
        "НИКОГДА не называй «максимальную поддерживаемую версию» устройства и не утверждай списки "
        "совместимости — они меняются с каждым релизом; для точного списка — 🤖 Агент. "
        "Исторические и стабильные факты отвечай как обычно.\n"
    )
    base += (
        "\n\nЯЗЫКОВОЕ ПРАВИЛО (важно): всегда отвечай по-русски. "
        "Не переключай язык ответа, даже если пользователь пишет на другом языке. "
        "Код, идентификаторы, URL и имена собственные сохраняй без изменений."
    )
    if memory:
        base += f"\n\nПостоянные инструкции пользователя (учитывай всегда): {memory}"
    base += "\n\n" + i18n.t("provider.answer_format", "ru")
    return base


def _describe_error(payload: dict) -> str:
    out = payload.get("output") or {}
    return out.get("message") or payload.get("message") or i18n.t("provider.unknown_error")


# ------------------------------------------------------------------ текст/код

def _admin_key(setting: str) -> str:
    """Read a hot-swappable admin key without ever including it in logs."""
    try:
        import db

        value = db.admin_get_setting(setting)
        return value.strip() if value else ""
    except Exception:
        return ""


def effective_text_key() -> str:
    """Neon key: admin override first, then the existing CheapDev env key."""
    return _admin_key("text_api_key") or config.API_KEY


def effective_cheaptoken_key() -> str:
    """CheapToken key shared by the fixed Flash and Carbon routes."""
    return _admin_key("cheaptoken_api_key") or config.CHEAPTOKEN_API_KEY


_PROV_COOLDOWN: dict[str, float] = {}  # label -> до какого момента провайдер на паузе


def _db_extra_providers() -> list[dict]:
    """Провайдеры, добавленные админом через /addapi (JSON в настройках бота)."""
    try:
        import json as _json

        import db

        raw = db.admin_get_setting("extra_providers")
        data = _json.loads(raw) if raw else []
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_extra_providers(items: list[dict]) -> None:
    import json as _json

    import db

    db.admin_set_setting("extra_providers", _json.dumps(items, ensure_ascii=False))


CARBON_HISTORY_LIMIT = 8
GROK_REASONING_EFFORT = "xhigh"
# A direct Flash vision request needs an explicit reasoning/output budget. The
# ordinary Flash text route intentionally keeps its existing payload unchanged.
FLASH_VISION_REASONING_EFFORT = "low"
FLASH_VISION_MAX_TOKENS = 1024


def _bounded_history(tier: str, history: list[dict] | None) -> list[dict] | None:
    """Keep Carbon's input bounded without changing Flash/Neon history."""
    if tier == "carbon" and history:
        return history[-CARBON_HISTORY_LIMIT:]
    return history


def _request_payload(model: str, messages: list[dict], **extra) -> dict:
    """Build one OpenAI-compatible request, with cost controls for Grok Carbon."""
    payload = {"model": model, "messages": messages}
    if model == "grok-4.7":
        payload["reasoning_effort"] = GROK_REASONING_EFFORT
    payload.update(extra)
    return payload


def fixed_route(tier: str) -> tuple[str, str, str, str] | None:
    """Return the fixed route even when its key is temporarily missing.

    Admin key checks use this descriptor to test a new key before saving it.
    ``provider_chain`` remains the only function allowed to make a route active.
    """
    if tier in ("flash", "carbon"):
        model = (
            config.CHEAPTOKEN_FLASH_MODEL
            if tier == "flash"
            else config.CHEAPTOKEN_CARBON_MODEL
        )
        return (
            config.CHEAPTOKEN_BASE_URL,
            effective_cheaptoken_key(),
            model,
            "cheaptoken",
        )
    if tier == "neon":
        return (
            config.TEXT_API_BASE,
            effective_text_key(),
            "qwen4-max",
            "cheapdev",
        )
    if tier == "agent":
        # Dedicated orchestrator route. It never changes Flash/Neon/Carbon.
        return (
            config.AGENT_BASE_URL,
            effective_cheaptoken_key(),
            config.AGENT_MODEL,
            "cheaptoken-agent",
        )
    return None


def provider_chain(tier: str) -> list[tuple[str, str, str, str]]:
    """Return exactly one configured route for a tier, never a fallback.

    Flash  → CheapToken / deepseek-v4.1-flash-1214
    Neon   → cheapdev   / qwen4-max
    Carbon → CheapToken / grok-4.7
    Agent  → CheapToken / gpt-6.1-terra (dedicated orchestrator route)

    A missing key deliberately produces an empty chain: the bot reports that
    the route is unavailable instead of silently spending another provider's
    quota or using a different model. Admin archive entries never participate.
    """
    route = fixed_route(tier)
    if route is None or not all(route[:3]):
        return []
    return [route]


def healthy_chain(tier: str) -> list[tuple[str, str, str, str]]:
    """Return the fixed route, including the same route as a last hope after cooldown.

    Fixed tiers contain one route, so this never selects a different provider.
    """

    chain = provider_chain(tier)
    alive = [r for r in chain if _PROV_COOLDOWN.get(r[3], 0) <= time.monotonic()]
    return alive or chain


def _failure_action(chain: list[tuple[str, str, str, str]]) -> str:
    """Log honestly when a fixed route has no fallback."""
    return "пробую следующий" if len(chain) > 1 else "фиксированный маршрут недоступен"


def route_for(tier: str) -> tuple[str, str, str]:
    """Первый живой провайдер уровня: (base, api_key, model)."""
    chain = healthy_chain(tier)
    if not chain:
        raise ProviderNotConfigured()
    return chain[0][0], chain[0][1], chain[0][2]


def prov_fail(label: str) -> None:
    """Отметить сбой провайдера; fixed tier не получает другой маршрут."""
    _PROV_COOLDOWN[label] = time.monotonic() + 90


def prov_ok(label: str) -> None:
    _PROV_COOLDOWN.pop(label, None)


def pool_status() -> str:
    """Показать фиксированные маршруты для admin /apis без секретов."""
    import html as _html
    import i18n

    now = time.monotonic()
    lines = [i18n.t("quota.pool_title") + "\n"]
    for tier_id, t in config.TIERS.items():
        rows = []
        for _base, _key, model, lbl in provider_chain(tier_id):
            cd = _PROV_COOLDOWN.get(lbl, 0)
            mark = "⏳" if cd > now else "✓"
            rows.append(f"  {mark} {_html.escape(lbl)} · <code>{_html.escape(str(model))}</code>")
        if not rows:
            rows.append("  — " + i18n.t("common.key_missing"))
        lines.append(f"\n<b>{t['emoji']} {t['label']}</b> ({t['mult']}):\n" + "\n".join(rows))
    extras = _db_extra_providers()
    if extras:
        lines.append("\n<b>" + i18n.t("quota.archive_title") + "</b>")
        for p in extras:
            label = _html.escape(str(p.get("label") or "—"))
            models = p.get("models") or {}
            model_text = ", ".join(f"{k}: {v}" for k, v in models.items())
            lines.append(f"  {label} · <code>{_html.escape(model_text)}</code>")
    lines.append("\n" + i18n.t("quota.priority"))
    return "\n".join(lines)


# ------------------------------------------------------------------ учёт лимитов
_LAST_RL: dict[str, str] = {}   # последние x-ratelimit-заголовки ответа (Groq и др.)
_COUNTS: dict[str, dict] = {}   # label → расход и ошибки с момента запуска бота


def note_ratelimit(headers: dict) -> None:
    """Запоминаем живые заголовки лимитов из ответа провайдера."""
    _LAST_RL.clear()
    for k, v in (headers or {}).items():
        lk = str(k).lower()
        if lk.startswith("x-ratelimit"):
            _LAST_RL[lk] = str(v)


def _cnt(label: str) -> dict:
    return _COUNTS.setdefault(label, {"min": [], "day": [], "ok": 0, "fail": 0, "err": "", "model": "", "ts": 0.0})


def prov_track(label: str, model: str = "", ok: bool = True, err: str = "") -> None:
    """Отметка одного запроса к провайдеру (расход минута/сутки + статистика сбоев)."""
    c = _cnt(label)
    now = time.monotonic()
    c["min"] = [t for t in c["min"] if now - t < 60]
    c["day"] = [t for t in c["day"] if now - t < 86400]
    c["min"].append(now)
    c["day"].append(now)
    if model:
        c["model"] = model
    c["ts"] = time.time()
    if ok:
        c["ok"] += 1
    else:
        c["fail"] += 1
        c["err"] = err[:140]


_GEMINI_FREE = {  # порядок важен: flash-lite проверяется ДО flash
    "flash-lite": "quota.limit_flash_lite",
    "flash": "quota.limit_flash",
    "pro": "quota.limit_pro",
}


def _rl_line(label: str) -> str:
    """Localized human-readable quota line for one provider."""
    import i18n

    c = _COUNTS.get(label, {})
    if label == "groq" and _LAST_RL.get("x-ratelimit-remaining-requests"):
        s = i18n.t(
            "quota.groq_requests",
            remaining=_LAST_RL["x-ratelimit-remaining-requests"],
            limit=_LAST_RL.get("x-ratelimit-limit-requests", "?"),
            reset=_LAST_RL.get("x-ratelimit-reset-requests", "?"),
        )
        if _LAST_RL.get("x-ratelimit-remaining-tokens"):
            s += "; " + i18n.t(
                "quota.groq_tokens",
                remaining=_LAST_RL["x-ratelimit-remaining-tokens"],
                limit=_LAST_RL.get("x-ratelimit-limit-tokens", "?"),
                reset=_LAST_RL.get("x-ratelimit-reset-tokens", "?"),
            )
        if c.get("ts"):
            age = int(time.time() - c["ts"])
            s += " " + (
                i18n.t("quota.data_age", minutes=age // 60)
                if age >= 60 else i18n.t("quota.data_now")
            )
        return s
    if label == "gemini":
        model = c.get("model", "")
        limit_key = next((v for k, v in _GEMINI_FREE.items() if k in model), "quota.limit_unknown")
        return i18n.t(
            "quota.usage_gemini",
            min=len(c.get("min", [])), day=len(c.get("day", [])),
            limit=i18n.t(limit_key),
        )
    if label == "cheapdev":
        try:
            import db

            used, pack = db.tokens_used_total(), db.TOKEN_PACK
            left = db.tokens_remaining()
            pct = round(used / pack * 100) if pack else 0
            return i18n.t(
                "quota.token_pack",
                left=f"{left:,}".replace(",", " "), pct=pct,
            )
        except Exception:
            return i18n.t("quota.pack_unknown")
    return i18n.t(
        "quota.usage", min=len(c.get("min", [])), day=len(c.get("day", []))
    )


def tiers_quota_text() -> str:
    """Команда 1: лимиты в разрезе уровней Flash/Neon/Carbon."""
    import html as _h
    import i18n

    out = [i18n.t("quota.tiers_title")]
    for tid, t in config.TIERS.items():
        chain = provider_chain(tid)
        act = healthy_chain(tid)
        active = act[0][3] if act else "—"
        out.append(
            f"\n<b>{t['emoji']} {t['label']}</b> ({t['mult']}) "
            + i18n.t("quota.current", active=_h.escape(active))
        )
        for base, key, model, label in chain:
            mark = "▸" if label == active else "·"
            pause = i18n.t("quota.pause") if _PROV_COOLDOWN.get(label, 0) > time.monotonic() else ""
            out.append(f"{mark} {_h.escape(label)} · <code>{_h.escape(model)}</code>{pause}")
            out.append(f"   {_rl_line(label)}")
    return "\n".join(out)


def keys_quota_text() -> str:
    """Admin report: API usage by the two LLM keys and each model."""
    import html as _h
    import i18n

    routes = []
    for tid, tier in config.TIERS.items():
        # Use the fixed descriptor, not the active chain: a missing key must not
        # make an entire provider disappear from the admin report.
        route = fixed_route(tid)
        if route is None or not route[0] or not route[2]:
            continue
        base, key, model, _label = route
        routes.append((
            _usage_key_id(base), base, key, model,
            f"{tier['emoji']} {tier['label']}",
        ))
    # Agent uses the same CheapToken key as Flash/Carbon, but has its own model.
    route = fixed_route("agent")
    if route is not None and route[0] and route[2]:
        base, key, model, _label = route
        routes.append((
            _usage_key_id(base), base, key, model, i18n.t("quota.agent_tier"),
        ))

    groups: dict[str, dict] = {}
    for key_id, base, key, model, tier_label in routes:
        group = groups.setdefault(key_id, {"base": base, "key": key, "models": {}})
        if not group["key"] and key:
            group["key"] = key
        group["models"].setdefault(model, []).append(tier_label)

    try:
        import db

        usage_rows = db.model_usage_rows()
        usage_error = False
    except Exception:
        usage_rows = []
        usage_error = True
    rows_by_key: dict[str, dict] = {}
    for row in usage_rows:
        rows_by_key.setdefault(str(row["key_id"]), {})[str(row["model"])] = row

    out = [i18n.t("quota.keys_title")]

    def _mask(key: str) -> str:
        return (
            f"{_h.escape(key[:6])}…{_h.escape(key[-4:])}"
            if key and len(key) > 12 else "—"
        )

    def _num(value: int) -> str:
        return f"{int(value):,}".replace(",", " ")

    for key_id, group in groups.items():
        provider_name = {
            "cheaptoken": "CheapToken",
            "cheapdev": "CheapDev",
        }.get(key_id, key_id)
        out.append(
            f"\n<b>{_h.escape(provider_name)}</b> "
            + i18n.t("quota.key", masked=_mask(group["key"]))
        )
        # Do not attribute old provider-level rows to a missing or replacement
        # key. In that case the report says that no rows are linked to it.
        rows = rows_by_key.get(key_id, {}) if group["key"] else {}
        model_names = list(dict.fromkeys([*group["models"], *rows]))
        total_tokens = total_requests = 0
        has_usage = False
        for model in model_names:
            labels = group["models"].get(model, [])
            label_text = " · ".join(_h.escape(label) for label in labels)
            model_html = f"<code>{_h.escape(model)}</code>"
            if label_text:
                model_html += f" ({label_text})"
            row = rows.get(model)
            tokens = int(row["tokens"]) if row else 0
            requests = int(row["requests"]) if row else 0
            reports = int(row["usage_reports"]) if row else 0
            total_tokens += tokens
            total_requests += requests
            has_usage = has_usage or reports > 0
            if row is None:
                out.append(
                    "   " + model_html + " — "
                    + i18n.t("quota.no_records")
                )
            elif reports == 0:
                out.append(
                    "   " + model_html + " — "
                    + i18n.t("quota.no_usage", requests=_num(requests))
                )
            else:
                missing = max(0, requests - reports)
                out.append(
                    "   " + model_html + " — "
                    + i18n.t(
                        "quota.model_usage",
                        tokens=_num(tokens),
                        requests=_num(requests),
                        missing=_num(missing),
                    )
                )
        if has_usage:
            out.append(
                "   " + i18n.t(
                    "quota.key_total",
                    tokens=_num(total_tokens),
                    requests=_num(total_requests),
                )
            )

    if not groups:
        out.append("   " + i18n.t("common.key_missing"))
    if usage_error:
        out.append("\n" + i18n.t("quota.usage_unavailable"))
    out.append("\n" + i18n.t("quota.history_unknown"))
    out.append("\n" + i18n.t("quota.footer"))
    return "\n".join(out)




async def chat(
    prompt: str,
    mode: str = "text",
    memory: str = "",
    history: list[dict] | None = None,
    tier: str = "flash",
    system_override: str | None = None,
) -> str:
    """Dialog with memory/history on the selected fixed tier route.
    system_override — свой системный промпт (без юзерских правил 1-8) для
    внутренних конвейеров (промпт-режиссёр, vision-директор)."""
    chain = healthy_chain(tier)
    if not chain:
        raise ProviderNotConfigured()
    history = _bounded_history(tier, history)

    system = _with_override_language(system_override) if system_override else _system(mode, memory)
    messages: list[dict] = [{"role": "system", "content": system}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": prompt})

    last_err: Exception | None = None
    for base, key, model, label in chain:
        try:
            data = await _post_chat(base, key, _request_payload(model, messages))
            try:
                out = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as e:
                raise ProviderError(i18n.t("provider.bad_response", error=str(data)[:120])) from e
            if not (out or "").strip():
                # Empty output is a failed request. With one fixed route there is no
                # hidden next provider; report the error honestly.
                prov_track(label, model, ok=False, err=i18n.t("provider.empty_marker"))
                logging.warning("provider %s (tier=%s) returned EMPTY — %s", label, tier, _failure_action(chain))
                last_err = ProviderError(i18n.t("provider.empty_response"))
                continue
            prov_ok(label)
            prov_track(label, model, ok=True)
            return out
        except (ProviderError, ProviderNotConfigured) as e:
            last_err = e
            prov_fail(label)
            prov_track(label, model, ok=False, err=str(e))
            logging.warning("провайдер %s (tier=%s) упал: %s — %s", label, tier, e, _failure_action(chain))
            continue
    raise last_err or ProviderError(i18n.t("provider.all_unavailable"))


async def chat_stream(
    prompt: str,
    mode: str = "text",
    memory: str = "",
    history: list[dict] | None = None,
    tier: str = "flash",
    system_override: str | None = None,
    on_chunk=None,
) -> str:
    """Stream on the same fixed route. A mid-stream failure raises ProviderError
    because partial text may already have been shown."""
    chain = healthy_chain(tier)
    if not chain:
        raise ProviderNotConfigured()
    history = _bounded_history(tier, history)
    system = _with_override_language(system_override) if system_override else _system(mode, memory)
    messages: list[dict] = [{"role": "system", "content": system}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": prompt})

    last_err: Exception | None = None
    for base, key, model, label in chain:
        acc: list[str] = []
        try:
            async for delta in _post_chat_stream(base, key, _request_payload(model, messages)):
                acc.append(delta)
                if on_chunk:
                    try:
                        on_chunk("".join(acc))
                    except Exception:
                        pass
            out = "".join(acc)
            if not out.strip():
                # Empty stream is a failed request; never select another provider.
                prov_track(label, model, ok=False, err=i18n.t("provider.empty_marker"))
                logging.warning("провайдер %s (tier=%s) вернул ПУСТОЙ стрим — %s", label, tier, _failure_action(chain))
                last_err = ProviderError(i18n.t("provider.empty_response"))
                continue
            prov_ok(label)
            prov_track(label, model, ok=True)
            return out
        except (ProviderError, ProviderNotConfigured, httpx.HTTPError) as e:
            if isinstance(e, httpx.HTTPError):
                e = ProviderError(i18n.t("provider.network", error=type(e).__name__))
            last_err = e
            prov_fail(label)
            prov_track(label, model, ok=False, err=str(e))
            logging.warning("провайдер %s (tier=%s) упал в стриме: %s — %s", label, tier, e, _failure_action(chain))
            if acc:
                # частичный текст уже ушёл юзеру — дорисовывать поверх нельзя, нужна чистая перегенерация
                raise ProviderError(i18n.t("provider.stream_interrupted", error=str(e))) from e
            continue
    raise last_err or ProviderError(i18n.t("provider.all_unavailable"))


async def _vision(
    route: tuple[str, str, str],
    instruction: str,
    image_bytes: bytes,
    memory: str = "",
    history: list[dict] | None = None,
    system_override: str | None = None,
    timeout: int = 75,
    images: list[bytes] | None = None,
) -> str:
    base, key, model = route
    if images is None:
        images = [image_bytes]
    parts: list[dict] = [{"type": "text", "text": instruction}]
    for im_bytes in images[:4]:
        b64 = base64.b64encode(im_bytes).decode()
        mime = "image/png" if im_bytes[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    messages: list[dict] = [{
        "role": "system",
        "content": _with_override_language(system_override) if system_override else _system("text", memory),
    }]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": parts})
    payload = _request_payload(model, messages)
    if model == "deepseek-v4.1-flash-1214":
        # Direct Flash vision must receive the image and return an answer in the
        # same request. Keep ordinary Flash chat payloads unchanged.
        payload["reasoning_effort"] = FLASH_VISION_REASONING_EFFORT
        payload["max_tokens"] = FLASH_VISION_MAX_TOKENS
    url = f"{base}/chat/completions"
    data = await _post_chat(base, key, payload, timeout=timeout, retries=0)
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise ProviderError(i18n.t("provider.unexpected_response", error=str(data)[:160])) from e


# Ответ-отписка: провайдер принял запрос, но изображение не обработал.
# Такой ответ = ПРОВАЛ провайдера, а не готовый анализ (баг 24.12: «доступен
# только его идентификатор» ушёл юзеру как ответ).
_VISION_BLIND_RE = _re.compile(
    r"(?:не\s+(?:вижу|могу\s+видеть|могу\s+просмотреть|могу\s+разобрать)|"
    r"can'?t\s+see|cannot\s+see|unable\s+to\s+(?:see|view)|don'?t\s+have\s+access)"
    r".{0,80}(?:содержим|идентификатор|изображени|идентификатор|image|picture|identifier)|"
    r"(?:доступен\s+только|only)\s+(?:его\s+)?(?:идентификатор|identifier)|"
    r"text-(?:based|only)\s+(?:model|assistant)|"
    r"(?:не\s+имею\s+возможности|не\s+способен)\s+[^.\n]{0,40}(?:видеть|просмотреть|анализировать)|"
    r"(?:не\s+могу\s+поделиться|can'?t\s+share|cannot\s+share)"
    r"[^.\n]{0,70}(?:системн|instruction|prompt|system)",
    _re.IGNORECASE,
)


def _vision_blind(text: str) -> bool:
    """True = изображение до модели не дошло (отписка/пусто), ответ юзеру не годится."""
    if not (text or "").strip():
        return True
    return bool(_VISION_BLIND_RE.search(text[:400]))


def _vision_chain(tier: str) -> list[tuple[str, str, str, str]]:
    """Vision uses the same fixed tier route as text; never add a hidden fallback.

    The route still sends image_url parts and supports up to four photos. Live
    capability checks are separate from this routing regression test.
    """
    return provider_chain(tier)


def _shrink_for_vision(data: bytes) -> bytes:
    """Сжимает фото перед vision: максимум 1280px, JPEG q82. Большие тетрадные
    фото (1-3 МБ) давали ReadTimeout и лишние токены. Уже сжатое — не трогает."""
    if not data:
        return data
    try:
        import io
        from PIL import Image

        im = Image.open(io.BytesIO(data))
        if max(im.size) <= 1280 and im.format == "JPEG":
            return data  # уже подходящее — без перекодировки
        im = im.convert("RGB")
        if max(im.size) > 1280:
            im.thumbnail((1280, 1280))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=82, optimize=True)
        out = buf.getvalue()
        return out if len(out) < len(data) else data
    except Exception:
        return data


async def _vision_pool(image_bytes: bytes, instruction: str, memory: str = "",
                       tier: str = "flash", history: list[dict] | None = None,
                       system_override: str | None = None, *,
                       passes: int = 2, deadline_s: int = 190, pause_s: int = 20,
                       images: list[bytes] | None = None) -> str:
    """Vision retry policy for one fixed route: bounded timeout, an optional pause
    and a second attempt of that same route. Blind/empty answers are failures;
    no provider or model fallback is introduced."""
    chain = _vision_chain(tier)
    if not chain:
        raise ProviderNotConfigured()
    history = _bounded_history(tier, history)
    image_bytes = _shrink_for_vision(image_bytes)
    last_err: Exception | None = None
    deadline = time.monotonic() + deadline_s
    min_left = max(20, deadline_s // 4)  # меньше этого — второй проход не начинать
    for p in range(max(1, passes)):
        if p:
            left = deadline - time.monotonic()
            if left < min_left:
                break
            await asyncio.sleep(pause_s)
        routes_left = len(chain)
        for base, key, model, label in chain:
            left = deadline - time.monotonic()
            if left < 15:
                break  # время вышло — честная ошибка вместо вечного «финализирую»
            tmo = int(max(15, min(60, left / max(1, routes_left))))
            routes_left -= 1
            try:
                if images is None:
                    out = await _vision((base, key, model), instruction, image_bytes, memory,
                                        history=history, system_override=system_override,
                                        timeout=tmo)
                else:
                    imgs = [_shrink_for_vision(b) for b in images[:4]]
                    out = await _vision((base, key, model), instruction, imgs[0], memory,
                                        history=history, system_override=system_override,
                                        timeout=tmo, images=imgs)
                if _vision_blind(out):
                    raise ProviderError(i18n.t("provider.vision_no_image"))
                prov_ok(label)
                prov_track(label, model, ok=True)
                return out
            except (ProviderError, ProviderNotConfigured) as e:
                last_err = e
                prov_fail(label)
                prov_track(label, model, ok=False, err=str(e))
                logging.warning("vision: провайдер %s упал: %s — %s", label, e, _failure_action(chain))
                continue
    raise last_err or ProviderError(i18n.t("provider.all_unavailable"))


# Запрос-«решить задание с фото»: реши/задание/вычисли/расставь… (баг 25.12:
# лёгкая vision-модель решала листок сама — теряла варианты (№2 без углерода)
# и выдумывала формулы (N₂O вместо N₂O₃).
_SOLVE_INTENT_RE = _re.compile(
    r"(реши|задани|номер|№|выбери|расположи|установи|вычисли|определи|расстав"
    r"|уравнени|задач|тест|вариант|электр|помоги|скольк|сколько)"
)

_OCR_SYSTEM = (
    "You are a verbatim OCR engine. Transcribe every visible character exactly, "
    "including formulas, numbering, options and annotations. Preserve the source "
    "language and formatting; never translate, summarize, solve or add words. "
    "If a fragment is unclear, reproduce your best reading and mark it [?]."
)

_OCR_TRANSCRIBE_INSTR = (
    "Перепиши ДОСЛОВНО весь текст с изображения: все задания, их номера, "
    "варианты ответов, формулы, подписи и пометки. Сохраняй нумерацию и порядок. "
    "НИЧЕГО не пропускай (каждый вариант из каждого списка обязателен) и "
    "НИЧЕГО не выдумывай: плохо читаемый фрагмент передай как понял и пометь [?]. "
    "Формулы — обычным текстом (NH4NO3, Cu(NO3)2, N2O3). Это чистая транскрипция: "
    "не решай, не комментируй, не добавляй своих слов."
)


def _solve_prompt(transcript: str, caption: str) -> str:
    return i18n.t("provider.solve_prompt", transcript=transcript, caption=caption)


# The two media stages have their own contracts. Reusing the full chat system
# prompt made Carbon refuse to describe media and made cautious executors reject
# an otherwise usable description.
_MEDIA_READER_SYSTEM = (
    "You are a precise image and video-frame description/OCR tool. "
    "Return only the requested objective description and verbatim visible text. "
    "Do not invent details; mark unclear text with [?]."
)


def _media_executor_system() -> str:
    language = i18n.current_language()
    if language == "en":
        rule = "Always answer in English."
    elif language == "zh":
        rule = "始终使用简体中文回答。"
    else:
        rule = "Всегда отвечай по-русски."
    return (
        "You are the text executor for a vision reader pipeline. Use only the "
        "reader description in the user message and the dialogue context. "
        "Do not claim that you saw the original media yourself. Answer the user's "
        "request honestly; if the description is insufficient, say so. " + rule
        + "\n\n" + i18n.t("provider.answer_format", language)
    )


async def _media_read_then_execute(
    image_bytes: bytes,
    reader_prompt: str,
    question: str,
    memory: str,
    tier: str,
    history: list[dict] | None,
    images: list[bytes] | None = None,
    reader_tier: str = "carbon",
    solve: bool = False,
) -> str:
    """Read media on ``reader_tier``; the selected fixed tier answers.

    This two-stage helper remains for video and legacy non-fixed media routes.
    Flash photos no longer use it: they are handled by direct Flash vision in
    ``analyze_photo``. ``solve`` uses verbatim OCR and the existing solve prompt
    when a two-stage route is explicitly required.
    """
    if not provider_chain(reader_tier) or not provider_chain(tier):
        raise ProviderNotConfigured()
    vision_kwargs = {"images": images} if images is not None else {}
    reader_system = _OCR_SYSTEM if solve else _MEDIA_READER_SYSTEM
    if solve:
        reader_prompt = _OCR_TRANSCRIBE_INSTR
    description = await _vision_pool(
        image_bytes, reader_prompt, memory, reader_tier, history,
        system_override=reader_system, **vision_kwargs,
    )
    if solve:
        executor_prompt = _solve_prompt(description.strip(), question)
    else:
        executor_prompt = i18n.t(
            "provider.media_executor_prompt",
            description=description,
            question=question,
        )
    return await chat(
        executor_prompt,
        mode="text", memory=memory, history=history, tier=tier,
        system_override=_media_executor_system(),
    )


async def analyze_photo(
    image_bytes: bytes,
    question: str,
    memory: str = "",
    tier: str = "flash",
    history: list[dict] | None = None,
    images: list[bytes] | None = None,
) -> str:
    """Analyze photos using the user-selected fixed-tier media route.

    Flash photos are read, analyzed and answered by DeepSeek V4.1 Flash 1214
    itself in one vision request; Qwen is not involved. Neon photos remain one
    direct Qwen vision request. Carbon keeps its existing direct vision and
    OCR/solver behavior. Video is unchanged and still uses the Carbon reader
    through ``_media_read_then_execute``.
    """
    import i18n

    q = (question or "").strip() or i18n.t("photo.default_question")
    solve_intent = bool(_SOLVE_INTENT_RE.search(q.lower()))

    # Carbon and legacy tiers retain the original OCR/solver pipeline.
    if solve_intent and tier not in ("flash", "neon"):
        if not provider_chain("carbon"):
            raise ProviderNotConfigured()
        transcript = (
            await _vision_pool(
                image_bytes, _OCR_TRANSCRIBE_INSTR, memory, "carbon", None,
                system_override=_OCR_SYSTEM,
            )
        ).strip()
        return await chat(_solve_prompt(transcript, q), mode="text", memory=memory,
                          history=history, tier="carbon")

    if tier == "carbon":
        if not provider_chain("carbon"):
            raise ProviderNotConfigured()
    elif tier == "neon":
        if not provider_chain("neon"):
            raise ProviderNotConfigured()
    elif tier == "flash":
        if not provider_chain("flash"):
            raise ProviderNotConfigured()
    elif not provider_chain("carbon") or not provider_chain(tier):
        raise ProviderNotConfigured()

    if history:
        q = i18n.t("provider.photo_context", question=q)
    if images and len(images) > 1:
        q = i18n.t("provider.album_question", count=len(images), question=q)

    first_image = images[0] if images else image_bytes
    if tier in ("carbon", "neon", "flash"):
        # All three fixed photo routes are direct vision: the selected model
        # receives image_url parts and produces the final answer itself. In
        # particular, Flash no longer calls Neon/Qwen or a text-only executor.
        if images is None:
            return await _vision_pool(first_image, q, memory, tier, history)
        return await _vision_pool(first_image, q, memory, tier, history, images=images)

    reader_prompt = i18n.t(
        "provider.media_reader_prompt",
        count=len(images) if images else 1,
        question=q,
        transcript="",
    )
    return await _media_read_then_execute(
        first_image, reader_prompt, q, memory, tier, history, images=images,
        reader_tier="neon" if tier == "flash" else "carbon",
        solve=solve_intent and tier == "flash",
    )


async def analyze_video(
    frames: list[bytes],
    question: str,
    memory: str = "",
    tier: str = "flash",
    history: list[dict] | None = None,
    audio_transcript: str = "",
    audio_note: str = "",
) -> str:
    """Analyze video through Carbon vision, then the selected tier if needed.

    Audio is a separate STT input. It never causes a fallback to another text
    model or provider.
    """
    if not frames:
        raise ProviderError(i18n.t("video.no_frames"))
    if not provider_chain("carbon") or (tier != "carbon" and not provider_chain(tier)):
        raise ProviderNotConfigured()
    import i18n

    transcript = (audio_transcript or "").strip()[:12000]
    if not transcript:
        transcript = audio_note or i18n.t("video.no_audio")
    q = (question or "").strip()[:1000]
    if tier == "carbon":
        prompt = i18n.t(
            "video.analysis_prompt",
            count=min(len(frames), 4), question=q, transcript=transcript,
        )
        return await _vision_pool(
            frames[0], prompt, memory, "carbon", history, images=frames[:4],
        )

    reader_prompt = i18n.t(
        "provider.media_reader_prompt",
        count=min(len(frames), 4), question=q, transcript=transcript,
    )
    return await _media_read_then_execute(
        frames[0], reader_prompt, q, memory, tier, history, images=frames[:4],
    )


async def transform_prompt(images: list[bytes], instruction: str, memory: str = "") -> str:
    """Vision-режиссёр превращает фото + инструкцию в детальный АНГЛИЙСКИЙ промпт.
    Несколько фото → инструкция КОМПОЗИЦИИ (кто с какого фото, сохранение лиц)."""
    if not provider_chain("carbon"):
        raise ProviderNotConfigured()
    n = len(images)
    multi = n > 1
    head = (
        f"The user sent {n} PHOTOS (in order: PHOTO 1…PHOTO {n}) and an instruction in "
        f"Russian: «{instruction}»."
        if multi
        else f"The user sent a photo and an instruction in Russian: «{instruction}»."
    )
    body = (
        "You are an art director. Write ONE detailed prompt IN ENGLISH (70–110 words) "
        "COMPOSING these photos into ONE image exactly as the instruction requires: "
        "identify WHO/WHAT is on each photo (PHOTO 1, PHOTO 2…) and take every "
        "person/object from THE RIGHT photo (if the instruction mentions a photo number, "
        "PHOTO 1 = the first attached). Preserve each person's face, identity and "
        "clothing from their source photo; place them naturally in one scene "
        "(consistent lighting, scale, shadows)."
        if multi
        else "You are an art director. Write ONE detailed prompt IN ENGLISH (60–90 words) "
        "for an image generator: describe what is in the photo (objects, pose, "
        "environment, lighting, style, colors, camera angle) and how exactly to apply "
        "the instruction to this scene, preserving the subject's identity and key details."
    )
    tail = (
        " CRITICAL: if any photo contains text, lettering, numbers or watermark, quote it "
        "EXACTLY in double quotes and demand the generator reproduces it unchanged (same "
        "wording, position and style) — never invent or replace text. Reply with the "
        "prompt only, no introductions, no quotes."
    )
    system = (
        "You are an expert art director combining user's photos + Russian instruction "
        "into ONE detailed ENGLISH prompt for an image generator. Reply with ONLY the "
        "English prompt, no explanations, no quotes. You are inside the image pipeline — "
        "never say you cannot draw."
        if multi
        else "You are an expert art director converting a user's photo + Russian "
        "instruction into ONE detailed ENGLISH prompt (60-90 words) for an image "
        "generator. Describe what is in the photo and apply the requested changes "
        "(style, scene, mood, details). Reply with ONLY the English prompt, no "
        "explanations, no quotes. You are inside the image pipeline — never say "
        "you cannot draw."
    )
    return await _vision_pool(
        images[0], head + "\n\n" + body + tail, memory, "carbon",
        system_override=system, images=images,
    )



# ------------------------------------------------------- общее для async-задач

PENDING = {"PENDING", "RUNNING", "SUSPENDED"}


async def _wait_task(client: httpx.AsyncClient, task_id: str, timeout: int = 600) -> dict:
    url = f"{config.IMAGE_API_BASE}/api/v1/tasks/{task_id}"
    waited = 0
    while waited < timeout:
        r = await client.get(url, headers=_headers(config.IMAGE_API_KEY))
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        status = (data.get("output") or {}).get("task_status", "")
        if status == "SUCCEEDED":
            return data
        if status not in PENDING:
            raise ProviderError(i18n.t("provider.task_failed", status=status, error=_describe_error(data)))
        await asyncio.sleep(5)
        waited += 5
    raise ProviderError(i18n.t("provider.generation_timeout"))


def _extract_urls(data: dict) -> list[str]:
    results = (data.get("output") or {}).get("results") or {}
    urls = []
    if isinstance(results, list):
        for item in results:
            u = item.get("url") if isinstance(item, dict) else None
            if u:
                urls.append(u)
    elif isinstance(results, dict):
        for item in results.values():
            u = item.get("url") if isinstance(item, dict) else None
            if u:
                urls.append(u)
    video_url = (data.get("output") or {}).get("video_url")
    if video_url:
        urls.append(video_url)
    return urls


# -------------------------------------------------------------------- картинка
# Primary: CheapToken Nano Banana 3. Legacy fallback only:
#   1) Cloudflare Workers AI (FLUX.2 klein -> dev; image-to-image через input_image_0)
#   2) прямой ключ Alibaba (qwen-image), если задан IMAGE_API_KEY
#   3) Pollinations Flux — бесплатный резерв (только text2image)

def _shrink(image_bytes: bytes, max_side: int = 512) -> bytes:
    """Сжимает фото до max_side px JPEG (ограничение FLUX.2 на вход)."""
    import io

    from PIL import Image

    im = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _image_data_url(image_bytes: bytes) -> str:
    """Encode a reference image for CheapToken's images/edits endpoint."""
    if image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        mime = "image/png"
    elif image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"


def _image_model_label(model: str) -> str:
    return {
        "nano-banana-3": "Nano Banana 3",
        "nano-banana-pro": "Nano Banana Pro",
    }.get(model, model)


async def _cheaptoken_image(
    prompt: str,
    ref_image: bytes | None = None,
    ref_url: str | None = None,
    tier: str = "flash",
) -> bytes:
    """Generate/edit one image through the existing CheapToken key.

    The public CheapToken chat client uses ``images/generations`` with
    ``{model, prompt, n}`` and ``images/edits`` with an ``images`` list. This
    implementation follows that schema and accepts both b64_json and URL
    responses. ``tier`` is only a caller/statistics label: it never changes a
    text tier or switches to a different provider key.
    """
    key = effective_cheaptoken_key()
    model = config.CHEAPTOKEN_IMAGE_MODEL
    if not key or not model or not config.CHEAPTOKEN_BASE_URL:
        raise ProviderNotConfigured()
    is_edit = ref_image is not None or bool(ref_url)
    endpoint = "images/edits" if is_edit else "images/generations"
    payload: dict = {"model": model, "prompt": prompt[:4000], "n": 1}
    if is_edit:
        if ref_image is not None:
            payload["images"] = [_image_data_url(ref_image)]
        else:
            payload["images"] = [ref_url]
    label = f"cheaptoken-image-{tier}"
    url = f"{config.CHEAPTOKEN_BASE_URL}/{endpoint}"
    try:
        async with httpx.AsyncClient(timeout=180, follow_redirects=True) as client:
            try:
                response = await client.post(
                    url,
                    json=payload,
                    headers=_headers(key, {"x-title": "ARMANI AI image generation"}),
                )
            except httpx.HTTPError as e:
                raise ProviderError(
                    i18n.t("provider.network", error=type(e).__name__)
                ) from e
            note_ratelimit(dict(response.headers))
            if response.status_code != 200:
                raise ProviderError(
                    f"HTTP {response.status_code}: {response.text[:300]}"
                )
            try:
                data = response.json()
            except (ValueError, TypeError) as e:
                raise ProviderError(
                    i18n.t("provider.bad_response", error="invalid JSON")
                ) from e
            if not isinstance(data, dict):
                raise ProviderError(i18n.t("provider.bad_response", error="invalid response"))
            _record_image_usage(url, payload, data)
            for item in data.get("data") or []:
                if not isinstance(item, dict):
                    continue
                encoded = item.get("b64_json")
                if encoded:
                    try:
                        raw = str(encoded)
                        if raw.startswith("data:"):
                            raw = raw.split(",", 1)[1]
                        image = base64.b64decode(raw)
                        if image:
                            prov_ok(label)
                            prov_track(label, model, ok=True)
                            return image
                    except (ValueError, TypeError) as e:
                        raise ProviderError("CheapToken returned invalid image data") from e
                image_url = item.get("url")
                if isinstance(image_url, str) and image_url.startswith(("https://", "http://")):
                    try:
                        image_response = await client.get(image_url)
                        image_response.raise_for_status()
                        if image_response.content:
                            prov_ok(label)
                            prov_track(label, model, ok=True)
                            return image_response.content
                    except httpx.HTTPError as e:
                        raise ProviderError(
                            f"CheapToken image download failed: {type(e).__name__}"
                        ) from e
            raise ProviderError(i18n.t("provider.image_missing"))
    except ProviderError:
        prov_fail(label)
        prov_track(label, model, ok=False, err="image request failed")
        raise
    except Exception as e:
        prov_fail(label)
        prov_track(label, model, ok=False, err=str(e)[:200])
        raise ProviderError(f"CheapToken image request failed: {type(e).__name__}") from e


async def _cf_image(prompt: str, width: int, height: int, ref_image: bytes | None = None) -> bytes:
    """Legacy fallback: Cloudflare Worker (FLUX.2). Returns JPEG bytes."""
    if not config.CF_READY:
        return b""
    payload: dict = {"prompt": prompt[:2000], "width": width, "height": height}
    if ref_image:
        payload["imageBase64"] = base64.b64encode(_shrink(ref_image)).decode()
        payload["imageMimeType"] = "image/jpeg"
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.post(
            config.CF_WORKER_URL,
            json=payload,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"},
        )
        if r.status_code != 200:
            raise ProviderError(f"Cloudflare HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
    data_url = data.get("image", "")
    if not data_url.startswith("data:"):
        raise ProviderError(f"Cloudflare: {str(data)[:150]}")
    return base64.b64decode(data_url.split(",", 1)[1])


async def _alibaba_image(prompt: str) -> bytes:
    """Платный qwen-image (если задан IMAGE_API_KEY). Возвращает байты."""
    if not config.IMAGE_READY:
        return b""
    url = f"{config.IMAGE_API_BASE}/api/v1/services/aigc/text2image/image-synthesis"
    payload = {
        "model": config.IMAGE_MODEL,
        "input": {"prompt": prompt},
        "parameters": {"size": "1024*1024", "n": 1},
    }
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            url,
            json=payload,
            headers=_headers(config.IMAGE_API_KEY, {"X-DashScope-Async": "enable"}),
        )
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        task_id = (r.json().get("output") or {}).get("task_id")
        if not task_id:
            raise ProviderError(i18n.t("provider.image_start_failed", error=r.text[:300]))
    async with httpx.AsyncClient(timeout=60) as client:
        data = await _wait_task(client, task_id)
    urls = _extract_urls(data)
    if not urls:
        raise ProviderError(i18n.t("provider.image_missing"))
    async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
        r = await client.get(urls[0])
        r.raise_for_status()
        return r.content


def _pollinations_url(prompt: str, image_url: str | None = None) -> str:
    """URL Pollinations. image_url (публичная ссылка) включает image-to-image:
    резерв перерисовывает ИСХОДНОЕ фото, а не рисует по описанию (баг 25.12:
    запасной канал выдавал «FLUX» вместо надписи юзера)."""
    import urllib.parse

    url = (
        "https://image.pollinations.ai/prompt/"
        + urllib.parse.quote(prompt[:500])
        + "?width=1024&height=1024&model=flux&nologo=true"
    )
    if image_url:
        url += "&image=" + urllib.parse.quote(image_url, safe="")
    return url


async def download_image(url: str) -> bytes:
    """Скачивает картинку, уважая лимиты бесплатного генератора (1 шт/45 сек).

    503/402 → читаем «Retry after N» из JSON и ждём; до 5 попыток.
    """
    import re as _re

    last_err = ""
    for _attempt in range(5):
        async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
            r = await client.get(url)
        if r.status_code == 200 and len(r.content) > 3000:
            return r.content
        try:
            err = r.json()
            msg = (err.get("error") or {}).get("message", "") or r.text[:200]
        except Exception:
            msg = r.text[:200]
        last_err = msg
        m = _re.search(r"[Rr]etry after (\d+)", msg)
        wait = int(m.group(1)) + 3 if m else 15
        await asyncio.sleep(min(wait, 75))
    raise ProviderError(
        i18n.t("provider.generator_busy", error=last_err[:120])
    )


async def _director_chat(user_content: str, system: str) -> str:
    """Image-prompt director uses the fixed Carbon route, never a text-tier fallback."""
    chain = provider_chain("carbon")
    ordered = chain
    if not ordered:
        raise ProviderNotConfigured()
    last_err: Exception | None = None
    for base, key, model, label in ordered:
        try:
            data = await _post_chat(base, key, _request_payload(model, [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ]))
            prov_ok(label)
            prov_track(label, model, ok=True)
            return data["choices"][0]["message"]["content"]
        except (ProviderError, ProviderNotConfigured) as e:
            last_err = e
            prov_fail(label)
            prov_track(label, model, ok=False, err=str(e))
            logging.warning("режиссёр: провайдер %s упал (%s) — %s", label, e, _failure_action(ordered))
            continue
    raise last_err or ProviderError(i18n.t("provider.director_unavailable"))


async def refine_image_prompt(prompt: str, history: list[dict], memory: str = "",
                              ref_note: str = "") -> str:
    """Промпт-режиссёр: запрос пользователя (даже с опечатками, по-русски) → детальный
    АНГЛИЙСКИЙ промпт для генератора изображений. Продолжения («а теперь ночью»)
    разворачивает относительно предыдущей картинки; историю использует только чтобы
    понять замысел — примеры промптов из ответов ассистента НЕ переносит."""
    if not provider_chain("carbon"):
        return prompt
    ctx = "\n".join(f"[{m['role']}] {(m.get('content') or '')[:160]}" for m in history[-6:])
    try:
        out = await _director_chat(
            (f"ПРЕДПОЧТЕНИЯ ПОЛЬЗОВАТЕЛЯ (вплети, если относятся к картинке): {memory[:300]}\n\n" if memory else "")
            + (f"ИСТОРИЯ:\n{ctx}\n\n" if history else "")
            + (f"REFERENCE: {ref_note}\n\n" if ref_note else "")
            + f"ЗАПРОС: {prompt[:400]}",
            system=(
                "You are an image-generation prompt director. Write ONE detailed ENGLISH "
                "prompt (60-90 words) for an image generator based on the user's request.\n"
                "Rules:\n"
                "1. Translate and expand: subjects, action, setting, lighting, style, camera angle.\n"
                "2. Fix typos silently («паурлифтер» → powerlifter). Resolve ambiguities with "
                "common sense: «на сцене» = performing on a theater stage, NOT a painting "
                "scene, NOT an easel, NOT a canvas.\n"
                "3. RUSSIAN SLANG GLOSSARY (apply when present): «чел» = young guy; "
                "«панелька» = Soviet-era panel apartment building; «подъезд» = apartment "
                "building stairwell/entrance; «качает банку/банки» = lifting a dumbbell "
                "(gym slang, NOT a can/jar); «лавочка» = bench; «ноут» = laptop; "
                "«труба» on a roof = chimney; «тачка» = car; «крендель» = dude.\n"
                "4. Dialogue history is ONLY to understand intent or expand follow-ups "
                "(«более детально», «а теперь ночью»). NEVER copy prompt examples or answers "
                "from assistant messages into the result.\n"
                "5. Depict real-world scenes LITERALLY (real stairwell walls, real buildings, "
                "real objects) — do NOT turn objects into murals, paintings or abstract art "
                "unless the user explicitly asks for an art style.\n"
                "6. Reply with ONLY the English prompt: one coherent description, no "
                "explanations, no quotes, no lists. You are inside the image pipeline — "
                "never say you cannot draw, never ask to resend.\n"
                "7. The assistant IS the Telegram bot «ARMANI AI» (AI assistant: text, "
                "images, agent, web search). If the request is about a logo/avatar 'for "
                "you / the bot / yourself' — design it FOR ARMANI AI: the wordmark must "
                "read exactly 'ARMANI' or 'ARMANI AI', letter by letter. NEVER invent "
                "different brand names."
            ).strip(),
        )
        return out or prompt
    except Exception:
        return prompt


async def create_image(prompt: str, ref_image: bytes | None = None,
                       ref_url: str | None = None, tier: str = "flash") -> tuple[bytes, str]:
    """Generate an image with Nano Banana 3 first, legacy generators only as fallback.

    ``tier`` identifies Flash, Neon, Carbon or Agent at the call site. All four
    use the same existing CheapToken key and image model; it does not alter the
    fixed text routes. ``ref_image`` enables image editing, while ``ref_url`` is
    retained for the legacy Pollinations image-to-image fallback.
    """
    errors: list[str] = []

    # 1) Primary: CheapToken Nano Banana 3 (text-to-image and image editing).
    try:
        image = await _cheaptoken_image(
            prompt, ref_image=ref_image, ref_url=ref_url, tier=tier,
        )
        if image:
            return image, _image_model_label(config.CHEAPTOKEN_IMAGE_MODEL)
    except Exception as e:
        errors.append(f"CheapToken: {e}")
        logging.warning("CheapToken Nano Banana 3 упал (tier=%s): %s", tier, e)

    # 2) Legacy fallback: Cloudflare Workers AI — FLUX.2.
    if config.CF_READY:
        try:
            return await _cf_image(prompt, 1024, 1024, ref_image), "FLUX.2"
        except ProviderError as e:
            errors.append(f"CF: {e}")
            logging.warning("reserve image channel CF failed: %s", e)

    # 3) Legacy fallback: direct Alibaba qwen-image (text-to-image only).
    if ref_image is None:
        try:
            image = await _alibaba_image(prompt)
            if image:
                return image, "qwen-image"
        except ProviderError as e:
            errors.append(f"Alibaba: {e}")
            logging.warning("reserve image channel Alibaba failed: %s", e)

    # 4) Legacy free fallback: Pollinations Flux, preserving img2img when a
    #    public reference URL is available.
    if ref_url:
        logging.warning("image fallbacks %s → Pollinations img2img", errors or "none")
        image = await download_image(_pollinations_url(prompt, image_url=ref_url))
        return image, "Flux"
    logging.warning("image fallbacks %s → Pollinations t2i (no reference)", errors or "none")
    image = await download_image(_pollinations_url(prompt))
    return image, "Flux"


# ----------------------------------------------------------------------- видео

# ------------------------------------------------------------------ голос → текст (STT)

async def transcribe_voice(data: bytes, mime: str = "audio/ogg") -> str:
    """Распознавание речи: Groq whisper-large-v3 (бесплатный тариф). Возвращает текст."""
    if not config.GROQ_READY:
        raise ProviderNotConfigured()
    import io

    async with httpx.AsyncClient(timeout=90) as c:
        r = await c.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
            files={"file": ("voice.ogg", io.BytesIO(data), mime)},
            data={"model": "whisper-large-v3", "response_format": "json", "temperature": "0"},
        )
    if r.status_code != 200:
        raise ProviderError(f"STT HTTP {r.status_code}: {r.text[:150]}")
    return (r.json().get("text") or "").strip()

# ------------------------------------------------------------------ поиск в интернете

async def web_search(query: str) -> list[dict]:
    """Поиск через DuckDuckGo. Каскад: jina+lite -> jina+html -> прямой lite."""
    import re as _re
    import urllib.parse as _up

    q = _up.quote_plus(query[:400])
    results: list[dict] = []

    def _decode(redir: str) -> str:
        mm = _re.search(r"uddg=([^&)\s]+)", redir)
        return _up.unquote(mm.group(1)) if mm else ""

    def _parse_lite(md: str) -> list[dict]:
        out: list[dict] = []
        pat = _re.compile(
            r"\d+\.\[([^\]]+)\]\(https://duckduckgo\.com/l/\?uddg=([^)&\s]+)[^)]*\)\s*\n([^\n]*)",
            _re.S,
        )
        for m in pat.finditer(md):
            url = _up.unquote(m.group(2))
            if not url.startswith("http") or "duckduckgo" in url:
                continue
            snip = _re.sub(r"\*\*", "", m.group(3)).strip()
            out.append({"title": m.group(1).strip(), "url": url, "snippet": snip[:400]})
            if len(out) >= 8:
                break
        return out

    def _parse_html(md: str) -> list[dict]:
        out: list[dict] = []
        pat = _re.compile(
            r"##\s*\[([^\]]+)\]\((https://duckduckgo\.com/l/\?uddg=[^)\s]+)\)", _re.S
        )
        for m in pat.finditer(md):
            url = _decode(m.group(2))
            if not url.startswith("http") or "duckduckgo" in url:
                continue
            out.append({"title": m.group(1).strip(), "url": url, "snippet": ""})
            if len(out) >= 8:
                break
        return out

    async def _via_jina(target: str) -> str:
        for _attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                    r = await client.get(
                        f"https://r.jina.ai/{target}", headers={"User-Agent": _UA}
                    )
                if r.status_code == 200 and "Warning: Target URL returned error" not in r.text:
                    return r.text
                if r.status_code == 429:  # лимит прокси — короткая пауза и повтор
                    await asyncio.sleep(4)
                    continue
                break
            except Exception:
                break
        return ""

    # 1) jina + DDG lite (GET)
    md = await _via_jina(f"https://lite.duckduckgo.com/lite/?q={q}")
    if md:
        results = _parse_lite(md)

    # 2) jina + DDG html
    if not results:
        md = await _via_jina(f"https://html.duckduckgo.com/html/?q={q}")
        if md:
            results = _parse_html(md)

    # 3) прямой DDG lite POST
    if not results:
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                rr = await client.post(
                    "https://lite.duckduckgo.com/lite/",
                    data={"q": query[:400]},
                    headers={"User-Agent": _UA},
                )
            if rr.status_code == 200:
                html_doc = rr.text
                blocks = html_doc.split("result-link")
                for b in blocks[1:]:
                    m_url = _re.search(r'href="([^"]+)"', b)
                    m_title = _re.search(r">([^<]+)</a>", b)
                    if not (m_url and m_title):
                        continue
                    u = m_url.group(1)
                    if u.startswith("//duckduckgo.com/l/"):
                        u = _decode(u.replace("&amp;", "&"))
                    title = _re.sub(r"<[^>]+>", "", m_title.group(1)).strip()
                    if u.startswith("http") and title:
                        results.append({"title": title, "url": u, "snippet": ""})
                    if len(results) >= 8:
                        break
        except Exception:
            pass

    def _parse_md_links(md: str, limit: int = 8) -> list[dict]:
        """Общий парсер markdown-ссылок из поисковых страниц (Bing/Brave/Marginalia)."""
        out: list[dict] = []
        for m in _re.finditer(r"\[(\d+\.)?\[?([^\]\n]{6,90})\]?\]\((https?://[^)\s]+)\)", md):
            title, url = m.group(2).strip(), m.group(3)
            host = _up.urlparse(url).netloc.lower()
            if any(x in host for x in ("duckduckgo", "bing.com", "brave.com", "ecosia", "yandex",
                                       "google.", "mojeek", "marginalia", "startpage", "qwant",
                                       "microsoft", "msn.com", "live.com", "edge", "windows",
                                       "go.redirectingat", "out.reddit", "marginaliasearch")):
                # bing-редиректы: /ck/a?...&u=a1<base64>
                mm = _re.search(r"u=a1([A-Za-z0-9_\\-]{20,})", url)
                if mm and "bing.com" in host:
                    import base64 as _b64

                    try:
                        url = _b64.urlsafe_b64decode(mm.group(1) + "=" * (-len(mm.group(1)) % 4)).decode(errors="replace")
                        host = _up.urlparse(url).netloc.lower()
                    except Exception:
                        continue
                else:
                    continue
            if not url.startswith("http") or host in ("search.marginalia.nu", "www.bing.com", "search.brave.com"):
                continue
            tl = title.lower().strip("•. ")
            _junk = ("подробнее", "see more", "читать далее", "next page", "следующая",
                     "конфиденциальность", "условия", "privacy", "terms", "политика",
                     "cookie", "куки", "помощь", "справка", "feedback", "обратная связь",
                     "settings", "настройки", "about", "о нас", "learn more", "why am i")
            if len(tl) < 15 or tl in _junk or any(j in tl for j in _junk) or tl.startswith("http"):
                continue
            out.append({"title": _re.sub(r"\*\*", "", title), "url": url, "snippet": ""})
            if len(out) >= limit:
                break
        return out

    # 4-5) Википедия и Google News RSS (стабильны) — сразу, для оценки «лимит или пустота»
    wiki_res: list[dict] = []
    gnews_res: list[dict] = []
    bnews_res: list[dict] = []
    try:
        wiki_res = await _wiki_search(query)
    except Exception:
        pass
    if not results:
        try:
            gnews_res = await _news_search(query)
        except Exception:
            pass
        if not gnews_res:
            try:
                bnews_res = await _bing_news_search(query)
            except Exception:
                pass

    # 4) Википедия и 5) Google News отработали выше; шумные движки
    # (Bing/Brave/Mojeek/Marginalia из облака) убраны — мусор хуже честной пустоты.


    if not results and (wiki_res or gnews_res or bnews_res):
        # лимиты DDG (другие каналы живы) — короткая последняя попытка
        await asyncio.sleep(15)
        md = await _via_jina(f"https://lite.duckduckgo.com/lite/?q={q}&kl=ru-ru")
        if md:
            results = _parse_lite(md)

    if not results:
        results = (gnews_res or bnews_res or wiki_res or [])
    if not results:
        raise ProviderError(
            i18n.t("provider.search_limited")
        )
    return results


_WIKI_STOPWORDS = {
    "все", "про", "хочу", "узнать", "какой", "какая", "что", "где", "когда",
    "почему", "зачем", "как", "это", "и", "в", "на", "с", "о", "об", "по",
    "для", "мне", "меня", "расскажи", "дай", "самое", "главное", "кратко",
}


def _wiki_query(query: str) -> str:
    """Запрос без стоп-слов: «все про роналду хочу узнать» → «криштиану роналду»."""
    import re as _re

    words = [
        w for w in _re.findall(r"[а-яёa-z0-9-]+", query.lower())
        if w not in _WIKI_STOPWORDS and len(w) > 2
    ]
    return " ".join(words[:5]) or query[:100]


_search_cache: dict[str, tuple[float, list[dict]]] = {}


async def _via_jina(target: str, timeout: int = 30) -> str:
    """Чтение страницы через r.jina.ai (модульный вариант — доступен везде)."""
    for _attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                r = await client.get(
                    f"https://r.jina.ai/{target}", headers={"User-Agent": _UA}
                )
            if r.status_code == 200 and "Warning: Target URL returned error" not in r.text:
                return r.text
            if r.status_code == 429:
                await asyncio.sleep(4)
                continue
            break
        except Exception:
            break
    return ""


async def _fetch_page_md(url: str, timeout: int = 55) -> str:
    """Страница через jina-рендер (JS включён). Возвращает markdown или ''. """
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            r = await client.get(f"https://r.jina.ai/{url}", headers={"User-Agent": _UA})
        if r.status_code == 200 and "Warning: Target URL returned error" not in r.text:
            return r.text
    except Exception:
        pass
    return ""


async def _bing_news_search(query: str) -> list[dict]:
    """Bing News RSS — стабилен, второй новостной канал."""
    import re as _re
    import urllib.parse as _up

    q = _up.quote(query[:300])
    url = f"https://www.bing.com/news/search?q={q}&format=RSS"
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        r = await client.get(url, headers={"User-Agent": _UA})
    if r.status_code != 200:
        return []
    out: list[dict] = []
    for item in r.text.split("<item>")[1:8]:
        m_t = _re.search(r"<title>(.*?)</title>", item, _re.S)
        m_l = _re.search(r"<link>(.*?)</link>", item, _re.S)
        m_d = _re.search(r"<description>(.*?)</description>", item, _re.S)
        if not (m_t and m_l):
            continue
        snip = _re.sub(r"<[^>]+>", "", m_d.group(1)).strip()[:300] if m_d else ""
        out.append({"title": m_t.group(1).strip(), "url": m_l.group(1).strip(), "snippet": snip})
    return out


def _strip_html(raw: str) -> str:
    """HTML → читаемый текст (грубая, но надёжная чистка)."""
    import re as _re
    import html as _html

    raw = _re.sub(r"<(script|style|nav|footer|header|aside|noscript|form)[^>]*>.*?</\1>", " ", raw, flags=_re.S | _re.I)
    raw = _re.sub(r"<[^>]+>", " ", raw)
    raw = _html.unescape(raw)
    raw = _re.sub(r"\{[^{}]{0,400}\}", " ", raw)          # JS-блоки
    raw = _re.sub(r"[a-z-]+=\"[^\"]{0,120}\"", " ", raw)   # атрибутная каша
    raw = _re.sub(r"(\w+)\(\s*err\s*\)", " ", raw)          # колбэки
    return _re.sub(r"\s{2,}", " ", raw).strip()


def _keyword_window(text: str, keywords: list[str], limit: int = 1500) -> str:
    """Кусок текста вокруг ключевых слов запроса (как Перплексити выжимает)."""
    import re as _re

    text = _re.sub(r"\[(!?\[[^\]]*\])?([^\]]*)\]\([^)\s]*\)", r"\2", text)  # md-ссылки → текст
    text = _re.sub(r"!\[[^\]]*\]\([^)\s]*\)", " ", text)
    # отрезаем шапку сайта (меню/подписки) — тело статьи дальше
    for marker in ("Click for next article", "Skip to main content", "Skip to content"):
        i = text.find(marker)
        if 0 <= i < 4500:
            text = text[i + len(marker):]
            break
    paras = [pp.strip() for pp in _re.split(r"(?<=[.!?])\s+", text) if len(pp.strip()) > 60]
    if not paras:
        return text[:limit]

    boiler = ("skip to main content", "join our community", "subscribe", "newsletter",
              "log in", "sign up", "read more", "share this", "advertisement", "cookie")
    def score(pp: str) -> int:
        low = pp.lower()
        if low.count("=") > 2 or "{" in pp or "}" in pp:
            return -1  # JS-мусор
        if any(b in low for b in boiler) and sum(1 for k in keywords if k in low) < 2:
            return -1
        return sum(3 for k in keywords if k and k in low)

    best = sorted(paras, key=score, reverse=True)[:5]
    picked = " ".join(best)[:limit]
    return picked


async def web_research(query: str, max_sources: int = 5) -> str:
    """Перплексити-флоу: 4 канала поиска → чтение топ-источников → заметка с цитатами.

    Возвращает текст вида "[1] Заголовок — URL\nвыжимка..." для синтеза агентом.
    """
    import time as _t
    import urllib.parse as _up

    key = i18n.current_language() + "\0" + query.lower().strip()[:200]
    now = _t.monotonic()
    if key in _search_cache and now - _search_cache[key][0] < 600:
        cached = _search_cache[key][1]
        if cached:
            return cached

    # 1) МУЛЬТИКАНАЛЬНЫЙ ПОИСК одновременно: DDG + Википедия + Google News + Bing News
    async def _safe(coro):
        try:
            return await coro
        except Exception:
            return []

    ddg, wiki, gnews, bnews = await asyncio.gather(
        _safe(web_search(query)),
        _safe(_wiki_search(query)),
        _safe(_news_search(query)),
        _safe(_bing_news_search(query)),
    )
    if not bnews:
        # Bing News капризен к длинным запросам — ретрай первыми 4 словами
        short = " ".join(query.split()[:4])
        if short and short.lower() != query.lower().strip():
            bnews = await _safe(_bing_news_search(short))
    # если DDG пуст — одна быстрая проверка html-версии (без длинных пауз)
    if not ddg:
        import urllib.parse as _upp

        try:
            md = await _via_jina(
                "https://html.duckduckgo.com/html/?q="
                + _upp.quote_plus(query[:300])
            )
            if md and "Markdown Content" in md:
                import re as _r2

                for m in _r2.finditer(r"\[([^\]]{6,90})\]\(https://duckduckgo\.com/l/\?uddg=([^)&\s]+)", md):
                    import urllib.parse as _up2

                    ddg = [{"title": m.group(1), "url": _up2.unquote(m.group(2)), "snippet": ""}]
                    break
        except Exception:
            pass

    # 2) Слияние + разнообразие доменов
    all_r = (ddg or []) + (bnews or []) + (gnews or []) + (wiki or [])
    real: list[dict] = []
    wrappers: list[dict] = []
    seen_urls: set[str] = set()
    seen_hosts: set[str] = set()
    wiki_used = 0
    for r in all_r:
        u = (r.get("url") or "").strip()
        if not u.startswith("http") or u in seen_urls:
            continue
        host = _up.urlparse(u).netloc.lower()
        if not host:
            continue
        if any(x in host for x in ("duckduckgo.com", "searx", "jina.ai", "marginalia", "t.co",
                                    "apiclick.aspx")):
            continue
        r = dict(r)
        r["host"] = host
        if "news.google" in host:
            wrappers.append(r)  # обёртки — в конец (не всегда раскрываются)
            continue
        if "wikipedia.org" in host:
            if wiki_used >= 1:
                continue
            wiki_used += 1
        if host in seen_hosts and len(real) >= 3:
            continue
        seen_urls.add(u)
        seen_hosts.add(host)
        real.append(r)
        if len(real) >= max_sources:
            break
    sources = real + wrappers[: (3 if not real else 1)]
    if not sources:
        _search_cache[key] = (now, "")
        return i18n.t("provider.no_sources")

    # 3) ЧТЕНИЕ топ-источников одновременно (наша суперсила)
    keywords = [w.lower() for w in _up.unquote(query).split() if len(w) > 3][:8]

    async def _read(src: dict) -> str:
        url = src["url"]
        text = ""
        title = src.get("title", "")[:110]
        host = _up.urlparse(url).netloc.lower()
        # новостные обёртки → раскрываем до конечной статьи
        if "news.google" in host:
            md = await _fetch_page_md(url)
            if md and "Markdown Content" in md:
                text = md.split("Markdown Content:", 1)[1].strip()
                m_src = _re.search(r"URL Source:\s*(\S+)", md)
                if m_src:
                    url = m_src.group(1)
        elif "bing.com" in host:
            # apiclick содержит настоящий URL в параметре url=
            import html as _html

            try:
                m_u = _re.search(r"[?&]url=([^&\s]+)", _html.unescape(url))
                if m_u:
                    url = _up.unquote(m_u.group(1))
            except Exception:
                pass
        if len(text) < 300:
            try:
                async with httpx.AsyncClient(timeout=18, follow_redirects=True) as client:
                    rr = await client.get(url, headers={"User-Agent": _UA})
                ct = rr.headers.get("content-type", "")
                if rr.status_code == 200 and "html" in ct:
                    text = _strip_html(rr.text)
                elif rr.status_code == 200 and ("json" in ct or "text/plain" in ct or "xml" in ct):
                    text = rr.text[:4000]
            except Exception:
                text = ""
        if len(text) < 300:
            md = await _fetch_page_md(url)
            if md and "Markdown Content" in md:
                text = md.split("Markdown Content:", 1)[1].strip()
        frag = _keyword_window(text, keywords) if text else (src.get("snippet") or "")
        _bot_marks = ("checking your connection", "reference id", "just a quick check",
                      "enable javascript", "are you a human", "verify you are",
                      "нажмите и удерживайте", "подтвердите, что запросы отправляли вы")
        if any(m in frag.lower()[:400] for m in _bot_marks):
            frag = ""
        tag = "✓" if len(frag) > 150 else "△"
        return f"[{tag}] {title}\nURL: {url}\n" + i18n.t("provider.fragment") + ": " + (frag[:1200] or i18n.t("provider.page_no_text"))

    notes = list(await asyncio.gather(*[_read(s) for s in sources[:max_sources]]))
    verified = [n for n in notes if n.startswith("[✓]")]
    if len(verified) >= 2:
        notes = verified  # только реально прочитанные статьи
    result = "\n\n".join(notes)
    _search_cache[key] = (_t.monotonic(), result)
    return result


async def _wiki_search(query: str) -> list[dict]:
    """Резерв 1: ru.wikipedia.org API — надёжен и без анти-бота."""
    import urllib.parse as _up

    cleaned = _wiki_query(query)
    for attempt, q_raw in enumerate((cleaned, query[:100])):
        q = _up.quote(q_raw)
        url = (
            "https://ru.wikipedia.org/w/api.php?action=query&generator=search"
            f"&gsrsearch={q}&gsrlimit=4&prop=extracts%7Cinfo&inprop=url"
            "&exintro=1&explaintext=1&exlimit=4&format=json"
        )
        async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
            r = await client.get(url, headers={"User-Agent": _UA})
            if r.status_code == 429:  # всплеск лимита — пауза и повтор
                await asyncio.sleep(3)
                r = await client.get(url, headers={"User-Agent": _UA})
        if r.status_code != 200:
            continue
        out: list[dict] = []
        data = r.json()
        for page in (data.get("query") or {}).get("pages", {}).values():
            title = page.get("title", "")
            extract = (page.get("extract") or "")[:500]
            link = page.get("fullurl") or f"https://ru.wikipedia.org/wiki/{_up.quote(title)}"
            if title:
                out.append({"title": f"{title} " + i18n.t("provider.wikipedia_suffix"), "url": link, "snippet": extract})
        if out:
            return out
    return []


async def _news_search(query: str) -> list[dict]:
    """Резерв 2: Google News RSS — стабилен, без анти-бота."""
    import re as _re
    import urllib.parse as _up

    q = _up.quote(query[:300])
    url = f"https://news.google.com/rss/search?q={q}&hl=ru&gl=RU&ceid=RU:ru"
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        r = await client.get(url, headers={"User-Agent": _UA})
    if r.status_code != 200:
        return []
    out: list[dict] = []
    for item in r.text.split("<item>")[1:7]:
        m_t = _re.search(r"<title>(.*?)</title>", item, _re.S)
        m_l = _re.search(r"<link>(.*?)</link>", item, _re.S)
        m_d = _re.search(r"<description>(.*?)</description>", item, _re.S)
        if not (m_t and m_l):
            continue
        snip = _re.sub(r"<[^>]+>", "", m_d.group(1)).strip()[:300] if m_d else ""
        out.append({
            "title": m_t.group(1).strip(),
            "url": m_l.group(1).strip(),
            "snippet": snip,
        })
    return out


async def _fetch_page_text(url: str, limit: int = 2800) -> str:
    """Скачивает страницу и вырезает видимый текст; резерв — r.jina.ai."""
    import re as _re

    async def _via_jina(u: str) -> str:
        try:
            async with httpx.AsyncClient(timeout=45, follow_redirects=True) as client:
                r = await client.get(f"https://r.jina.ai/{u}", headers={"User-Agent": _UA})
            if r.status_code == 200:
                t = _re.sub(r"\s+", " ", r.text).strip()
                # отрезаем служебные шапки ридера
                t = _re.sub(r"^(Title|URL Source|Markdown Content):.*?(?=\w)", "", t, count=3)
                return t[:limit]
        except Exception:
            pass
        return ""

    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
            r = await client.get(url, headers={"User-Agent": _UA})
        if r.status_code == 200:
            t = r.text
            t = _re.sub(r"(?is)<(script|style|noscript|header|footer|nav)[^>]*>.*?</\1>", " ", t)
            t = _re.sub(r"(?s)<[^>]+>", " ", t)
            t = _html.unescape(_re.sub(r"\s+", " ", t)).strip()
            if len(t) >= 400:
                return t[:limit]
        # страница пустая/JS-тяжёлая — читаем через ридер
        return await _via_jina(url)
    except Exception:
        return await _via_jina(url)


async def search_answer(query: str, memory: str = "", tier: str = "flash") -> tuple[str, list[dict]]:
    """Собирает информацию из интернета и выдаёт структурированный ответ со источниками.

    Возвращает (ответ, использованные_источники).
    """
    if not provider_chain(tier):
        raise ProviderNotConfigured()

    results = await web_search(query)

    # Тексты страниц: приоритет официальным доменам (.gov, .edu, docs., wiki, офиц. сайты)
    def _officiality(u: str) -> int:
        low = u.lower()
        if any(d in low for d in (".gov", ".edu", "docs.", "developer.", "wiki", "official")):
            return 0
        if any(d in low for d in (".org", ".ru", ".com")):
            return 1
        return 2

    pages: list[str] = []
    used: list[dict] = []
    for item in sorted(results, key=lambda x: _officiality(x["url"]))[:4]:
        txt = await _fetch_page_text(item["url"])
        if len(txt) > 400:
            pages.append(
                f"{i18n.t('provider.source', index=len(used) + 1)} {item['title']}\nURL: {item['url']}\n"
                f"{i18n.t('provider.content')}: {txt}"
            )
            used.append(item)
    if not pages:
        pages = [
            f"{i18n.t('provider.source', index=i + 1)} {r['title']}\nURL: {r['url']}\n"
            f"{i18n.t('provider.content')}: {r['snippet']}"
            for i, r in enumerate(results[:4])
        ]
        used = results[:4]

    src_block = "\n\n".join(pages)
    instr = i18n.t("provider.research_prompt", query=query, sources=src_block[:9000])
    answer = await chat(instr, mode="text", memory=memory, history=None, tier=tier)
    return answer, used
