#!/usr/bin/env python3
"""Регрессионные тесты ARMANI AI: каждый починенный баг — навсегда тест.
Запуск ПЕРЕД каждым деплоем: python3 tests_regressions.py (exit 1 = деплой запрещён).
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

FAILS: list[tuple[str, str]] = []


def check(name: str, fn):
    try:
        fn()
        print("✓", name)
    except Exception as e:  # noqa: BLE001
        print("✕", name, "—", str(e)[:120])
        FAILS.append((name, str(e)))


# ---------------------------------------------------------------- импорты
import handlers  # noqa: E402
import photos  # noqa: E402
import sanitizer as S  # noqa: E402
import webapp  # noqa: E402
from providers import qwen  # noqa: E402

UID = 5714426352  # песочница; прод-БД не трогаем


# ------------------------------------------------------------- 1. дроби
def frac_tg_symbolic():
    out = handlers._md_to_html("S = \\frac{a \\times h}{2} = \\frac{6 \\times 4}{2} = 12")
    assert "<pre>" not in out, "дробь уехала в <pre>-блок (баг «</>»)"
    assert "\\" not in out, f"сырой LaTeX в ответе: {out}"
    assert "(a × h)⁄2" in out and "(6 × 4)⁄2" in out, out


def frac_tg_vulgar():
    out = handlers._md_to_html("\\frac{1}{2}, \\frac{3}{4}, \\frac{12}{5}, \\frac{1}{3}")
    for f in ("½", "¾", "⅓"):
        assert f in out, f"{f} потерялась: {out}"
    assert "¹²⁄₅" in out, out


def frac_tg_latin():
    out = handlers._md_to_html("S = \\frac{1}{2} a b \\sin \\gamma")
    assert "sin γ" in out and "\\sin" not in out and "\\gamma" not in out, out


def frac_web_still_stacked():
    tokens = S.fractions_stash("x = \\frac{1}{2} y", "web")[1]
    assert any("class='frac'" in t for t in tokens), "в мини-апе пропала дробь-этажерка"


def bare_latex_commands():
    out = S._math_to_unicode("\\sin γ ≤ 1 и \\left( x \\right)")
    assert "sin" in out and "\\sin" not in out and "\\left" not in out and "\\right" not in out, out


# ------------------------------------------------------------- 2. код не портится
def code_fence_untouched():
    part = handlers.split_llm_answer("Смотри:\n```py\nx=\\frac{1}{2} \\sin y\n```\nи \\frac{3}{4} тут")[0]
    assert "x=\\frac{1}{2} \\sin y" in part, "код-блок испорчен math-конвейером"
    assert "¾" in part, "текст вокруг кода должен конвертиться"


def code_inline_untouched():
    part = handlers.split_llm_answer("инлайн `echo \\n hi` и \\frac{5}{8}")[0]
    assert "<code>echo \\n hi</code>" in part, "инлайн-код испорчен"
    assert "⅝" in part, part


# ------------------------------------------------------------- 3. интенты
def image_intent():
    assert handlers._IMAGE_INTENT_RE.search("нарисуй кота"), "«нарисуй кота» не распознан (старый баг v1)"
    assert not handlers._IMAGE_INTENT_RE.search("как нарисовать кота"), "«как нарисовать» — НЕ интент"
    assert handlers._IMAGE_INTENT_RE.search("сделай картинку заката")


def image_intent_multiline():
    msg = ("Сделай лого для тебя интересное сгенерируй\n"
           "Со своим логотипом и со своим назначением\n"
           "Только сделай готову аву для тебя бота")
    assert handlers._IMAGE_INTENT_RE.search(msg), \
        "многострочный запрос про лого/аву не распознан (баг-карусель 24.12)"


def bot_identity_in_image_pipeline():
    assert handlers._SELF_REF_RE.search("готову аву для тебя бота"), \
        "«ава для тебя бота» не распознана как самореференс (баг NEXIS 24.12)"
    assert not handlers._SELF_REF_RE.search("сделай логотип кофейни"), "ложный самореференс"
    assert asyncio.run(handlers._bot_avatar_bytes(None)) is None, "хелпер аватара падает без бота"
    src = open("providers/qwen.py", encoding="utf-8").read()
    assert "ARMANI AI" in src and "NEVER invent" in src, "личность бота потеряна в режиссёре"
    assert "ref_note" in src and "ref_image=ref" in open("handlers.py", encoding="utf-8").read(), \
        "референс-аватар отключился"


def prompt_rule8_honest():
    src = open("providers/qwen.py", encoding="utf-8").read()
    assert "переключился в режим" not in src, \
        "фейковое «я переключился» вернулось в промпт — модель не умеет переключать режимы"
    assert "НЕ утверждай" in src, "честная оговорка правила 8 потеряна"


def search_intent():
    yes = [
        "ну вообще размер по объему по размеру сама большая шина которую можно заказать на вб посмотри",
        "посмотри на вб", "глянь на озоне цены", "проверь в интернете", "узнай на авито",
        "что можно заказать на wildberries", "погугли погоду", "последние новости про спорт",
        "сколько стоит айфон",
    ]
    no = ["посмотри какой красивый закат", "напиши стих", "как нарисовать кота", "привет"]
    for t in yes:
        assert handlers._SEARCH_INTENT_RE.search(t), f"поиск не сработал: {t!r} (баг 23.12 с «посмотри на вб»)"
    for t in no:
        assert not handlers._SEARCH_INTENT_RE.search(t), f"ложный интент поиска: {t!r}"


# ------------------------------------------------------------- 4. vision не висит
def pool_full_cascade():
    """Текущий cheapdev отдаёт только qwen4-max: старые qwen3.8-* ID дали 404.
    Neon и Carbon используют работающую платную модель; flash по-прежнему только gemini.
    """
    current = "qwen4-max"
    n = [(r[3], r[2]) for r in qwen.provider_chain("neon")]
    assert n == [("cheapdev", current)], f"neon: ожидалась текущая платная qwen4-max: {n}"
    c = [(r[3], r[2]) for r in qwen.provider_chain("carbon")]
    assert c == [("cheapdev", current)], f"carbon: удалённый qwen3.8-max не должен быть в пуле: {c}"
    f = [(r[3], r[2]) for r in qwen.provider_chain("flash")]
    assert f == [("gemini", "gemini-flash-lite-latest")], f"flash: только gemini: {f}"
    for tier in ("flash", "neon", "carbon"):
        for route in qwen.provider_chain(tier):
            assert "qwen3.8" not in route[2], f"старый ID модели остался в {tier}: {route}"


def model_menu_labels_and_shape():
    kb = handlers.models_keyboard("flash")
    labels = [
        button.text.removeprefix("✓ ")
        for row in kb.inline_keyboard for button in row
    ]
    assert "Flash ⚡ — ×1" in labels, labels
    assert "Neon 🌟" in labels, labels
    assert "Carbon 🔒" in labels, labels
    assert not any("×2" in label or "×9" in label for label in labels), labels
    menu = handlers.main_menu()
    assert all(len(row) == 1 for row in menu.inline_keyboard), "кнопки снова стали узкими/квадратными"
    assert any(button.text == "🎨 Картинка" for row in menu.inline_keyboard for button in row)


def carbon_password_flow():
    """Carbon не меняется без правильного пароля; правильный код открывает только его."""
    from types import SimpleNamespace

    old_password = handlers.config.CARBON_PASSWORD
    old_set_model = handlers.db.set_model
    handlers.config.CARBON_PASSWORD = "test-password"
    calls = []
    handlers.db.set_model = lambda uid, tier: calls.append((uid, tier))

    class FakeState:
        def __init__(self):
            self.current = None

        async def clear(self):
            self.current = None

        async def set_state(self, value):
            self.current = value

    class FakeMessage:
        def __init__(self, text=""):
            self.text = text
            self.from_user = SimpleNamespace(id=UID)
            self.answers = []
            self.edits = []
            self.deleted = False

        async def edit_text(self, text, reply_markup=None):
            self.edits.append((text, reply_markup))

        async def answer(self, text, reply_markup=None):
            self.answers.append((text, reply_markup))
            return self

        async def delete(self):
            self.deleted = True

    class FakeCallback:
        def __init__(self):
            self.data = "setmodel:carbon"
            self.from_user = SimpleNamespace(id=UID)
            self.message = FakeMessage()
            self.answers = []

        async def answer(self, text=None, show_alert=False):
            self.answers.append((text, show_alert))

    async def scenario():
        state = FakeState()
        callback = FakeCallback()
        await handlers.cb_setmodel(callback, state)
        assert state.current == handlers.CarbonPassword.code, "Carbon не запросил пароль"
        wrong = FakeMessage("wrong")
        await handlers.on_carbon_password(wrong, state)
        assert not calls, "неверный пароль изменил модель"
        assert state.current == handlers.CarbonPassword.code, "после ошибки ввод не сохранился"
        right = FakeMessage("test-password")
        await handlers.on_carbon_password(right, state)
        assert calls == [(UID, "carbon")], calls
        assert state.current is None, "после успеха FSM не очищен"
        assert right.deleted, "сообщение с паролем не удалено там, где Telegram это разрешил"
        assert "test-password" not in right.answers[-1][0], "пароль попал в ответ бота"

        class FailingDeleteMessage(FakeMessage):
            async def delete(self):
                raise RuntimeError("Telegram forbids deletion")

        await state.set_state(handlers.CarbonPassword.code)
        failing = FailingDeleteMessage("test-password")
        await handlers.on_carbon_password(failing, state)
        assert len(calls) == 2, "запрет удаления сообщения сломал успешный вход"
        assert failing.answers, "после запрета удаления не отправлено подтверждение"

    try:
        asyncio.run(scenario())
    finally:
        handlers.config.CARBON_PASSWORD = old_password
        handlers.db.set_model = old_set_model


def chat_empty_answer_failover():
    """Пустой ответ = провал → следующая нода без кулдауна.
    Цепочка подменяется fake-нодами: у текущего cheapdev осталась одна модель.
    """
    orig_post, orig_healthy = qwen._post_chat, qwen.healthy_chain
    calls: list = []
    fake_chain = [
        ("https://one.invalid", "k1", "first-model", "cheapdev"),
        ("https://two.invalid", "k2", "second-model", "cheapdev"),
    ]

    async def fake_post(base, key, payload, timeout=240, retries=1):
        calls.append(payload["model"])
        if len(calls) == 1:
            return {"choices": [{"message": {"content": ""}}]}
        return {"choices": [{"message": {"content": "окей от второго"}}]}

    qwen._post_chat = fake_post
    qwen.healthy_chain = lambda tier: fake_chain
    qwen._PROV_COOLDOWN.clear()
    try:
        out = asyncio.run(qwen.chat("тест", tier="carbon"))
    finally:
        qwen._post_chat = orig_post
        qwen.healthy_chain = orig_healthy
        qwen._PROV_COOLDOWN.clear()
    assert out == "окей от второго", f"фейовер на пустом ответе сломан: {out!r}"
    assert calls == ["first-model", "second-model"], calls
    assert qwen._PROV_COOLDOWN.get("cheapdev", 0) == 0, "пустой ответ не должен вешать кулдаун"


def vision_blind_failover():
    assert qwen._vision_blind("Я не вижу содержимое фото — доступен только его идентификатор."), \
        "детектор слепых ответов потерян (баг-отписка 24.12)"
    assert qwen._vision_blind("I'm a text-based assistant and can't view images.")
    assert qwen._vision_blind("")
    assert not qwen._vision_blind("На фото тетрадь с заданиями по химии.")
    assert not qwen._vision_blind("На фото не вижу формулы — страница обрезана."), \
        "детектор глотает легитимный анализ"

    orig_v, orig_c = qwen._vision, qwen._vision_chain
    async def fake_v(route, instruction, image_bytes, memory="", history=None,
                     system_override=None, timeout=60):
        if route[2] == "blind":
            return "Я не вижу содержимое фото — доступен только его идентификатор."
        return "На фото тетрадь по химии."
    qwen._vision = fake_v
    qwen._vision_chain = lambda tier: [("b1", "k", "blind", "gemini"), ("b2", "k", "good", "cheapdev")]
    try:
        out = asyncio.run(qwen._vision_pool(b"x" * 50, "опиши", deadline_s=30, pause_s=0))
    finally:
        qwen._vision, qwen._vision_chain = orig_v, orig_c
    assert out.startswith("На фото тетрадь"), "фейовер после слепого ответа сломан"


def vision_limits():
    src = open("providers/qwen.py", encoding="utf-8").read()
    assert "timeout: int = 240, retries: int = 1" in src, "_post_chat потерял дефолты"
    assert "timeout=timeout, retries=0" in src, "vision должен быть без ретраев"
    assert "max(15, min(60, left / max(1, routes_left)))" in src, \
        "таймаут vision должен ДЕЛИТЬСЯ между маршрутами (инцидент: зависание съело бюджет хвоста)"
    assert "min_left = max(20, deadline_s // 4)" in src, "потран порог второго прохода"
    assert "await asyncio.sleep(pause_s)" in src, "потеряна пауза между проходами vision"
    assert '"image/png" if im_bytes[:8]' in src, "MIME должен определяться по сигнатуре байтов"


def vision_two_pass():
    """Инцидент 14:38 (все маршруты разом упали) теперь лечится ВНУТРИ пула:
    1-й проход все упали (429/таймаут) → пауза → 2-й проход успешен."""
    orig_v, orig_c, orig_sh = qwen._vision, qwen._vision_chain, qwen._shrink_for_vision
    calls: list = []

    async def fake_v(route, instruction, image_bytes, memory="", history=None,
                     system_override=None, timeout=60):
        calls.append(route[2])
        if len(calls) <= 4:  # первый проход весь + 1-й маршрут 2-го прохода падают
            raise qwen.ProviderError("HTTP 429: квота")
        return "На фото тетрадь по химии."

    qwen._vision = fake_v
    qwen._vision_chain = lambda tier: [("b", "k", "m1", "gemini"), ("b", "k", "m2", "gemini"),
                                       ("b", "k", "m3", "cheapdev")]
    qwen._shrink_for_vision = lambda data: data
    try:
        out = asyncio.run(qwen._vision_pool(b"x" * 50, "опиши", deadline_s=60, pause_s=0))
    finally:
        qwen._vision, qwen._vision_chain, qwen._shrink_for_vision = orig_v, orig_c, orig_sh
    assert out == "На фото тетрадь по химии.", "второй проход не сработал"
    assert calls == ["m1", "m2", "m3", "m1", "m2"], f"2-й проход должен идти по цепочке: {calls}"


def vision_shrink():
    """Сжатие: большое фото уменьшается ≤1280px и легче; уже сжатое не перекодируется."""
    import io
    from PIL import Image

    big = Image.new("RGB", (2400, 1800), (200, 180, 160))
    buf = io.BytesIO()
    big.save(buf, "JPEG", quality=95)
    src = buf.getvalue()
    out = qwen._shrink_for_vision(src)
    im = Image.open(io.BytesIO(out))
    assert max(im.size) <= 1280, f"размер не ужат: {im.size}"
    assert len(out) < len(src), "сжатие не уменьшило объём"
    assert qwen._shrink_for_vision(out) == out, "маленький JPEG перекодируется повторно"
    assert qwen._shrink_for_vision(b"") == b"", "пустые байты ломают shrink"
    assert qwen._shrink_for_vision(b"not an image at all") == b"not an image at all", \
        "битые байты должны проходить насквозь"


def sanitizer_latex_leaks():
    r"""Баг 25.12 (скрин IMG_2513): chemistry-ответ у юзеру ушёл с «text{NH}_4text{NO}_3»,
    «100\%» и «^{28}⁄_{80}»."""
    from sanitizer import _math_to_unicode

    out = _math_to_unicode("Формула: M(\\text{NH}_4\\text{NO}_3) = 14 + 4×1 + 14 + 3×16 = 80 г/моль.")
    assert "NH₄NO₃" in out, f"индексы потеряны: {out!r}"
    assert "text{" not in out and "{" not in out, f"\text не развёрнут: {out!r}"
    out2 = _math_to_unicode("Массовая доля: ^{28}⁄_{80} × 100\\% = 35\\%.")
    assert "²⁸⁄₈₀" in out2, f"дробь с ^{{}}/_{{}} не сконверчена: {out2!r}"
    assert "100%" in out2 and "35%" in out2 and "\\" not in out2, r"\% не убран: " + repr(out2)
    out3 = _math_to_unicode("• \\ce{Cu^{2+}} + 2e^- → Cu (восстановитель)")
    assert "Cu²⁺" in out3 and "ce{" not in out3, r"\ce с вложенными скобками: " + repr(out3)


def chat_stream_cascade():
    """Стриминг Neon использует актуальный ID и отдаёт дельты в on_chunk."""
    orig = qwen._post_chat_stream
    calls: list = []

    async def fake_stream(base, key, payload, timeout=240):
        calls.append(payload["model"])
        for w in ("Привет", ", мир"):
            yield w

    qwen._post_chat_stream = fake_stream
    qwen._PROV_COOLDOWN.clear()
    chunks: list = []
    try:
        out = asyncio.run(qwen.chat_stream("тест", tier="neon", on_chunk=lambda acc: chunks.append(acc)))
    finally:
        qwen._post_chat_stream = orig
        qwen._PROV_COOLDOWN.clear()
    assert out == "Привет, мир", f"итоговый текст стрима: {out!r}"
    assert chunks == ["Привет", "Привет, мир"], f"on_chunk не получил дельты: {chunks}"
    assert calls == ["qwen4-max"], f"Neon снова запросил удалённую модель: {calls}"


def chat_stream_midstream_fail():
    """Обрыв СЕРЕДИНЫ стрима (частичный текст уже у юзера) = провал всего запроса,
    а не тихое продолжение: вызов обязан перегенерировать ответ целиком."""
    orig = qwen._post_chat_stream

    async def fake_stream(base, key, payload, timeout=240):
        yield "часть1 "
        raise qwen.ProviderError("соединение оборвалось")

    qwen._post_chat_stream = fake_stream
    qwen._PROV_COOLDOWN.clear()
    try:
        asyncio.run(qwen.chat_stream("тест", tier="neon"))
        raise AssertionError("ожид ProviderError при обрыве середины стрима")
    except qwen.ProviderError:
        pass
    finally:
        qwen._post_chat_stream = orig
        qwen._PROV_COOLDOWN.clear()


def photo_solve_intent_re():
    """Подписи-«решить» идут через двухступенчатый конвейер; обычные фото — нет."""
    for q in ("Реши быстро и правильно", "вычисли массовую долю азота", "задание 5",
              "расставь коэффициенты", "№ 3 и 7", "помоги с задачей", "сколько грамм селитры"):
        assert qwen._SOLVE_INTENT_RE.search(q.lower()), f"интент не распознан: {q}"
    for q in ("что на фото?", "опиши изображение", "кто это?", "какое растение?"):
        assert not qwen._SOLVE_INTENT_RE.search(q.lower()), f"ложный интент: {q}"


def photo_solve_two_stage():
    """«Реши»-фото: зрение ТОЛЬКО переписывает, решает полный текстовый каскад,
    транскрипт и запрос попадают в промпт солвера целиком (баг №2 без углерода)."""
    orig_vp, orig_chat = qwen._vision_pool, qwen.chat
    calls: list = []

    async def fake_vp(img, instr, memory="", tier="flash", history=None, system_override=None):
        calls.append(("vision", instr))
        return "2. Расположите в порядке уменьшения: 1) азот 2) кислород 3) углерод 4) бор"

    async def fake_chat(prompt, mode="text", memory="", history=None, tier="flash", system_override=None):
        calls.append(("chat", prompt, tier))
        return "Ответ: 2134"

    qwen._vision_pool, qwen.chat = fake_vp, fake_chat
    try:
        out = asyncio.run(qwen.analyze_photo(b"img", "Реши быстро и правильно"))
    finally:
        qwen._vision_pool, qwen.chat = orig_vp, orig_chat
    assert out == "Ответ: 2134"
    assert [c[0] for c in calls] == ["vision", "chat"], f"порядок ступеней: {calls}"
    assert calls[1][2] == "carbon", f"фото-солвер должен решать платной мощной цепочкой: {calls[1][2]}"
    solver_prompt = calls[1][1]
    assert "углерод" in solver_prompt, "транскрипт не попал в промпт солвера целиком"
    assert "Реши быстро" in solver_prompt, "запрос юзера не попал в промпт солвера"
    # обычное фото остаётся прямым vision-путём
    calls.clear()

    async def fake_vp2(img, instr, memory="", tier="flash", history=None, system_override=None):
        calls.append(("vision", instr))
        return "На фото кот."

    qwen._vision_pool = fake_vp2
    try:
        out2 = asyncio.run(qwen.analyze_photo(b"img", "кто это?"))
    finally:
        qwen._vision_pool = orig_vp
    assert out2 == "На фото кот." and [c[0] for c in calls] == ["vision"], "прямой путь сломан"


def hard_tier_escalation():
    """Решение юзера 25.12: сложные задачи (где проседают бесплатные) → carbon
    (платный qwen4-max первым). Простые запросы и явный carbon не трогаются."""
    import handlers

    assert handlers._escalate_tier("реши задачу по химии", "flash") == "carbon"
    assert handlers._escalate_tier("напиши код парсера на python", "flash") == "carbon"
    assert handlers._escalate_tier("составь презентацию по маркетингу", "neon") == "carbon"
    assert handlers._escalate_tier("объясни " + "подробно " * 100, "flash") == "carbon", ">700 символов"
    assert handlers._escalate_tier("привет, как дела?", "flash") == "flash"
    assert handlers._escalate_tier("что такое азот? (кратко)", "neon") == "neon"
    assert handlers._escalate_tier("реши что угодно", "carbon") == "carbon", "carbon не понижать"


def sanitizer_chem_arrows():
    r"""Баги со скрина IMG_2505 (№7-№8): \longrightarrow и \uparrow внутри $..$
    исчезали (стрелка уравнения пропала), \frac{120}{0{,}35} давал «1200,35»,
    )_2 после скобки не конвертился."""
    from sanitizer import _math_to_unicode as m

    out = m("$Cu + 4HNO_3 \\longrightarrow Cu(NO_3)_2 + 2NO_2\\uparrow + 2H_2O$")
    assert "→" in out and "↑" in out and "₂" in out, f"$..$: {out!r}"
    assert "arrow" not in out, f"\\right съедает \\rightarrow: {out!r}"
    out2 = m("Cu + 4HNO_3 \\longrightarrow Cu(NO_3)_2 + 2NO_2\\uparrow + 2H_2O")
    assert "→" in out2 and "↑" in out2 and "₂" in out2, f"голый путь: {out2!r}"
    assert "⇌" in m("$N_2 + 3H_2 \\rightleftharpoons 2NH_3$"), "равновесие потеряно"
    out3 = m("$m = \\frac{120}{0{,}35} \\approx 342{,}9$")
    assert "(120)/(0,35)" in out3 and "342,9" in out3 and "1200,35" not in out3, f"{{,}}: {out3!r}"


def stream_preview_clean():
    r"""Стрим-превью не показывает сырые ** и недописанные формулы (\[ без \])."""
    import handlers

    mid = "текст с **жирным** и формула \\[\n200 \\times 60 ="
    out = handlers._stream_preview(mid)
    assert "**" not in out, f"сырой markdown в превью: {out!r}"
    assert "\\[" not in out and "200" not in out, f"недописанная формула видна: {out!r}"
    done = handlers._stream_preview("формула \\[\n200 \\cdot 2\n\\] конец, **да**")
    assert "200 · 2" in done and "**" not in done and "\\]" not in done, f"готовая формула: {done!r}"
    assert handlers.split_llm_answer.__defaults__[0] >= 12, "длинные листки теряют хвост (max_parts<12)"


def photo_edit_routing():
    """Баг 25.12 (IMG_2513-кейс юзера): в режиме Картинка фото с подписью из стейта
    Wait.prompt падало в «Пришли промпт текстом»; фото без подписи получало
    art_photo_ready, но нигде не читалось (инструкция уходила в чат)."""
    src = open("handlers.py", encoding="utf-8").read()
    assert ('if message.photo:' + chr(10) + '        if await _try_photo_tool') in src, \
        "гейт инструментов не подключён в on_prompt"
    assert "_ART_PHOTO.pop(" in src, "инструкция к ожидающему фото не потребляется"
    assert "_art_photo_put(uid, photos)" in src, "ожидающее фото не сохраняется"
    assert ('mode = data.get("mode") or db.get_mode(') in src, \
        "on_photo теряет режим после очистки стейта"
    assert "def get_mode" in open("db.py", encoding="utf-8").read(), "db.get_mode потерян"
    import handlers, time
    handlers._art_photo_put(42, b"img")   # одиночное фото → хранится списком
    handlers._ART_PHOTO[43] = (b"old", time.monotonic() - 700)
    handlers._art_photo_put(44, [b"a", b"b"])  # альбом
    assert handlers._ART_PHOTO[42][0] == [b"img"], "одиночное фото не нормализовано в список"
    assert handlers._ART_PHOTO[44][0] == [b"a", b"b"], "альбом не сохранён списком"
    assert 43 not in handlers._ART_PHOTO, "TTL ожидающих фото не чистится"


def img2img_fallback():
    """Баг 25.12 (скрин «это воообще что????»): CF выдал перерисовку БЕЗ надписи
    юзера (FLUX вместо «de hoh»), а резерв Pollinations рисовал без референса.
    Фиксы: режиссёр обязан переносить текст дословно; резерв умеет img2img по URL."""
    src = open("providers/qwen.py", encoding="utf-8").read()
    assert "CRITICAL: if any photo contains text" in src, \
        "режиссёр не требует дословного переноса надписей"
    assert "image_url" in src and "&image=" in src, "Pollinations img2img по URL потерян"
    assert "ref_url" in src and "Pollinations t2i (без референса)" in src, \
        "create_image не различает img2img-резерв и t2i"
    assert "def get_current_chat_token" in open("db.py", encoding="utf-8").read()
    hsrc = open("handlers.py", encoding="utf-8").read()
    assert "photos.save_photo(uid, ref_bytes)" in hsrc and "ref_url" in hsrc, \
        "публичная ссылка на референс не собирается"

    orig = qwen.download_image
    seen: list = []

    async def fake_dl(url: str) -> bytes:
        seen.append(url)
        return b"img"

    qwen.download_image = fake_dl
    try:
        b, model = asyncio.run(qwen.create_image("тест", ref_url="https://x/p.jpg"))
    finally:
        qwen.download_image = orig
    assert model == "Flux" and b == b"img"
    assert "image=https%3A%2F%2Fx%2Fp.jpg" in seen[0], f"URL референса не попал: {seen[0][:120]}"
    url2 = qwen._pollinations_url("тест")
    assert "image=" not in url2, "t2i-путь получил лишний параметр image"


def image_edit_continuity():
    """Скрин IMG_2531: после успешной перерисовки state.clear() выкидывал юзера
    из режима Картинка — «И фотореализма добавь» уходило в текстовый чат и
    получало «выбери режим Картинка». Теперь правка итеративна (помнит контекст)."""
    src = open("handlers.py", encoding="utf-8").read()
    assert "_art_last_put(uid, img_bytes)" in src, "результат правки не запоминается"
    assert "await state.set_state(Wait.prompt)" in src and "_ART_LAST" in src, \
        "после правки юзер должен оставаться в режиме Картинка"
    assert "_ART_LAST.get(message.from_user.id)" in src, \
        "текст в режиме Картинка не продолжает последнюю правку"
    assert src.count("_ART_LAST.pop(") >= 5, \
        "контекст правки не чистится при смене режима/новом чате"
    import handlers, time
    handlers._ART_LAST[10] = (b"old", time.monotonic() - 1900)
    handlers._art_last_put(11, b"res1")
    handlers._art_last_put(12, b"res2")
    assert 10 not in handlers._ART_LAST, "TTL последней правки не чистится"
    assert handlers._ART_LAST[11][0] == b"res1" and handlers._ART_LAST[12][0] == b"res2"
    handlers._art_last_put(11, b"res3")  # итерация перезаписывает результат
    assert handlers._ART_LAST[11][0] == b"res3", "итерации не обновляют контекст"


def md_links_and_direct_urls():
    """Скрин IMG_2534: [метка](URL) утекала сырым markdown в чат; ссылка была
    одна с латинской абракадаброй в метке. Правило 9: прямая ссылка на каждую
    позицию, только детерминированные поисковые схемы."""
    out = handlers._md_to_html("[Латунный замок](https://www.ozon.ru/search/?text=замок%20врезной)")
    assert ('<a href="https://www.ozon.ru/search/?text=замок%20врезной">Латунный замок</a>') in out, out
    assert "](" not in out, "markdown-ссылка утекла сырым текстом"
    out2 = handlers._md_to_html("[А](https://a.ru/x?y=1&z=2)")
    assert "&amp;z=2" in out2 and out2.count("<a href=") == 1, "URL не экранирован/не сконвертирован"
    sys_txt = qwen._system("text", "")
    assert "ПРЯМЫЕ ССЫЛКИ" in sys_txt, "правило 9 потеряно"
    assert "ozon.ru/search/?text=" in sys_txt and "wildberries.ru/search?query=" in sys_txt
    assert "НИКОГДА не выдумывай URL конкретных товаров" in sys_txt


def imagetools_bg():
    """Инструмент «убрать фон» (аналог AI BG Eraser, бесплатно): однотонный фон →
    прозрачный PNG, объект не тронут; пёстрый фон → честный None."""
    import io
    from PIL import Image, ImageDraw
    from imagetools import remove_bg

    im = Image.new("RGB", (600, 450), (34, 177, 76))
    d = ImageDraw.Draw(im)
    d.ellipse((200, 120, 400, 320), fill=(230, 40, 40))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=92)
    out = remove_bg(buf.getvalue())
    assert out, "remove_bg не сработал на простом фоне"
    res = Image.open(io.BytesIO(out))
    assert res.mode == "RGBA" and res.format == "PNG", (res.mode, res.format)
    rgba = res.load()
    assert rgba[3, 3][3] == 0 and rgba[596, 446][3] == 0, "углы не прозрачные"
    assert rgba[300, 220][:3] == (230, 40, 40) and rgba[300, 220][3] == 255, "объект повреждён"
    import random

    random.seed(1)
    noisy = Image.new("RGB", (400, 400))
    d = ImageDraw.Draw(noisy)
    for x in range(0, 400, 4):
        for y in range(0, 400, 4):
            d.rectangle([x, y, x + 3, y + 3], fill=(random.randint(0, 255),) * 3)
    buf3 = io.BytesIO(); noisy.save(buf3, "JPEG", quality=92)
    assert remove_bg(buf3.getvalue()) is None, "пёстрый фон должен честно отказывать"


def imagetools_up_and_routing():
    """Инструмент «улучшить качество» (аналог апскейлеров $69-199/год, бесплатно):
    апскейл ×2 LANCZOS + резкость. Гейт-интенты: bg/фразы, up — вне режима image."""
    import io
    from PIL import Image, ImageDraw
    from imagetools import enhance_image

    im = Image.new("RGB", (320, 200), (10, 10, 30))
    d = ImageDraw.Draw(im)
    d.text((80, 90), "test", fill=(240, 240, 255))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=60)
    res = Image.open(io.BytesIO(enhance_image(buf.getvalue())))
    assert res.size == (640, 400) and res.format == "JPEG", res.size
    for cap in ("убери фон", "вырежи объект", "сделай фон прозрачным", "убрать фон"):
        assert handlers._TOOL_BG_RE.search(cap), f"bg-интент не распознан: {cap}"
    for cap in ("улучшай качество", "апскейл", "сделай четче", "увеличи разрешение"):
        assert handlers._TOOL_UP_RE.search(cap), f"up-интент не распознан: {cap}"
    src = open("handlers.py", encoding="utf-8").read()
    assert "if await _try_photo_tool(message, bot, mode):" in src, "гейт не подключён в маршруты"
    assert src.count("if await _try_photo_tool(message, bot, mode):") == 2, "гейт должен быть в on_prompt и on_photo"
    assert '"imgtool:up"' in src and "_ART_LAST" in src, "кнопки-цепочки после результата потеряны"


def system_date_and_recency():
    """Скрин IMG_2539: бот уверенно отрицал iOS 27.3.1 («не существует, максимум
    iOS 18») — не знал дату и отрицал новое. Теперь: дата в промпте + правило 10."""
    sys_txt = qwen._system("text", "")
    assert sys_txt.startswith("Сегодня ") and " года." in sys_txt[:40], "даты в промпте нет"
    assert "АКТУАЛЬНОСТЬ (критично)" in sys_txt, "правило 10 потеряно"
    assert "ЗАПРЕЩЕНО писать «не существует»" in sys_txt, "запрет отрицания потерян"
    assert "выше известного тебе — считай" in sys_txt, "правило про версию из настроек потеряно"
    assert "iOS 18 → 26 → 27" in sys_txt, "пример нумерации потерян"
    assert "🤖 Агента" in sys_txt, "предложение Агента потеряно"
    assert "могло выйти ПОСЛЕ твоей тренировки" in sys_txt, "объяснение устаревания потеряно"
    # бэкслеши легитимны только в правиле 7 (\frac/\sqrt — команды, которые модель
    # обязана писать буквально); после правила 9 мусорных \n-литералов быть не должно
    tail = sys_txt[sys_txt.find("не давай одну ссылку"):]
    assert chr(92) + "n" not in tail, f"мусорные бэкслеши после правила 9: {tail[:80]!r}"
    for mode in ("text", "code", "image", "agent"):
        assert qwen._system(mode, "").startswith("Сегодня "), f"даты нет в режиме {mode}"


def album_multi_photo():
    """Скрин 26.12 (альбом: «ТВОЁ ФОТО» + портрет, «Вставь 1 фото…»): альбом
    обрабатывался по одному сообщению («Фото получено» + генерация с половиной).
    Теперь: буфер media_group_id + debounce, режиссёр-композиция, выбор фото
    референса по номеру из инструкции."""
    src = open("handlers.py", encoding="utf-8").read()
    assert "_ALBUMS" in src and "_album_flush" in src and "media_group_id" in src, \
        "альбомный буфер потерян"
    assert "asyncio.sleep(1.4)" in src, "debounce альбома потерян"
    assert src.count("await _album_add(message, bot, state)") == 2, \
        "альбом-гейт должен быть в on_prompt и on_photo"
    assert "await _handle_photo_edit(rep_msg, bot, state, photos=photos, instr=caption)" in src, \
        "альбом с подписью не идёт в композицию"
    assert "await _handle_photo_analysis(rep_msg, bot, images=photos)" in src, \
        "альбом без подписи в текст-режиме не анализируется"
    assert "_pick_insert_photo(caption, photos)" in src and "_pick_insert_photo(instr, photos)" in src

    import handlers
    assert handlers._pick_insert_photo("вставь 1 фото в картинку", [b"a", b"b"]) == 0
    assert handlers._pick_insert_photo("вставь 2 фото туда", [b"a", b"b"]) == 1
    assert handlers._pick_insert_photo("вставь 9 фото", [b"a", b"b"]) == 0, "вне диапазона → 0"
    assert handlers._pick_insert_photo("просто вставь", [b"a"]) == 0

    qsrc = open("providers/qwen.py", encoding="utf-8").read()
    assert "images: list[bytes] | None = None" in qsrc, "мультифото-параметры потеряны"
    assert "COMPOSING these photos into ONE image" in qsrc, "инструкция композиции потеряна"
    assert "Take the person from PHOTO 1" not in qsrc  # это не шаблон, а роль режиссёра


def transform_prompt_multi():
    """Режиссёр при 2+ фото строит инструкцию композиции и видит ВСЕ фото."""
    import io
    from PIL import Image
    import providers.qwen as q

    def _img(color):
        im = Image.new("RGB", (64, 64), color)
        b = io.BytesIO(); im.save(b, "JPEG", quality=90); return b.getvalue()

    orig_vp = q._vision_pool
    calls: list = []

    async def fake_vp(img, instruction, memory="", tier="flash", history=None,
                      system_override=None, images=None):
        calls.append((instruction, tuple(images or [])))
        return "PROMPT"

    q._vision_pool = fake_vp
    try:
        out = asyncio.run(q.transform_prompt([_img((255, 0, 0)), _img((0, 255, 0)), _img((0, 0, 255))],
                                            "вставь 1 фото в шаблон"))
    finally:
        q._vision_pool = orig_vp
    assert out == "PROMPT"
    instr, imgs = calls[0]
    assert "3 PHOTOS" in instr and "COMPOSING" in instr, instr[:120]
    assert len(imgs) == 3, "режиссёр видит не все фото"



def new_clears_pending_and_question_guard():
    """Скрин 27.12: /new + Текст, а бот съел вопрос «…стоит качать не айос 26 а айос 27»
    как инструкцию правки ОЖИДАЮЩЕГО фото (art_photo_ready пережил /new) и нарисовал
    FLUX-картинку. Фиксы: /new×3 и cb_mode чистят _ART_PHOTO/флаг; вопрос («?» без
    глагола правки) не потребляет ожидающее фото; вопрос в режиме Картинки → текст."""
    src = open("handlers.py", encoding="utf-8").read()
    seg = src[src.find("async def cmd_new"): src.find("async def cmd_new") + 700]
    assert "await state.clear()" in seg and "_ART_PHOTO.pop" in seg, "/new не чистит ожидающее фото"
    seg2 = src[src.find("async def cb_follow_new"): src.find("async def cb_follow_new") + 700]
    assert "await state.clear()" in seg2 and "_ART_PHOTO.pop" in seg2, "follow:new не чистит"
    seg3 = src[src.find("async def cb_chatnew"): src.find("async def cb_chatnew") + 700]
    assert "_ART_PHOTO.pop" in seg3, "chats new не чистит"
    seg4 = src[src.find("async def cb_mode("): src.find("async def cb_mode(") + 800]
    assert "_ART_PHOTO.pop" in seg4 and "art_photo_ready=None" in seg4, "cb_mode не чистит"
    assert "_EDIT_CMD_RE" in src and "_is_q" in src, "гард вопроса в ожидающем фото потерян"
    assert "вопрос в режиме Картинки" in src, "гард вопроса в режиме Картинки потерян"

    import handlers
    assert handlers._EDIT_CMD_RE.search("вставь 1 фото в шаблон")
    assert handlers._EDIT_CMD_RE.search("сделай сочнее и интереснее")
    assert not handlers._EDIT_CMD_RE.search("а вообще на айфон 14 про мне стоит качать не айос 26 а айос 27")
    # версии ОС и «стоит ли обновляться» → платная мощная цепочка (скрин 2: flash отрицал iOS 27)
    assert handlers._escalate_tier("а вообще на айфон 14 про мне стоит качать не айос 26 а айос 27", "flash") == "carbon"
    assert handlers._escalate_tier("стоит ли обновляться до iOS 27?", "flash") == "carbon"
    assert handlers._escalate_tier("какая последняя версия андроид", "flash") == "carbon"
    assert handlers._escalate_tier("привет, как дела?", "flash") == "flash", "болтовня не должна дорожать"
    # правило 10 усилено
    sys_txt = qwen._system("text", "")
    assert "максимальную поддерживаемую версию" in sys_txt, "запрет списков совместимости потерян"


# ------------------------------------------------------------- 5. панель мини-апа
async def _page():
    from aiohttp.test_utils import TestClient, TestServer

    app = webapp.build_app()
    server = TestServer(app)
    await server.start_server()
    client = TestClient(server)
    token = webapp.chats_token_create(UID)
    t = await (await client.get(f"/chats/{token}")).text()
    await server.close()
    return t


def page_zoom_fix():
    t = __import__("asyncio").run(_page())
    assert "maximum-scale=1,user-scalable=no" in t, "нет запрета iOS-зума (баг «съедается половина»)"
    assert "font:16px" in t and "font-size:16px" in t, "поля ввода <16px — iOS зумит"
    assert "position:fixed;left:0;right:0;bottom:0" not in t, "sendrow снова fixed (развал при клавиатуре)"
    assert "viewportStableHeight" in t, "fit() без viewportStableHeight"


def page_features():
    t = __import__("asyncio").run(_page())
    assert "lastId=" in t, "потеряна живая синхронизация (lastId)"
    assert ">New<" in t and ">Edit<" in t and ">Delete<" in t and ">Share<" in t and ">Send<" in t, \
        "кнопки-слова (iOS-стиль) потеряны"
    assert "aurora" in t, "потерян живой градиент"
    assert "initDodge" in t, "потеряны магнитные кнопки"
    assert "Тапни вкладку сверху" in t, "потеряна подсказка-навигация"
    assert ".photo{width:100%;max-width:420px" in t, "фото в панели перестало быть крупным"


def share_page_ok():
    JPEG = b"\xff\xd8\xff\xe0" + b"x" * 40 + b"\xff\xd9"
    pid = photos.save_photo(UID, JPEG)
    db = __import__("db")
    db.add_history(UID, "user", f"[фото:{pid}] что на фото?")
    chat_id = webapp._chats_body(UID)[2]
    share = db.get_chat(chat_id)["share_token"]

    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    async def go():
        app = webapp.build_app()
        server = TestServer(app)
        await server.start_server()
        client = TestClient(server)
        t = await (await client.get(f"/chat/{share}")).text()
        r = await client.get(f"/chat/{share}/photo/{pid}")
        await server.close()
        return t, r.status

    t, st = asyncio.run(go())
    assert "__BODY__" not in t and "__TOKEN__" not in t, "share-страница снова с сырыми плейсхолдерами"
    assert f"/chat/{share}/photo/{pid}" in t, "фото пропало из share-страницы"
    assert st == 200, f"фото-эндпоинт share сломан: {st}"


def photo_security():
    assert photos.photo_path(UID, "zz") is None, "битый pid должен быть 404"
    assert photos.photo_path(999999, "0" * 16) is None, "чужой pid должен быть 404"
    out = photos.render_photos("текст [фото:" + "a" * 16 + "] конец", "/x")
    assert "<img class='photo'" in out and "[фото:" not in out, "маркер фото не рендерится"


# ------------------------------------------------------------- 6. синхронизация
def db_row_ids():
    db = __import__("db")
    chat_id = webapp._chats_body(UID)[2]
    db.set_current_chat(UID, chat_id)
    i1 = db.add_history(UID, "user", "тест id")
    i2 = db.add_history(UID, "assistant", "ответ")
    assert isinstance(i1, int) and i2 > i1, "add_history потерял возвращаемый id (дубли в poll)"
    after = db.chat_messages_after(chat_id, i1)
    assert len(after) == 1 and after[0]["id"] == i2, "chat_messages_after сломан"
    msgs = db.chat_messages(chat_id)
    assert all("id" in m for m in msgs), "chat_messages потерял id"


def mirror_label_signature():
    import inspect

    sig = inspect.signature(webapp._mirror_text)
    assert "label" in sig.parameters and sig.parameters["label"].default == "", \
        "метка «🗂 чат» в ленте потеряна"
    sig_p = inspect.signature(webapp._mirror_photo)
    assert "label" in sig_p.parameters and sig_p.parameters["label"].default == "", \
        "метка для фото потеряна"


def photo_routes_registered():
    paths = [r.resource.canonical for r in webapp.build_app().router.routes()]
    assert any("/photo/{pid}" in p and p.startswith("/chats/") for p in paths), "нет /chats/{token}/photo/{pid}"
    assert any(p.startswith("/chat/") and "/photo/{pid}" in p for p in paths), "нет /chat/{token}/photo/{pid}"


# ------------------------------------------------------------- run
ALL = [
    ("дроби-ТГ: инлайн без «</>» и LaTeX", frac_tg_symbolic),
    ("дроби-ТГ: ½ ¾ ⅓ и ¹²⁄₅", frac_tg_vulgar),
    ("дроби-ТГ: \\sin γ → sin γ", frac_tg_latin),
    ("мини-ап: дробь-этажерка с чертой", frac_web_still_stacked),
    ("голые LaTeX-команды конвертятся", bare_latex_commands),
    ("код-блок не испорчен math-конвейером", code_fence_untouched),
    ("инлайн-код не испорчен", code_inline_untouched),
    ("интент картинок (нарисуй кота)", image_intent),
    ("интент картинок: многострочное лого/ава", image_intent_multiline),
    ("промпт: правило 8 честное, без «переключился»", prompt_rule8_honest),
    ("личность бота + референс-аватар в картинках", bot_identity_in_image_pipeline),
    ("пул: полные каскады neon/carbon/flash", pool_full_cascade),
    ("меню: Flash/Neon/Carbon + широкие кнопки", model_menu_labels_and_shape),
    ("Carbon: пароль + неверный/верный код", carbon_password_flow),
    ("пустой ответ модели → фейовер без кулдауна", chat_empty_answer_failover),
    ("интент поиска («посмотри на вб»)", search_intent),
    ("vision: делёж таймаута + 2 прохода + MIME", vision_limits),
    ("vision: слепая отписка → фейовер", vision_blind_failover),
    ("vision: 2 прохода при общем падении", vision_two_pass),
    ("vision: сжатие фото ≤1280px", vision_shrink),
    ("санитайзер: \\text, \\%, ^{n}⁄_{m} (скрин IMG_2513)", sanitizer_latex_leaks),
    ("стрим: каскад + живой on_chunk", chat_stream_cascade),
    ("стрим: обрыв середины → ProviderError", chat_stream_midstream_fail),
    ("фото: интент «реши» → 2 ступени", photo_solve_intent_re),
    ("фото: транскрипт → каскад-солвер", photo_solve_two_stage),
    ("эскалация: сложные → carbon (платный)", hard_tier_escalation),
    ("санитайзер: стрелки/⇌/{,}/)_2 (IMG_2505)", sanitizer_chem_arrows),
    ("стрим-превью: без ** и недописанных формул", stream_preview_clean),
    ("картинка: фото с подписью/ожидание инструкции", photo_edit_routing),
    ("картинка: img2img-резерв + дословный текст", img2img_fallback),
    ("картинка: итеративная правка (память контекста)", image_edit_continuity),
    ("ссылки: md→<a> + правило 9 прямых ссылок", md_links_and_direct_urls),
    ("инструменты: убрать фон → прозрачный PNG", imagetools_bg),
    ("инструменты: апскейл ×2 + гейт-интенты", imagetools_up_and_routing),
    ("альбом: буфер + композиция + выбор фото", album_multi_photo),
    ("режиссёр: мультифото-инструкция", transform_prompt_multi),
    ("систем-промпт: дата + актуальность (IMG_2539)", system_date_and_recency),
    ("/new чистит фото-контекст + гард вопросов + эскалация ОС", new_clears_pending_and_question_guard),
    ("панель: запрет iOS-зума + flex-лейаут", page_zoom_fix),
    ("панель: слова-кнопки, градиент, dodge, poll", page_features),
    ("share-страница: фото, без плейсхолдеров", share_page_ok),
    ("фото: битые/чужие pid → 404", photo_security),
    ("БД: id реплик и chat_messages_after", db_row_ids),
    ("метка «🗂 чат» в ленте", mirror_label_signature),
    ("маршруты фото зарегистрированы", photo_routes_registered),
]


def main() -> int:
    for name, fn in ALL:
        check(name, fn)
    print()
    if FAILS:
        print(f"✕ ПРОВАЛОВ: {len(FAILS)} — деплой ЗАПРЕЩЁН")
        return 1
    print(f"✓ Все {len(ALL)} регрессионных тестов зелёные — деплоить можно")
    return 0


if __name__ == "__main__":
    sys.exit(main())
