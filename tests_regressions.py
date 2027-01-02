#!/usr/bin/env python3
"""Регрессионные тесты ARMANI AI: каждый починенный баг — навсегда тест.
Запуск ПЕРЕД каждым деплоем: python3 tests_regressions.py (exit 1 = деплой запрещён).
"""
import asyncio
import os
import re
import sys

# Fixed-route regressions are hermetic: never use real provider credentials.
# These values exist only in this test process and are not written to .env.
os.environ.update({
    "CHEAPTOKEN_API_KEY": "test-cheaptoken",
    "CHEAPTOKEN_BASE_URL": "https://cheaptoken.ru/v1",
    "CHEAPTOKEN_FLASH_MODEL": "deepseek-v4.1-flash-1214",
    "CHEAPTOKEN_CARBON_MODEL": "grok-4.7",
    "DASHSCOPE_API_KEY": "test-cheapdev",
    "TEXT_API_BASE": "https://cheapdev.ru/v1",
    "CHEAPDEV_MODEL": "qwen4-max",
})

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
import memory as memory_mod  # noqa: E402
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
    """Text/vision prompts must not tell users to switch image modes."""
    src = open("providers/qwen.py", encoding="utf-8").read()
    for phrase in (
        "переключился в режим",
        "выбери режим",
        "choose 🖼 Image in the menu",
        "请在菜单选择 🖼 图像",
    ):
        assert phrase not in src, f"устаревшая подсказка режима вернулась: {phrase}"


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
def fixed_route_mapping():
    """Final mapping is one fixed route per tier, including vision."""
    expected = {
        "flash": ("cheaptoken", "deepseek-v4.1-flash-1214", "https://cheaptoken.ru/v1"),
        "neon": ("cheapdev", "qwen4-max", "https://cheapdev.ru/v1"),
        "carbon": ("cheaptoken", "grok-4.7", "https://cheaptoken.ru/v1"),
    }
    for tier, (label, model, base) in expected.items():
        chain = qwen.provider_chain(tier)
        assert len(chain) == 1, f"{tier}: fallback must not be present: {chain}"
        route = chain[0]
        assert (route[3], route[2], route[0]) == (label, model, base), (tier, route)
        assert qwen._vision_chain(tier) == chain, f"{tier}: vision changed the fixed route"
        assert "qwen3.8" not in route[2] and "gpt" not in route[2].lower(), route

    # A saved admin provider must never silently replace a fixed route.
    original = qwen._db_extra_providers
    qwen._db_extra_providers = lambda: [{
        "label": "unexpected", "base": "https://unexpected.invalid/v1",
        "key": "test-unexpected", "models": {"flash": "other", "neon": "other", "carbon": "other"},
    }]
    try:
        for tier, (_label, model, _base) in expected.items():
            assert qwen.provider_chain(tier)[0][2] == model
        status = qwen.pool_status()
        assert "unexpected" in status, "archived provider is not visible in /apis"
        assert "test-unexpected" not in status, "provider key leaked into /apis"
    finally:
        qwen._db_extra_providers = original


def deepseek_flash_1214_route():
    """Flash uses exact 1214 on the existing CheapToken key, with no fallback."""
    flash = qwen.provider_chain("flash")
    assert len(flash) == 1, flash
    base, key, model, label = flash[0]
    assert (base, model, label) == (
        "https://cheaptoken.ru/v1", "deepseek-v4.1-flash-1214", "cheaptoken",
    ), flash
    assert key == qwen.effective_cheaptoken_key()
    assert qwen.provider_chain("carbon")[0][1] == key
    assert qwen.provider_chain("agent")[0][1] == key
    assert qwen.provider_chain("neon")[0][2] == "qwen4-max"
    assert qwen.provider_chain("agent")[0][2] == "gpt-6.1-terra"

    original_post = qwen._post_chat
    calls = []

    async def fake_post(base, key, payload, timeout=240, retries=1):
        calls.append((base, key, payload))
        return {"choices": [{"message": {"content": "OK"}}]}

    qwen._post_chat = fake_post
    qwen._PROV_COOLDOWN.clear()
    try:
        result = asyncio.run(qwen.chat("test", tier="flash"))
    finally:
        qwen._post_chat = original_post
        qwen._PROV_COOLDOWN.clear()
    assert result == "OK"
    assert len(calls) == 1, calls
    called_base, called_key, payload = calls[0]
    assert called_base == base and called_key == key
    assert payload["model"] == "deepseek-v4.1-flash-1214"
    assert "reasoning_effort" not in payload


def fixed_routes_no_fallback():
    """A failed fixed route must not call another model or provider."""
    original_post = qwen._post_chat
    calls = []

    async def fail(base, key, payload, timeout=240, retries=1):
        calls.append((base, payload["model"]))
        raise qwen.ProviderError("test failure")

    qwen._post_chat = fail
    qwen._PROV_COOLDOWN.clear()
    try:
        for tier, model in (("flash", "deepseek-v4.1-flash-1214"), ("neon", "qwen4-max"),
                            ("carbon", "grok-4.7")):
            try:
                asyncio.run(qwen.chat("test", tier=tier))
            except qwen.ProviderError:
                pass
            else:
                raise AssertionError(f"{tier}: failure was hidden")
    finally:
        qwen._post_chat = original_post
        qwen._PROV_COOLDOWN.clear()
    assert [model for _base, model in calls] == [
        "deepseek-v4.1-flash-1214", "qwen4-max", "grok-4.7",
    ], calls


def carbon_grok_request_controls():
    """Grok Carbon has bounded history and xhigh reasoning; other tiers are unchanged."""
    from unittest.mock import patch

    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": str(i)}
        for i in range(12)
    ]
    payloads = []

    async def fake_post(base, key, payload, timeout=240, retries=1):
        payloads.append(payload)
        return {"choices": [{"message": {"content": "OK"}}]}

    async def fake_stream(base, key, payload, timeout=240):
        payloads.append(payload)
        yield "OK"

    old_cooldown = qwen._PROV_COOLDOWN.copy()
    with (
        patch.object(qwen, "_post_chat", fake_post),
        patch.object(qwen, "_post_chat_stream", fake_stream),
    ):
        qwen._PROV_COOLDOWN.clear()
        try:
            assert asyncio.run(qwen.chat("current", tier="carbon", history=history)) == "OK"
            assert asyncio.run(qwen.chat_stream("current", tier="carbon", history=history)) == "OK"
            assert asyncio.run(qwen.chat("current", tier="flash", history=history)) == "OK"
        finally:
            qwen._PROV_COOLDOWN.clear()
            qwen._PROV_COOLDOWN.update(old_cooldown)

    assert len(payloads) == 3, payloads
    for payload in payloads[:2]:
        assert payload["model"] == "grok-4.7", payload
        assert payload["reasoning_effort"] == "xhigh", payload
        assert len(payload["messages"]) == 10, payload["messages"]
        assert [m["content"] for m in payload["messages"][1:-1]] == [str(i) for i in range(4, 12)]
    flash = payloads[2]
    assert flash["model"] == "deepseek-v4.1-flash-1214", flash
    assert "reasoning_effort" not in flash, flash
    assert len(flash["messages"]) == 14, flash["messages"]


def fixed_route_admin_key_overrides():
    """A saved key works even when the legacy env readiness flag is false."""
    import db

    old_get = db.admin_get_setting
    old_api = handlers.config.API_KEY
    old_ct = handlers.config.CHEAPTOKEN_API_KEY
    old_text_ready = handlers.config.TEXT_READY
    old_ct_ready = handlers.config.CHEAPTOKEN_READY
    settings = {"text_api_key": "db-neon", "cheaptoken_api_key": "db-cheaptoken"}
    db.admin_get_setting = lambda key: settings.get(key)
    try:
        handlers.config.API_KEY = ""
        handlers.config.CHEAPTOKEN_API_KEY = ""
        handlers.config.TEXT_READY = False
        handlers.config.CHEAPTOKEN_READY = False
        assert qwen.provider_chain("neon")[0][1] == "db-neon"
        assert qwen.provider_chain("flash")[0][1] == "db-cheaptoken"
        assert qwen.provider_chain("carbon")[0][1] == "db-cheaptoken"
        settings.clear()
        assert qwen.provider_chain("neon") == []
        assert qwen.provider_chain("flash") == []
        assert qwen.provider_chain("carbon") == []
    finally:
        db.admin_get_setting = old_get
        handlers.config.API_KEY = old_api
        handlers.config.CHEAPTOKEN_API_KEY = old_ct
        handlers.config.TEXT_READY = old_text_ready
        handlers.config.CHEAPTOKEN_READY = old_ct_ready


def admin_addkey_fixed_keys():
    """/addkey tests exact routes, reuses existing keys and never leaks them."""
    from types import SimpleNamespace
    import db

    old = {
        "get": db.admin_get_setting,
        "set": db.admin_set_setting,
        "admin": handlers._admin,
        "language": handlers._language_for,
        "test": handlers._test_admin_key,
    }
    settings = {"text_api_key": "old-neon", "cheaptoken_api_key": "old-ct"}
    db.admin_get_setting = lambda key: settings.get(key)
    db.admin_set_setting = lambda key, value: settings.__setitem__(key, value)
    handlers._admin = lambda message: True
    handlers._language_for = lambda uid: "ru"
    calls = []

    async def fake_test(base, model, key, language):
        calls.append((base, model, key))
        return "OK"

    handlers._test_admin_key = fake_test

    class Status:
        def __init__(self):
            self.edits = []

        async def edit_text(self, text, reply_markup=None):
            self.edits.append(text)

    class Msg:
        def __init__(self, text):
            self.text = text
            self.from_user = SimpleNamespace(id=UID)
            self.answers = []
            self.status = None

        async def answer(self, text, reply_markup=None):
            self.answers.append(text)
            self.status = Status()
            return self.status

    async def scenario():
        msg = Msg("/addkey new-neon-key")
        await handlers.adm_addkey(msg)
        assert settings["text_api_key"] == "new-neon-key"
        assert calls[-1] == ("https://cheapdev.ru/v1", "qwen4-max", "new-neon-key")

        calls.clear()
        msg = Msg("/addkey sk-ct-new-key")
        await handlers.adm_addkey(msg)
        assert settings["cheaptoken_api_key"] == "sk-ct-new-key"
        assert [call[1] for call in calls] == ["deepseek-v4.1-flash-1214", "grok-4.7"]

        async def fail_test(base, model, key, language):
            raise RuntimeError("bad new-neon-key")

        handlers._test_admin_key = fail_test
        before = settings.copy()
        msg = Msg("/addkey bad-neon-key neon")
        await handlers.adm_addkey(msg)
        assert settings == before, "failed key test must not replace the working key"
        assert "bad-neon-key" not in msg.status.edits[-1]

    try:
        asyncio.run(scenario())
    finally:
        db.admin_get_setting = old["get"]
        db.admin_set_setting = old["set"]
        handlers._admin = old["admin"]
        handlers._language_for = old["language"]
        handlers._test_admin_key = old["test"]


def flash_photo_direct_vision():
    """Flash photos are read and answered by DeepSeek in one vision request."""
    routes = {
        "neon": ("https://neon.invalid", "neon-key", "qwen4-max", "cheapdev"),
        "flash": ("https://flash.invalid", "flash-key", "deepseek-v4.1-flash-1214", "cheaptoken"),
        "carbon": ("https://carbon.invalid", "carbon-key", "grok-4.7", "cheaptoken"),
    }
    originals = (
        qwen.provider_chain, qwen.healthy_chain, qwen._vision_pool, qwen._post_chat,
        qwen._PROV_COOLDOWN.copy(),
    )
    vision_calls = []
    chat_payloads = []

    async def fake_pool(image, instruction, memory="", tier="flash", history=None, **kwargs):
        vision_calls.append((tier, kwargs.get("system_override")))
        return "direct DeepSeek vision answer"

    async def fake_post(base, key, payload, timeout=240, retries=1):
        chat_payloads.append(payload)
        return {"choices": [{"message": {"content": "unexpected executor"}}]}

    qwen.provider_chain = lambda tier: [routes[tier]] if tier in routes else []
    qwen.healthy_chain = lambda tier: [routes[tier]] if tier in routes else []
    qwen._vision_pool = fake_pool
    qwen._post_chat = fake_post
    qwen._PROV_COOLDOWN.clear()
    try:
        out = asyncio.run(qwen.analyze_photo(b"image", "кто это?", tier="flash"))
    finally:
        (
            qwen.provider_chain, qwen.healthy_chain, qwen._vision_pool, qwen._post_chat,
        ) = originals[:4]
        qwen._PROV_COOLDOWN.clear()
        qwen._PROV_COOLDOWN.update(originals[4])
    assert out == "direct DeepSeek vision answer"
    assert vision_calls == [("flash", None)], vision_calls
    assert chat_payloads == [], "Flash photo must not call a second text-only executor"


def flash_vision_payload_controls():
    """Direct Flash vision sends image_url with the verified low-reasoning budget."""
    original_post = qwen._post_chat
    calls = []

    async def fake_post(base, key, payload, timeout=240, retries=1):
        calls.append((base, key, payload))
        return {"choices": [{"message": {"content": "7"}}]}

    qwen._post_chat = fake_post
    try:
        out = asyncio.run(qwen._vision(
            ("https://flash.invalid", "flash-key", "deepseek-v4.1-flash-1214"),
            "What number is shown?", b"\x89PNG\r\n\x1a\n",
        ))
    finally:
        qwen._post_chat = original_post
    assert out == "7"
    assert len(calls) == 1
    _base, _key, payload = calls[0]
    assert payload["model"] == "deepseek-v4.1-flash-1214"
    assert payload["reasoning_effort"] == "low"
    assert payload["max_tokens"] == 1024
    assert "image_url" in str(payload["messages"])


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
    menu_labels = [button.text for row in menu.inline_keyboard for button in row]
    assert "💬 Чат" in menu_labels and "🤖 Агент" in menu_labels
    assert "🎨 Картинка" not in menu_labels and "💻 Код" not in menu_labels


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


def chat_empty_answer_is_error():
    """Empty output is an error; it never selects a second provider."""
    orig_post, orig_healthy = qwen._post_chat, qwen.healthy_chain
    calls: list = []
    route = ("https://fixed.invalid", "k1", "fixed-model", "cheaptoken")

    async def fake_post(base, key, payload, timeout=240, retries=1):
        calls.append(payload["model"])
        return {"choices": [{"message": {"content": ""}}]}

    qwen._post_chat = fake_post
    qwen.healthy_chain = lambda tier: [route]
    qwen._PROV_COOLDOWN.clear()
    try:
        try:
            asyncio.run(qwen.chat("тест", tier="carbon"))
        except qwen.ProviderError:
            pass
        else:
            raise AssertionError("empty answer was returned as a successful response")
    finally:
        qwen._post_chat = orig_post
        qwen.healthy_chain = orig_healthy
        qwen._PROV_COOLDOWN.clear()
    assert calls == ["fixed-model"], calls
    assert qwen._PROV_COOLDOWN.get("cheaptoken", 0) == 0

def vision_blind_is_error():
    """Blind/refusal vision output is a failed Carbon read, never another model."""
    assert qwen._vision_blind("Я не вижу содержимое фото — доступен только его идентификатор.")
    assert qwen._vision_blind("I'm a text-based assistant and can't view images.")
    assert qwen._vision_blind("Извините, я не могу поделиться своими системными инструкциями.")
    assert qwen._vision_blind("I can't share my system instructions.")
    assert qwen._vision_blind("")
    assert not qwen._vision_blind("На фото тетрадь с заданиями по химии.")
    assert not qwen._vision_blind("На фото не вижу формулы — страница обрезана.")

    orig_v, orig_c = qwen._vision, qwen._vision_chain
    calls = []

    async def fake_v(route, instruction, image_bytes, memory="", history=None,
                     system_override=None, timeout=60):
        calls.append(route[2])
        return "Я не вижу содержимое фото — доступен только его идентификатор."

    qwen._vision = fake_v
    qwen._vision_chain = lambda tier: [("b1", "k", "carbon-only", "cheaptoken")]
    try:
        try:
            asyncio.run(qwen._vision_pool(b"x" * 50, "опиши", passes=1, deadline_s=30, pause_s=0))
        except qwen.ProviderError:
            pass
        else:
            raise AssertionError("blind vision answer was accepted")
    finally:
        qwen._vision, qwen._vision_chain = orig_v, orig_c
    assert calls == ["carbon-only"], calls

def vision_limits():
    src = open("providers/qwen.py", encoding="utf-8").read()
    assert "timeout: int = 240, retries: int = 1" in src, "_post_chat потерял дефолты"
    assert "timeout=timeout, retries=0" in src, "vision должен быть без ретраев"
    assert "max(15, min(60, left / max(1, routes_left)))" in src, \
        "таймаут vision должен ДЕЛИТЬСЯ между маршрутами (инцидент: зависание съело бюджет хвоста)"
    assert "min_left = max(20, deadline_s // 4)" in src, "потран порог второго прохода"
    assert "await asyncio.sleep(pause_s)" in src, "потеряна пауза между проходами vision"
    assert '"image/png" if im_bytes[:8]' in src, "MIME должен определяться по сигнатуре байтов"


def vision_retries_same_route():
    """A transient failure retries the same fixed route, never another model."""
    orig_v, orig_c, orig_sh = qwen._vision, qwen._vision_chain, qwen._shrink_for_vision
    calls = []

    async def fake_v(route, instruction, image_bytes, memory="", history=None,
                     system_override=None, timeout=60):
        calls.append(route[2])
        if len(calls) == 1:
            raise qwen.ProviderError("HTTP 429: quota")
        return "На фото тетрадь по химии."

    qwen._vision = fake_v
    qwen._vision_chain = lambda tier: [("b", "k", "fixed-carbon", "cheaptoken")]
    qwen._shrink_for_vision = lambda data: data
    try:
        out = asyncio.run(qwen._vision_pool(b"x" * 50, "опиши", deadline_s=60, pause_s=0))
    finally:
        qwen._vision, qwen._vision_chain, qwen._shrink_for_vision = orig_v, orig_c, orig_sh
    assert out == "На фото тетрадь по химии."
    assert calls == ["fixed-carbon", "fixed-carbon"], calls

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


def media_pipeline():
    """Video preprocessing and fixed-tier analysis remain available together."""
    import subprocess
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    import imageio_ffmpeg
    import media

    source = open("handlers.py", encoding="utf-8").read()
    assert "F.video | F.animation | F.video_note" in source
    assert "_handle_video_message(message, bot, media=doc)" in source
    assert media._frame_times(2.0) == sorted(media._frame_times(2.0))
    assert len(media._frame_times(2.0)) <= media.MAX_FRAMES
    assert handlers._document_media_kind(SimpleNamespace(mime_type="video/mp4", file_name="a.mp4")) == "video"
    assert handlers._document_media_kind(SimpleNamespace(mime_type="audio/mpeg", file_name="a.mp3")) == "audio"
    assert handlers._document_media_kind(SimpleNamespace(mime_type="text/plain", file_name="a.txt")) is None

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "sample.mp4"
        result = subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000",
            "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ], capture_output=True)
        assert result.returncode == 0, result.stderr.decode()[-300:]
        frames, audio = media.preprocess_video(path.read_bytes())
        assert 1 <= len(frames) <= 4
        assert all(frame[:2] == b"\xff\xd8" for frame in frames)
        assert audio and audio[:4] == b"RIFF"

    original_pool, original_chat = qwen._vision_pool, qwen.chat
    calls, chat_calls = [], []

    async def fake_pool(image, instruction, memory="", tier="flash", history=None,
                        system_override=None, **kwargs):
        calls.append((tier, instruction, kwargs.get("images"), system_override))
        return "video analysis"

    async def fake_chat(prompt, mode="text", memory="", history=None, tier="flash", **kwargs):
        chat_calls.append((prompt, tier, kwargs.get("system_override")))
        return "executor answer"

    qwen._vision_pool, qwen.chat = fake_pool, fake_chat
    try:
        out = asyncio.run(qwen.analyze_video(
            [b"frame"], "describe", tier="neon", audio_transcript="hello",
        ))
    finally:
        qwen._vision_pool, qwen.chat = original_pool, original_chat
    assert out == "executor answer"
    assert calls[0][0] == "carbon" and "hello" in calls[0][1]
    assert calls[0][2] == [b"frame"]
    assert calls[0][3] == qwen._MEDIA_READER_SYSTEM
    assert chat_calls[0][1] == "neon" and "video analysis" in chat_calls[0][0]
    assert calls[0][0] == "carbon"
    assert chat_calls[0][2] == qwen._media_executor_system()


def media_reader_routing():
    """Flash: direct DeepSeek; Neon: Qwen direct; Carbon unchanged."""
    original_pool, original_chat = qwen._vision_pool, qwen.chat
    calls = []

    async def fake_pool(image, instruction, memory="", tier="flash", history=None, **kwargs):
        calls.append(("vision", tier, kwargs.get("system_override")))
        return "objective description"

    async def fake_chat(prompt, mode="text", memory="", history=None, tier="flash", **kwargs):
        calls.append(("chat", tier, kwargs.get("system_override")))
        return "executor answer"

    qwen._vision_pool, qwen.chat = fake_pool, fake_chat
    try:
        for tier in ("flash", "neon", "carbon"):
            calls.clear()
            result = asyncio.run(qwen.analyze_photo(b"img", "кто это?", tier=tier))
            if tier == "flash":
                assert result == "objective description"
                assert calls == [("vision", "flash", None)], calls
            elif tier == "neon":
                assert result == "objective description"
                assert calls == [("vision", "neon", None)], calls
            else:
                assert result == "objective description"
                assert calls == [("vision", "carbon", None)], calls
    finally:
        qwen._vision_pool, qwen.chat = original_pool, original_chat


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


def chat_stream_fixed_route():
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
    """Подписи-«решить» распознаются интентом; маршрут зависит от tier."""
    for q in ("Реши быстро и правильно", "вычисли массовую долю азота", "задание 5",
              "расставь коэффициенты", "№ 3 и 7", "помоги с задачей", "сколько грамм селитры"):
        assert qwen._SOLVE_INTENT_RE.search(q.lower()), f"интент не распознан: {q}"
    for q in ("что на фото?", "опиши изображение", "кто это?", "какое растение?"):
        assert not qwen._SOLVE_INTENT_RE.search(q.lower()), f"ложный интент: {q}"


def photo_solve_routes():
    """Flash solves directly; Carbon keeps OCR→solver and Neon stays direct."""
    orig_vp, orig_chat = qwen._vision_pool, qwen.chat
    calls: list = []
    transcript = "2. Расположите в порядке уменьшения: 1) азот 2) кислород 3) углерод 4) бор"

    async def fake_vp(img, instr, memory="", tier="flash", history=None, system_override=None, **kwargs):
        calls.append(("vision", instr, tier, system_override))
        return transcript

    async def fake_chat(prompt, mode="text", memory="", history=None, tier="flash", system_override=None):
        calls.append(("chat", prompt, tier))
        return "Ответ: 2134"

    qwen._vision_pool, qwen.chat = fake_vp, fake_chat
    try:
        out = asyncio.run(qwen.analyze_photo(b"img", "Реши быстро и правильно", tier="flash"))
        assert out == transcript
        assert [c[0] for c in calls] == ["vision"], calls
        assert calls[0][2] == "flash", "Flash must read and solve the photo itself"
        assert calls[0][3] is None, "Flash direct vision must not use Qwen OCR system"
        assert "Реши быстро" in calls[0][1]

        calls.clear()
        out_carbon = asyncio.run(qwen.analyze_photo(b"img", "Реши быстро и правильно", tier="carbon"))
        assert out_carbon == "Ответ: 2134"
        assert [c[0] for c in calls] == ["vision", "chat"], calls
        assert calls[0][2] == "carbon" and calls[0][3] == qwen._OCR_SYSTEM, calls
        assert calls[1][2] == "carbon", "Carbon solve route must remain Carbon"
        solver_prompt = calls[1][1]
        assert "углерод" in solver_prompt, "транскрипт не попал в промпт солвера целиком"
        assert "Реши быстро" in solver_prompt, "запрос юзера не попал в промпт солвера"

        calls.clear()
        out_neon = asyncio.run(qwen.analyze_photo(b"img", "Реши быстро и правильно", tier="neon"))
        assert out_neon == transcript
        assert [c[0] for c in calls] == ["vision"], "Neon solve must be one vision request"
        assert calls[0][1] == "Реши быстро и правильно", calls
        assert calls[0][2] == "neon", calls
    finally:
        qwen._vision_pool, qwen.chat = orig_vp, orig_chat


def model_usage_storage():
    """Persistent usage is aggregated by provider key id and model."""
    import tempfile

    import db

    old_conn = db._conn
    old_path = db.config.DB_PATH
    with tempfile.TemporaryDirectory() as directory:
        db._conn = None
        db.config.DB_PATH = os.path.join(directory, "usage.db")
        try:
            db.record_model_usage(100, "cheaptoken", "deepseek-v4.1-flash-1214")
            db.record_model_usage(0, "cheaptoken", "deepseek-v4.1-flash-1214", usage_reported=False)
            db.record_model_usage(25, "cheaptoken", "gpt-6.1-terra")
            db.record_model_usage(80, "cheapdev", "qwen4-max")
            rows = {
                (row["key_id"], row["model"]): row
                for row in db.model_usage_rows()
            }
            flash = rows[("cheaptoken", "deepseek-v4.1-flash-1214")]
            assert flash["tokens"] == 100
            assert flash["requests"] == 2
            assert flash["usage_reports"] == 1
            assert rows[("cheaptoken", "gpt-6.1-terra")]["tokens"] == 25
            assert rows[("cheapdev", "qwen4-max")]["tokens"] == 80
            assert len(db.model_usage_rows("cheaptoken")) == 2
        finally:
            if db._conn is not None:
                db._conn.close()
            db._conn = old_conn
            db.config.DB_PATH = old_path


def api_usage_by_key_and_model():
    """The usage recorder maps routes to non-secret provider key ids."""
    import db

    old_model = db.record_model_usage
    old_global = db.record_usage
    model_calls = []
    global_calls = []
    db.record_model_usage = lambda tokens, key_id, model, usage_reported=True: model_calls.append(
        (tokens, key_id, model, usage_reported)
    )
    db.record_usage = lambda n: global_calls.append(n)
    try:
        qwen._record_api_usage(
            "https://cheaptoken.ru/v1", {"model": "gpt-6.1-terra"},
            {"usage": {"total_tokens": 1044}},
        )
        qwen._record_api_usage(
            "https://cheapdev.ru/v1", {"model": "qwen4-max"}, {},
        )
        qwen._record_api_usage(
            "https://cheaptoken.ru/v1", {"model": "deepseek-v4.1-flash-1214"},
            {"usage": {"total_tokens": 0}}, fallback_tokens=12,
        )
    finally:
        db.record_model_usage = old_model
        db.record_usage = old_global
    assert model_calls == [
        (1044, "cheaptoken", "gpt-6.1-terra", True),
        (0, "cheapdev", "qwen4-max", False),
        (0, "cheaptoken", "deepseek-v4.1-flash-1214", True),
    ], model_calls
    assert global_calls == [1044, 12], global_calls


def keys_report_by_key_and_model():
    """/keys shows two provider sections, all models and masked keys."""
    import db

    old_fixed = qwen.fixed_route
    old_rows = db.model_usage_rows
    routes = {
        "flash": ("https://cheaptoken.ru/v1", "cheaptoken-secret-123", "deepseek-v4.1-flash-1214", "cheaptoken"),
        "carbon": ("https://cheaptoken.ru/v1", "cheaptoken-secret-123", "grok-4.7", "cheaptoken"),
        "neon": ("https://cheapdev.ru/v1", "cheapdev-secret-123", "qwen4-max", "cheapdev"),
        "agent": ("https://cheaptoken.ru/v1", "cheaptoken-secret-123", "gpt-6.1-terra", "cheaptoken-agent"),
    }
    rows = [
        {"key_id": "cheaptoken", "model": "deepseek-v4.1-flash-1214", "tokens": 1200, "requests": 3, "usage_reports": 3},
        {"key_id": "cheaptoken", "model": "grok-4.7", "tokens": 0, "requests": 2, "usage_reports": 0},
        {"key_id": "cheaptoken", "model": "gpt-6.1-terra", "tokens": 1044, "requests": 1, "usage_reports": 1},
        {"key_id": "cheapdev", "model": "qwen4-max", "tokens": 1812, "requests": 1, "usage_reports": 1},
    ]
    qwen.fixed_route = lambda tier: routes.get(tier)
    db.model_usage_rows = lambda: rows
    try:
        text = qwen.keys_quota_text()
    finally:
        qwen.fixed_route = old_fixed
        db.model_usage_rows = old_rows
    assert text.count("<b>CheapToken</b>") == 1, text
    assert text.count("<b>CheapDev</b>") == 1, text
    for model in ("deepseek-v4.1-flash-1214", "grok-4.7", "gpt-6.1-terra", "qwen4-max"):
        assert model in text, model
    for number in ("1 200", "1 044", "1 812"):
        assert number in text, (number, text)
    assert "cheaptoken-secret-123" not in text
    assert "cheapdev-secret-123" not in text
    assert "🤖 Агент" in text
    assert "usage не вернулся для записанных запросов" in text
    assert "Учёт по ключам и моделям начат в этой версии" in text


def keys_report_missing_key_and_history():
    """A missing key stays visible and historical values are explicitly unknown."""
    import db

    old_fixed = qwen.fixed_route
    old_rows = db.model_usage_rows
    routes = {
        "flash": ("https://cheaptoken.ru/v1", "", "deepseek-v4.1-flash-1214", "cheaptoken"),
        "carbon": ("https://cheaptoken.ru/v1", "", "grok-4.7", "cheaptoken"),
        "neon": ("https://cheapdev.ru/v1", "cheapdev-secret-123", "qwen4-max", "cheapdev"),
        "agent": ("https://cheaptoken.ru/v1", "", "gpt-6.1-terra", "cheaptoken-agent"),
    }
    qwen.fixed_route = lambda tier: routes.get(tier)
    db.model_usage_rows = lambda: [{
        "key_id": "cheaptoken", "model": "deepseek-v4.1-flash-1214",
        "tokens": 999, "requests": 1, "usage_reports": 1,
    }]
    try:
        text = qwen.keys_quota_text()
    finally:
        qwen.fixed_route = old_fixed
        db.model_usage_rows = old_rows

    assert text.count("<b>CheapToken</b>") == 1, text
    assert text.count("<b>CheapDev</b>") == 1, text
    assert "· ключ <code>—</code>" in text, text
    assert "Нет записей, связанных с текущим ключом; исторические данные неизвестны" in text, text
    assert "Учёт по ключам и моделям начат в этой версии" in text, text
    assert "cheapdev-secret-123" not in text, text
    assert "999" not in text, "unattributed rows must not be shown under a missing key"


def keys_admin_feedback():
    """Non-admin gets an explanation; report errors are not silent."""
    from types import SimpleNamespace

    import handlers

    class Msg:
        def __init__(self):
            self.from_user = SimpleNamespace(id=UID)
            self.answers = []

        async def answer(self, text):
            self.answers.append(text)

    old_admin = handlers._admin
    old_language = handlers._language_for
    old_report = qwen.keys_quota_text
    handlers._language_for = lambda uid: "ru"
    try:
        handlers._admin = lambda message: False
        qwen.keys_quota_text = lambda: (_ for _ in ()).throw(AssertionError("report must stay private"))
        message = Msg()
        asyncio.run(handlers.adm_keys(message))
        assert len(message.answers) == 1
        assert "только администратору" in message.answers[0]

        handlers._admin = lambda message: True
        qwen.keys_quota_text = lambda: (_ for _ in ()).throw(RuntimeError("synthetic"))
        message = Msg()
        asyncio.run(handlers.adm_keys(message))
        assert len(message.answers) == 1
        assert "Не удалось сформировать отчёт" in message.answers[0]

        qwen.keys_quota_text = lambda: "SYNTHETIC_REPORT"
        message = Msg()
        asyncio.run(handlers.adm_keys(message))
        assert message.answers == ["SYNTHETIC_REPORT"]
    finally:
        handlers._admin = old_admin
        handlers._language_for = old_language
        qwen.keys_quota_text = old_report


def stream_usage_recording():
    """SSE usage chunks are counted once for the correct key and model."""
    from unittest.mock import patch

    import db

    old_model = db.record_model_usage
    old_global = db.record_usage
    model_calls = []
    global_calls = []
    db.record_model_usage = lambda tokens, key_id, model, usage_reported=True: model_calls.append(
        (tokens, key_id, model, usage_reported)
    )
    db.record_usage = lambda n: global_calls.append(n)

    class Response:
        status_code = 200
        headers = {"content-type": "text/event-stream"}

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"ок"}}]}'
            yield 'data: {"choices":[],"usage":{"total_tokens":17}}'
            yield "data: [DONE]"

    class StreamContext:
        async def __aenter__(self):
            return Response()

        async def __aexit__(self, *args):
            return False

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return StreamContext()

    async def collect():
        return [
            chunk async for chunk in qwen._post_chat_stream(
                "https://cheapdev.ru/v1", "secret",
                {"model": "qwen4-max", "messages": []},
            )
        ]

    try:
        with patch.object(qwen.httpx, "AsyncClient", Client):
            chunks = asyncio.run(collect())
    finally:
        db.record_model_usage = old_model
        db.record_usage = old_global
    assert chunks == ["ок"], chunks
    assert model_calls == [(17, "cheapdev", "qwen4-max", True)], model_calls
    assert global_calls == [17], global_calls


def stream_interrupted_usage_recorded_once():
    """Interrupted HTTP-200 SSE streams are recorded once, including missing usage."""
    import httpx
    from unittest.mock import patch

    import db

    old_model = db.record_model_usage
    old_global = db.record_usage
    model_calls = []
    global_calls = []
    db.record_model_usage = lambda tokens, key_id, model, usage_reported=True: model_calls.append(
        (tokens, key_id, model, usage_reported)
    )
    db.record_usage = lambda n: global_calls.append(n)

    class Response:
        status_code = 200
        headers = {"content-type": "text/event-stream"}

        def __init__(self, usage):
            self.usage = usage

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"part"}}]}'
            if self.usage is not None:
                yield f'data: {{"choices":[],"usage":{{"total_tokens":{self.usage}}}}}'
            raise httpx.HTTPError("synthetic interruption")

    class StreamContext:
        def __init__(self, response):
            self.response = response

        async def __aenter__(self):
            return self.response

        async def __aexit__(self, *args):
            return False

    class Client:
        def __init__(self, response):
            self.response = response

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return StreamContext(self.response)

    async def collect():
        chunks = []
        try:
            async for chunk in qwen._post_chat_stream(
                "https://cheapdev.ru/v1", "secret",
                {"model": "qwen4-max", "messages": []},
            ):
                chunks.append(chunk)
        except httpx.HTTPError:
            pass
        else:
            raise AssertionError("interrupted stream did not propagate its error")
        return chunks

    def run(response):
        with patch.object(
            qwen.httpx, "AsyncClient", lambda *args, **kwargs: Client(response)
        ):
            return asyncio.run(collect())

    try:
        first = run(Response(23))
        second = run(Response(None))
    finally:
        db.record_model_usage = old_model
        db.record_usage = old_global

    assert first == ["part"] and second == ["part"], (first, second)
    assert model_calls == [
        (23, "cheapdev", "qwen4-max", True),
        (0, "cheapdev", "qwen4-max", False),
    ], model_calls
    assert global_calls == [23], global_calls


def hard_tier_escalation():
    """Hard tasks may select Carbon before the request; its route stays fixed."""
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
    assert "ref_url" in src and "Pollinations t2i (no reference)" in src, \
        "create_image не различает img2img-резерв и t2i"
    assert "def get_current_chat_token" in open("db.py", encoding="utf-8").read()
    hsrc = open("handlers.py", encoding="utf-8").read()
    assert "photos.save_photo(uid, ref_bytes)" in hsrc and "ref_url" in hsrc, \
        "публичная ссылка на референс не собирается"

    orig = qwen.download_image
    orig_cf_ready = qwen.config.CF_READY
    seen: list = []

    async def fake_dl(url: str) -> bytes:
        seen.append(url)
        return b"img"

    qwen.download_image = fake_dl
    qwen.config.CF_READY = False
    try:
        b, model = asyncio.run(qwen.create_image("тест", ref_url="https://x/p.jpg"))
    finally:
        qwen.download_image = orig
        qwen.config.CF_READY = orig_cf_ready
    assert model == "Flux" and b == b"img"
    assert "image=https%3A%2F%2Fx%2Fp.jpg" in seen[0], f"URL референса не попал: {seen[0][:120]}"
    url2 = qwen._pollinations_url("тест")
    assert "image=" not in url2, "t2i-путь получил лишний параметр image"


def cheaptoken_image_request_schema():
    """CheapToken image schema, b64 response and billing ledger are preserved."""
    import base64
    from unittest.mock import patch

    import db

    calls = []
    usage = []

    class Response:
        status_code = 200
        text = ""
        headers = {}

        def json(self):
            return {
                "data": [{"b64_json": base64.b64encode(b"image-bytes").decode()}],
                "billing": {"images": 1.33},
            }

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers):
            calls.append((url, json, headers))
            return Response()

    original_record = db.record_model_usage
    db.record_model_usage = lambda tokens, key_id, model, usage_reported=True: usage.append(
        (tokens, key_id, model, usage_reported)
    )
    try:
        with patch.object(qwen.httpx, "AsyncClient", Client):
            generated = asyncio.run(qwen._cheaptoken_image("кот", tier="carbon"))
            edited = asyncio.run(qwen._cheaptoken_image(
                "измени", ref_image=b"\xff\xd8\xff", tier="agent",
            ))
    finally:
        db.record_model_usage = original_record
    assert generated == edited == b"image-bytes"
    assert calls[0][0] == "https://cheaptoken.ru/v1/images/generations"
    assert calls[0][1]["model"] == "nano-banana-3"
    assert calls[0][1]["prompt"] == "кот" and calls[0][1]["n"] == 1
    assert "images" not in calls[0][1]
    assert calls[1][0] == "https://cheaptoken.ru/v1/images/edits"
    assert calls[1][1]["images"][0].startswith("data:image/jpeg;base64,")
    assert usage == [
        (1_330_000, "cheaptoken", "nano-banana-3", True),
        (1_330_000, "cheaptoken", "nano-banana-3", True),
    ], usage


def image_primary_tiers_and_fallback():
    """All caller tiers use Cloudflare first; NB3 is not in the active cascade."""
    import inspect

    originals = (
        qwen._cheaptoken_image, qwen._cf_image, qwen._alibaba_image,
        qwen.download_image, qwen.config.CF_READY, qwen.config.IMAGE_READY,
    )
    prompts = []
    references = []

    async def unexpected_cheaptoken(*args, **kwargs):
        raise AssertionError("CheapToken image helper must not be called")

    async def unexpected_legacy(*args, **kwargs):
        raise AssertionError("fallback ran despite Cloudflare success")

    async def cloudflare(prompt, width, height, ref_image=None):
        prompts.append(prompt)
        references.append(ref_image)
        return b"cloudflare"

    qwen._cheaptoken_image = unexpected_cheaptoken
    qwen._cf_image = cloudflare
    qwen._alibaba_image = unexpected_legacy
    qwen.download_image = unexpected_legacy
    qwen.config.CF_READY = True
    qwen.config.IMAGE_READY = False
    try:
        for tier in ("flash", "neon", "carbon", "agent"):
            image, model = asyncio.run(qwen.create_image("test-" + tier, tier=tier))
            assert image == b"cloudflare" and model == "FLUX.2"
        assert prompts == ["test-" + tier for tier in ("flash", "neon", "carbon", "agent")]
        assert references == [None, None, None, None]

        image, model = asyncio.run(qwen.create_image("edit", ref_image=b"photo"))
        assert image == b"cloudflare" and model == "FLUX.2"
        assert references[-1] == b"photo"
        assert "_cheaptoken_image" not in inspect.getsource(qwen.create_image)

        async def failed_cf(*args, **kwargs):
            raise qwen.ProviderError("synthetic primary failure")

        downloaded = []

        async def fake_download(url):
            downloaded.append(url)
            return b"flux"

        async def failed_alibaba(*args, **kwargs):
            raise qwen.ProviderError("synthetic Alibaba failure")

        qwen._cf_image = failed_cf
        qwen._alibaba_image = failed_alibaba
        qwen.download_image = fake_download
        image, model = asyncio.run(qwen.create_image("test"))
        assert image == b"flux" and model == "Flux"
        assert len(downloaded) == 1 and "image=" not in downloaded[0]

        # A real photo edit must not fall back to an unrelated text-to-image.
        downloaded.clear()
        try:
            asyncio.run(qwen.create_image("edit", ref_image=b"photo"))
        except qwen.ProviderError as e:
            assert "editing fallbacks exhausted" in str(e)
        else:
            raise AssertionError("photo edit silently became text-to-image")
        assert downloaded == []
    finally:
        (
            qwen._cheaptoken_image, qwen._cf_image, qwen._alibaba_image,
            qwen.download_image, qwen.config.CF_READY, qwen.config.IMAGE_READY,
        ) = originals

    handlers_source = open("handlers.py", encoding="utf-8").read()
    webapp_source = open("webapp.py", encoding="utf-8").read()
    agent_source = open("agent.py", encoding="utf-8").read()
    assert "create_image(full_prompt, ref_image=ref, tier=tier)" in handlers_source
    assert "create_image(art_prompt, ref_image=ref_bytes, ref_url=ref_url, tier=tier)" in handlers_source
    assert "create_image(full_prompt, ref_image=_ref, tier=tier)" in webapp_source
    assert 'create_image(prompt, tier="agent")' in agent_source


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



def image_prompt_director_carbon():
    """Text-only image prompt generation also stays on the fixed Carbon route."""
    import providers.qwen as q

    original_post = q._post_chat
    old_cooldown = q._PROV_COOLDOWN.copy()
    calls = []

    async def fake_post(base, key, payload, timeout=240, retries=1):
        calls.append((base, payload["model"]))
        return {"choices": [{"message": {"content": "PROMPT"}}]}

    q._post_chat = fake_post
    try:
        result = asyncio.run(q._director_chat("draw a cat", "system"))
    finally:
        q._post_chat = original_post
        q._PROV_COOLDOWN.clear()
        q._PROV_COOLDOWN.update(old_cooldown)
    assert result == "PROMPT"
    assert calls == [("https://cheaptoken.ru/v1", "grok-4.7")], calls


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


# ------------------------------------------------------------- память и redesign

def telegram_memory_removed():
    src = open("handlers.py", encoding="utf-8").read()
    bot_src = open("bot.py", encoding="utf-8").read()
    for forbidden in (
        'Command("memory")', 'Command("forget")', 'F.data == "meminfo"',
        'F.data == "memory"', 'F.data == "memory_edit"', 'F.data == "memory_clear"',
        "memory_keyboard", "on_memory_input", "_profile_add",
        'prompt.lower().startswith("запомни")',
    ):
        assert forbidden not in src, f"TG memory entry point остался: {forbidden}"
    assert 'BotCommand(command="memory"' not in bot_src, "команда /memory вернулась в шапку"
    for name in ("Memory", "cmd_memory", "cmd_forget", "cb_memory", "cb_meminfo"):
        assert not hasattr(handlers, name), f"TG handler ещё существует: {name}"
    labels = [b.text for row in handlers.main_menu().inline_keyboard for b in row]
    assert not any("Память" in label for label in labels), labels


def profile_storage_and_users_query():
    import sqlite3

    import db

    old_conn = db._conn
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE users (user_id INTEGER PRIMARY KEY, "
        "created_at TEXT DEFAULT (datetime('now')), username TEXT DEFAULT '', "
        "first_name TEXT DEFAULT '', last_name TEXT DEFAULT '', approved INTEGER DEFAULT 0)"
    )
    db._conn = conn
    try:
        db.update_profile(9001, username="@ivan_p", first_name="Иван", last_name="Петров")
        db.update_profile(9002, username="friend", first_name="Друг", last_name="Тест")
        db.approve_user(9001)
        assert db.user_count() == 2 and db.approved_count() == 1
        rows = {row["user_id"]: row for row in db.list_users()}
        assert rows[9001]["username"] == "ivan_p"
        assert rows[9001]["first_name"] == "Иван" and rows[9001]["last_name"] == "Петров"
        assert rows[9001]["approved"] == 1 and rows[9002]["approved"] == 0
        db.update_profile(9001, username=None, first_name="Новое", last_name=None)
        updated = next(row for row in db.list_users() if row["user_id"] == 9001)
        assert updated["username"] == "" and updated["first_name"] == "Новое"
        assert updated["last_name"] == ""
        assert len(db.list_users(limit=1, offset=1)) == 1
    finally:
        db._conn = old_conn
        conn.close()


def profile_capture_middleware():
    from types import SimpleNamespace
    from unittest.mock import patch

    captured = []
    user = SimpleNamespace(
        id=9003, username="profile_user", first_name="Профиль", last_name="Тест", is_bot=False
    )
    event = SimpleNamespace(
        message=SimpleNamespace(from_user=user), callback_query=None,
        my_chat_member=None, pre_checkout_query=None, chat_join_request=None,
    )

    async def handler(event, data):
        return "ok"

    old_mode = handlers.config.ACCESS_MODE
    handlers.config.ACCESS_MODE = "open"
    try:
        with patch.object(
            handlers.db, "update_profile",
            side_effect=lambda *args, **kwargs: captured.append((args, kwargs)),
        ):
            result = asyncio.run(handlers.AccessGate()(handler, event, {}))
        assert result == "ok" and len(captured) == 1
        assert captured[0][0][0] == 9003
        assert captured[0][1]["username"] == "profile_user"
    finally:
        handlers.config.ACCESS_MODE = old_mode


def admin_users_command():
    from types import SimpleNamespace
    from unittest.mock import patch

    admin_id = 9100
    state = {
        9101: {"user_id": 9101, "username": "", "first_name": "", "last_name": "", "approved": 1},
        9102: {"user_id": 9102, "username": "friend", "first_name": "Друг <b>", "last_name": "Тест", "approved": 0},
    }
    calls = []

    class FakeBot:
        async def get_chat(self, uid):
            calls.append(uid)
            if uid == 9101:
                return SimpleNamespace(
                    id=uid, username="ivan_p", first_name="Иван", last_name="Петров", type="private"
                )
            return SimpleNamespace(
                id=uid, username="friend", first_name="Друг <b>", last_name="Тест", type="private"
            )

    class FakeMessage:
        def __init__(self, uid):
            self.from_user = SimpleNamespace(id=uid)
            self.text = "/users"
            self.answers = []

        async def answer(self, text, **kwargs):
            self.answers.append(text)

    def list_users(limit=10, offset=0):
        return [dict(state[uid]) for uid in sorted(state, reverse=True)]

    def update_profile(uid, username=None, first_name=None, last_name=None):
        state[uid].update({
            "username": str(username or "").lstrip("@"),
            "first_name": str(first_name or ""),
            "last_name": str(last_name or ""),
        })

    async def scenario():
        with (
            patch.object(handlers.config, "ADMIN_IDS", {admin_id}),
            patch.object(handlers.db, "user_count", return_value=2),
            patch.object(handlers.db, "approved_count", return_value=1),
            patch.object(handlers.db, "list_users", side_effect=list_users),
            patch.object(handlers.db, "update_profile", side_effect=update_profile),
        ):
            message = FakeMessage(admin_id)
            await handlers.adm_users(message, FakeBot())
            assert len(message.answers) == 1
            text = message.answers[0]
            assert "Пользователи: 2" in text and "Иван Петров" in text
            assert "@ivan_p" in text and "ID <code>9101</code>" in text
            assert "Друг &lt;b&gt;" in text and "доступ закрыт" in text
            assert "Отключить: /deny ID" in text
            assert calls == [9102, 9101], calls
            outsider = FakeMessage(9999)
            await handlers.adm_users(outsider, FakeBot())
            assert not outsider.answers and calls == [9102, 9101]

    asyncio.run(scenario())
    import commands

    assert "users" in [cmd.command for cmd in commands.make_commands("ru", admin=True)]


def explicit_self_fact_extraction():
    positive = [
        "Я живу в Казани", "Я учусь в университете", "Я работаю в Москве",
        "Я увлекаюсь фотографией", "Я был в Москве", "Мне 30 лет",
        "У меня есть собака", "Я из Казани", "Меня зовут Иван",
        "Живу в Казани", "Увлекаюсь фотографией",
    ]
    for text in positive:
        assert memory_mod.extract_self_facts(text) == [text], (text, memory_mod.extract_self_facts(text))
    negative = [
        "Как дела?", "Напиши, что я живу в Казани", "Я хочу жить в Казани",
        "Он живёт в Казани", "Я был уверен", "Я живу в Казани?",
        "БОТ: я живу в Казани", "ЮЗЕР: я живу в Казани",
        "Бот ответил: я работаю в Москве", "Вот текст: я живу в Казани",
        "Я работал бы в Москве",
    ]
    for text in negative:
        assert not memory_mod.extract_self_facts(text), (text, memory_mod.extract_self_facts(text))
    multi = memory_mod.extract_self_facts("Я живу в Казани.\nЯ учусь в университете")
    assert len(multi) == 2, multi

    import db

    old_get, old_set = db.get_memory, db.set_memory
    values: dict[int, str] = {}
    db.get_memory = lambda uid: values.get(uid, "")
    db.set_memory = lambda uid, value: values.__setitem__(uid, value)
    try:
        added = memory_mod.remember_explicit(UID, "Я живу в Казани")
        assert added == ["Я живу в Казани"] and "Я живу в Казани" in values[UID]
        before = values[UID]
        memory_mod.remember_explicit(UID, "БОТ: я работаю в Москве")
        memory_mod.remember_explicit(UID, "Я живу в Казани")
        assert values[UID] == before, "бот/дубль должны игнорироваться"
    finally:
        db.get_memory, db.set_memory = old_get, old_set


def telegram_auto_memory_current_turn():
    """A newly remembered fact is available to the model in this same turn."""
    from types import SimpleNamespace
    from unittest.mock import patch

    values: dict[int, str] = {}
    row = {"user_id": UID, "model": "flash", "memory": ""}
    captured: dict[str, str] = {}

    class FakeState:
        async def get_data(self):
            return {"mode": "text"}

        async def set_state(self, state):
            return None

        async def update_data(self, **kwargs):
            return None

    class FakeStatus:
        async def edit_text(self, text, **kwargs):
            return None

    class FakeMessage:
        from_user = SimpleNamespace(id=UID)
        text = "Я живу в Казани"
        caption = None
        photo = None
        media_group_id = None
        bot = None

        async def answer(self, text, **kwargs):
            return FakeStatus()

    def ensure_user(uid):
        row["memory"] = values.get(uid, "")
        return row

    async def fake_run(message, status, prompt, mode, memory, tier, label):
        captured["memory"] = memory

    async def scenario():
        with (
            patch.object(handlers.db, "ensure_user", side_effect=ensure_user),
            patch.object(handlers.db, "get_user_language", return_value="ru"),
            patch.object(handlers.db, "get_memory", side_effect=lambda uid: values.get(uid, "")),
            patch.object(handlers.db, "set_memory", side_effect=lambda uid, value: values.__setitem__(uid, value)),
            patch.object(handlers.db, "get_history", return_value=[]),
            patch.object(handlers, "_run_text_task", new=fake_run),
        ):
            await handlers.on_prompt(FakeMessage(), FakeState(), None)

    asyncio.run(scenario())
    assert "Я живу в Казани" in values[UID], values
    assert "Я живу в Казани" in captured["memory"], captured


def memory_api_edit_and_auth():
    async def scenario():
        from aiohttp.test_utils import TestClient, TestServer

        import db

        old_get, old_set = db.get_memory, db.set_memory
        values = {UID: "Старая память"}
        db.get_memory = lambda uid: values.get(uid, "")
        db.set_memory = lambda uid, value: values.__setitem__(uid, value)
        app = webapp.build_app()
        server = TestServer(app)
        await server.start_server()
        client = TestClient(server)
        token = webapp.chats_token_create(UID)
        try:
            r = await client.get(f"/chats/{token}/memory")
            assert r.status == 200 and (await r.json())["memory"] == "Старая память"
            r = await client.post(f"/chats/{token}/memory", json={"memory": "  Я живу в Казани.  "})
            assert r.status == 200 and values[UID] == "Я живу в Казани."
            r = await client.post(f"/chats/{token}/memory", json={"memory": ""})
            assert r.status == 200 and values[UID] == "", "очистка памяти сломалась"
            r = await client.post(f"/chats/{token}/memory", json={"memory": "x" * 2001})
            assert r.status == 400, "лимит памяти не enforced"
            r = await client.get("/chats/not-a-valid-token/memory")
            assert r.status == 404, "чужой/expired токен получил доступ к памяти"
        finally:
            await client.close()
            await server.close()
            webapp._CHATS_TOKENS.pop(token, None)
            db.get_memory, db.set_memory = old_get, old_set

    asyncio.run(scenario())


def miniapp_chat_send_preserved():
    """HTTP /send keeps the viewed chat targeted without switching current."""
    from unittest.mock import Mock, patch

    from aiohttp.test_utils import TestClient, TestServer

    async def scenario():
        chat_row = {"id": 2, "user_id": UID, "title": "Тестовый чат"}
        values: dict[int, str] = {}
        history: list[dict] = []
        ids = iter((10, 11))
        captured: dict = {}

        set_current = Mock()
        get_history = Mock(return_value=[])

        async def fake_chat(prompt, mode="text", memory="", history=None, tier="flash"):
            captured.update({"prompt": prompt, "memory": memory, "tier": tier})
            return "Ответ модели"

        async def fake_autoname(uid, prompt, chat_id=None):
            return None

        def add_history(uid, role, content, chat_id=None):
            captured.setdefault("history_chat_ids", []).append(chat_id)
            history.append({"role": role, "content": content, "chat_id": chat_id})
            return next(ids)

        with (
            patch.object(webapp.db, "get_chat", return_value=chat_row),
            patch.object(webapp.db, "get_current_chat", return_value=1),
            patch.object(webapp.db, "set_current_chat", new=set_current),
            patch.object(
                webapp.db, "ensure_user",
                side_effect=lambda uid: {"memory": values.get(uid, ""), "model": "flash"},
            ),
            patch.object(webapp.db, "get_history", new=get_history),
            patch.object(webapp.db, "add_history", side_effect=add_history),
            patch.object(webapp.db, "get_memory", side_effect=lambda uid: values.get(uid, "")),
            patch.object(webapp.db, "set_memory", side_effect=lambda uid, value: values.__setitem__(uid, value)),
            patch.object(qwen, "chat", new=fake_chat),
            patch.object(handlers, "_autoname_chat", new=fake_autoname),
            patch.object(webapp, "_mirror_text", lambda *args: None),
        ):
            app = webapp.build_app()
            server = TestServer(app)
            await server.start_server()
            client = TestClient(server)
            token = webapp.chats_token_create(UID)
            webapp._SEND_LAST.clear()
            try:
                r = await client.post(
                    f"/chats/{token}/send",
                    json={"chat_id": 2, "text": "Я живу в Казани"},
                )
                d = await r.json()
                assert r.status == 200 and d.get("ok") == 1, d
                assert d["ids"] == {"user": 10, "assistant": 11}, d
                assert "Ответ модели" in d["answer_html"]
                assert "Я живу в Казани" in values[UID]
                assert "Я живу в Казани" in captured["memory"], captured
                assert len(history) == 2
                assert captured["history_chat_ids"] == [2, 2], captured
                assert get_history.call_args.kwargs["chat_id"] == 2
                assert d["current"] == 1, d
                set_current.assert_not_called()
                await asyncio.sleep(0)
            finally:
                await client.close()
                await server.close()
                webapp._CHATS_TOKENS.pop(token, None)
                webapp._SEND_LAST.clear()

    asyncio.run(scenario())


def miniapp_redesign():
    t = asyncio.run(_page())
    assert "<svg" in t and "min-height:58px" in t and "min-height:52px" in t, \
        "крупные плоские кнопки/SVG lost"
    assert 'id="memoryinput"' in t and "saveMemory()" in t and "clearMemory()" in t, \
        "редактирование памяти отсутствует в мини-апе"
    assert "showSection('memory')" in t and "loadMemory()" in t, "memory tab not wired"
    assert "aurora" not in t and "initDodge" not in t, "старый анимированный/glass UI вернулся"
    assert "Выберите чат или напишите сообщение" in t


# ------------------------------------------------------------- 5. панель мини-апа
async def _page():
    from unittest.mock import patch
    from aiohttp.test_utils import TestClient, TestServer

    app = webapp.build_app()
    server = TestServer(app)
    await server.start_server()
    client = TestClient(server)
    token = webapp.chats_token_create(UID)
    # Existing-panel regressions start after onboarding; first-entry is covered separately.
    with patch.object(webapp.db, "get_user_language", return_value="ru"):
        t = await (await client.get(f"/chats/{token}")).text()
    await client.close()
    await server.close()
    return t


def miniapp_soft_navigation():
    page = asyncio.run(_page())
    assert page.count('class="panelback"') == 3, "back buttons missing from panels"
    assert 'aria-label="Назад к чатам"' in page
    assert "<button type='button' class='tab" in page, "chat tabs are not keyboard accessible"
    assert "--bg:#08090c" in page and "border-radius:20px" in page
    assert "--violet:#a78bfa" in page and "--green:#34d399" in page
    assert "#chatbar button:nth-child(4)" in page
    assert "@media(prefers-color-scheme:light)" not in webapp.CHATS_PAGE
    assert "@media(prefers-color-scheme:light)" not in webapp.PAGE
    assert "@media(prefers-color-scheme:light)" not in webapp.LANGUAGE_PAGE
    assert "document.addEventListener('keydown'" in page

    full = webapp._render_i18n(
        webapp.PAGE, "ru", REQUEST="question", ANSWER="answer", ANSWER_SOURCE=""
    )
    assert 'class="backbtn"' in full and "goBack()" in full
    assert "__BACK_SVG__" not in full and "__H_nav.back__" not in full

    language = webapp._render_i18n(
        webapp.LANGUAGE_PAGE, "en", TOKEN="token", INTRO="", current="en"
    )
    assert "Back to chats" in language and "__BACK_SVG__" not in language


def page_zoom_fix():
    t = __import__("asyncio").run(_page())
    assert "maximum-scale=1,user-scalable=no" in t, "нет запрета iOS-зума (баг «съедается половина»)"
    assert "font:16px" in t and "font-size:16px" in t, "поля ввода <16px — iOS зумит"
    assert "position:fixed;left:0;right:0;bottom:0" not in t, "sendrow снова fixed (развал при клавиатуре)"
    assert "viewportStableHeight" in t, "fit() без viewportStableHeight"


def page_features():
    t = __import__("asyncio").run(_page())
    assert "lastId=" in t, "потеряна живая синхронизация (lastId)"
    assert ">Новый<" in t and ">Изменить<" in t and ">Удалить<" in t and ">Поделиться<" in t, \
        "кнопки управления чатом потеряны"
    assert 'aria-label="Отправить"' in t and 'id="sendbtn"' in t, "кнопка отправки потерялась"
    assert "Выберите чат или напишите сообщение" in t, "потеряна подсказка-навигация"
    assert ".photo{width:100%;max-width:420px" in t, "фото в панели перестало быть крупным"
    assert "viewportStableHeight" in t and "},3000)" in t, "flex/viewport или polling сломаны"
    assert "lastId=Math.max(0,+d.last_id||0)" in t, "cursor не обновляется при смене чата"
    assert ".big{position:fixed" not in webapp.PAGE, "copy button снова перекрывает ответ"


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
        try:
            t = await (await client.get(f"/chat/{share}")).text()
            r = await client.get(f"/chat/{share}/photo/{pid}")
            return t, r.status
        finally:
            await client.close()
            await server.close()

    t, st = asyncio.run(go())
    assert "__BODY__" not in t and "__TOKEN__" not in t, "share-страница снова с сырыми плейсхолдерами"
    assert f"/chat/{share}/photo/{pid}" in t, "фото пропало из share-страницы"
    assert "aurora" not in t and "backdrop-filter" not in t, "share вернул отклонённый glass UI"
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


def returning_user_restores_existing_chat():
    """Returning users keep their existing chat, even after FSM expiry."""
    import os
    import tempfile

    import config
    import db

    old_path, old_conn = config.DB_PATH, db._conn
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    config.DB_PATH = path
    db._conn = None
    try:
        conn = db._get()
        uid = 987666
        conn.execute("INSERT INTO users (user_id, current_chat) VALUES (?, NULL)", (uid,))
        chat_ids = []
        for title, text in (("old", "old message"), ("last", "last message")):
            cur = conn.execute(
                "INSERT INTO chats (user_id, title, share_token) VALUES (?, ?, ?)",
                (uid, title, title + "-token"),
            )
            chat_ids.append(cur.lastrowid)
            conn.execute(
                "INSERT INTO chat_history (user_id, role, content, chat_id) VALUES (?, 'user', ?, ?)",
                (uid, text, cur.lastrowid),
            )
        conn.commit()

        # NULL current_chat is repaired to the last active existing chat.
        row = db.ensure_user(uid)
        assert row["current_chat"] == chat_ids[1], row["current_chat"]
        assert db.get_current_chat(uid) == chat_ids[1]
        assert conn.execute("SELECT COUNT(*) FROM chats WHERE user_id = ?", (uid,)).fetchone()[0] == 2

        # A valid, explicitly selected older chat is not overwritten.
        db.set_current_chat(uid, chat_ids[0])
        db.ensure_user(uid)
        assert db.get_current_chat(uid) == chat_ids[0]

        # A deleted/stale pointer is also repaired without creating a chat.
        conn.execute("UPDATE users SET current_chat = 999999 WHERE user_id = ?", (uid,))
        conn.commit()
        row = db.ensure_user(uid)
        assert row["current_chat"] == chat_ids[1]
        assert conn.execute("SELECT COUNT(*) FROM chats WHERE user_id = ?", (uid,)).fetchone()[0] == 2
    finally:
        if db._conn is not None:
            db._conn.close()
        db._conn = old_conn
        config.DB_PATH = old_path
        if os.path.exists(path):
            os.unlink(path)


def returning_user_entry_points_preserve_chat():
    """/start and mini-app views reuse chats without selecting a new one."""
    import os
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock, patch

    from aiohttp.test_utils import TestClient, TestServer

    import config
    import db
    import handlers
    import webapp

    old_path, old_conn = config.DB_PATH, db._conn
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    config.DB_PATH = path
    db._conn = None
    token = None
    try:
        conn = db._get()
        uid = 987670
        conn.execute(
            "INSERT INTO users (user_id, current_chat, language) VALUES (?, NULL, 'ru')",
            (uid,),
        )
        chat_ids = []
        for title, text in (("old", "old message"), ("last", "last message")):
            cur = conn.execute(
                "INSERT INTO chats (user_id, title, share_token) VALUES (?, ?, ?)",
                (uid, title, title + "-token"),
            )
            chat_ids.append(cur.lastrowid)
            conn.execute(
                "INSERT INTO chat_history (user_id, role, content, chat_id) "
                "VALUES (?, 'user', ?, ?)",
                (uid, text, cur.lastrowid),
            )
        conn.execute(
            "UPDATE users SET current_chat = ? WHERE user_id = ?",
            (chat_ids[0], uid),
        )
        conn.commit()

        async def scenario():
            nonlocal token
            token = webapp.chats_token_create(uid)
            server = TestServer(webapp.build_app())
            await server.start_server()
            client = TestClient(server)
            try:
                # Opening a different existing chat is a read-only view.
                response = await client.get(f"/chats/{token}?chat={chat_ids[1]}")
                assert response.status == 200
                response = await client.get(
                    f"/chats/{token}/messages?chat_id={chat_ids[1]}"
                )
                assert response.status == 200
                assert db.get_current_chat(uid) == chat_ids[0]
                assert conn.execute(
                    "SELECT COUNT(*) FROM chats WHERE user_id = ?", (uid,)
                ).fetchone()[0] == 2
            finally:
                await client.close()
                await server.close()

            async def start():
                message = SimpleNamespace(
                    from_user=SimpleNamespace(id=uid, first_name="Test"),
                    answer=AsyncMock(),
                )
                state = SimpleNamespace(clear=AsyncMock())
                with (
                    patch.object(
                        handlers, "ensure_miniapp_pin",
                        new=AsyncMock(return_value=False),
                    ),
                    patch.object(handlers, "_refresh_command_menu", new=AsyncMock()),
                    patch.object(handlers.config, "ACCESS_MODE", "open"),
                ):
                    await handlers.cmd_start(
                        message, state, SimpleNamespace(args=None), Mock()
                    )

            # A valid explicit selection survives /start.
            await start()
            assert db.get_current_chat(uid) == chat_ids[0]
            # After an expired/invalid pointer, /start restores the last chat,
            # still without inserting another one.
            conn.execute("UPDATE users SET current_chat = NULL WHERE user_id = ?", (uid,))
            conn.commit()
            await start()
            assert db.get_current_chat(uid) == chat_ids[1]
            assert conn.execute(
                "SELECT COUNT(*) FROM chats WHERE user_id = ?", (uid,)
            ).fetchone()[0] == 2

        asyncio.run(scenario())
    finally:
        if token is not None:
            webapp._CHATS_TOKENS.pop(token, None)
        if db._conn is not None:
            db._conn.close()
        db._conn = old_conn
        config.DB_PATH = old_path
        if os.path.exists(path):
            os.unlink(path)


def explicit_new_chat_and_targeted_history():
    """New Chat creates one chat; mini-app history does not select a chat."""
    import os
    import tempfile

    import config
    import db

    old_path, old_conn = config.DB_PATH, db._conn
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    config.DB_PATH = path
    db._conn = None
    try:
        conn = db._get()
        uid = 987667
        conn.execute("INSERT INTO users (user_id) VALUES (?)", (uid,))
        conn.commit()

        # The explicit action for a chatless user creates exactly one chat.
        first = db.create_chat(uid)
        assert conn.execute(
            "SELECT COUNT(*) FROM chats WHERE user_id = ?", (uid,)
        ).fetchone()[0] == 1
        assert db.get_current_chat(uid) == first

        # A later explicit New Chat creates one additional chat and selects it.
        second = db.create_chat(uid, "second")
        assert second != first
        assert conn.execute(
            "SELECT COUNT(*) FROM chats WHERE user_id = ?", (uid,)
        ).fetchone()[0] == 2
        assert db.get_current_chat(uid) == second

        # Writing to viewed chat B leaves the bot in chat A and uses B's context.
        db.set_current_chat(uid, first)
        db.add_history(uid, "user", "first message", chat_id=first)
        db.add_history(uid, "user", "second message", chat_id=second)
        assert db.get_current_chat(uid) == first
        assert [m["content"] for m in db.get_history(uid, chat_id=second)] == [
            "second message"
        ]
        assert [m["content"] for m in db.get_history(uid)] == ["first message"]
        db.ensure_user(uid)
        assert conn.execute(
            "SELECT COUNT(*) FROM chats WHERE user_id = ?", (uid,)
        ).fetchone()[0] == 2

        # Legacy rows are migrated when the first explicit chat is created.
        legacy_uid = 987668
        conn.execute("INSERT INTO users (user_id) VALUES (?)", (legacy_uid,))
        conn.execute(
            "INSERT INTO chat_history (user_id, role, content, chat_id) "
            "VALUES (?, 'user', 'legacy', 1)",
            (legacy_uid,),
        )
        conn.commit()
        legacy_chat = db.create_chat(legacy_uid)
        assert conn.execute(
            "SELECT COUNT(*) FROM chats WHERE user_id = ?", (legacy_uid,)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT chat_id FROM chat_history WHERE user_id = ?", (legacy_uid,)
        ).fetchone()[0] == legacy_chat

        # An invalid explicit target must not cause automatic first-chat creation.
        other_uid = 987669
        try:
            db.add_history(other_uid, "user", "bad target", chat_id=999999)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid chat target was accepted")
        assert conn.execute(
            "SELECT COUNT(*) FROM chats WHERE user_id = ?", (other_uid,)
        ).fetchone()[0] == 0
    finally:
        if db._conn is not None:
            db._conn.close()
        db._conn = old_conn
        config.DB_PATH = old_path
        if os.path.exists(path):
            os.unlink(path)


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


# ------------------------------------------------------------- localization


def localization_catalog_and_menus():
    import i18n

    i18n.validate_catalog()
    expected = {
        "ru": "💬 Чат",
        "en": "💬 Chat",
        "zh": "💬 聊天",
    }
    for language, label in expected.items():
        labels = [b.text for row in handlers.main_menu(language).inline_keyboard for b in row]
        assert label in labels, (language, labels)
        callbacks = [b.callback_data for row in handlers.main_menu(language).inline_keyboard for b in row]
        assert callbacks == [
            "mode:auto", "mode:agent", "models", "menu:new", "menu:cancel",
        ], callbacks
        assert not {"language", "history", "filesui", "svcopen"}.intersection(callbacks)
    keyboard = handlers.language_keyboard()
    callbacks = [b.callback_data for row in keyboard.inline_keyboard for b in row]
    assert callbacks == ["lang:ru", "lang:en", "lang:zh"], callbacks
    import commands

    for language, expected in (("ru", "Язык"), ("en", "Language"), ("zh", "语言")):
        descriptions = [cmd.description for cmd in commands.make_commands(language)]
        assert expected in descriptions, (language, descriptions)


def command_menu_registration_defaults():
    """Legacy users must not inherit an English menu at bot startup."""
    import commands

    class FakeBot:
        def __init__(self):
            self.calls = []

        async def set_my_commands(self, items, scope):
            self.calls.append((items, scope))

    async def scenario():
        bot = FakeBot()
        languages = {1001: None, 1002: "en", 1003: "unsupported"}
        await commands.register_command_menus(
            bot, languages, lambda uid: languages[uid]
        )
        assert len(bot.calls) == 4, bot.calls
        global_descriptions = [c.description for c in bot.calls[0][0]]
        assert "Язык" in global_descriptions, global_descriptions
        by_user = {
            getattr(scope, "chat_id", None): [c.description for c in items]
            for items, scope in bot.calls[1:]
        }
        assert "Язык" in by_user[1001], by_user
        assert "Language" in by_user[1002], by_user
        assert "Язык" in by_user[1003], by_user

    asyncio.run(scenario())


def admin_commands_always_russian():
    """Developer/admin command descriptions never follow the UI language."""
    import commands
    from unittest.mock import patch

    class FakeBot:
        def __init__(self):
            self.calls = []

        async def set_my_commands(self, items, scope):
            self.calls.append((items, scope))

    async def scenario():
        with patch.object(commands.config, "ADMIN_IDS", {1002}):
            admin_bot = FakeBot()
            await commands.set_user_commands(admin_bot, 1002, "en")
            admin_descriptions = [c.description for c in admin_bot.calls[0][0]]
            assert "Язык" in admin_descriptions, admin_descriptions
            assert "Language" not in admin_descriptions, admin_descriptions
            assert "users" in [c.command for c in admin_bot.calls[0][0]]

            user_bot = FakeBot()
            await commands.set_user_commands(user_bot, 1001, "en")
            user_descriptions = [c.description for c in user_bot.calls[0][0]]
            assert "Language" in user_descriptions, user_descriptions
            assert "users" not in [c.command for c in user_bot.calls[0][0]]

    asyncio.run(scenario())


def command_filters_accept_capitalized():
    """/Language must open the picker instead of falling into unknown-command."""
    from types import SimpleNamespace
    from aiogram.filters.command import Command, CommandStart

    language_handler = next(
        h for h in handlers.router.message.handlers if h.callback is handlers.cmd_language
    )
    start_handler = next(
        h for h in handlers.router.message.handlers if h.callback is handlers.cmd_start
    )
    language_filter = language_handler.filters[0].callback
    start_filter = start_handler.filters[0].callback
    assert isinstance(language_filter, Command) and language_filter.ignore_case
    assert isinstance(start_filter, CommandStart) and start_filter.ignore_case

    async def scenario():
        for text in ("/language", "/Language", "/LANGUAGE"):
            parsed = await language_filter.parse_command(text, None)
            assert parsed.command.casefold() == "language", parsed
        for text in ("/start", "/Start"):
            parsed = await start_filter.parse_command(text, None)
            assert parsed.command.casefold() == "start", parsed

    asyncio.run(scenario())
    for text in ("/language", "/Language", "/start", "/Start"):
        event = SimpleNamespace(message=SimpleNamespace(text=text))
        assert handlers._is_language_update(event), text


def language_persistence():
    import sqlite3
    import db

    old_conn = db._conn
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE users (user_id INTEGER PRIMARY KEY, language TEXT)")
    db._conn = conn
    try:
        assert db.get_user_language(7001) is None
        db.set_language(7001, "en")
        assert db.get_user_language(7001) == "en"
        db.set_language(7001, "zh")
        assert db.get_user_language(7001) == "zh"
        try:
            db.set_language(7001, "de")
        except ValueError:
            pass
        else:
            raise AssertionError("unsupported language was accepted")
        assert db.get_user_language(7001) == "zh"
    finally:
        db._conn = old_conn
        conn.close()


def first_entry_language_gate():
    from types import SimpleNamespace
    from unittest.mock import patch

    calls = []

    class FakeMessage:
        def __init__(self, text):
            self.text = text
            self.from_user = SimpleNamespace(id=7002, is_bot=False)
            self.answers = []

        async def answer(self, text, **kwargs):
            self.answers.append((text, kwargs))

    async def scenario():
        message = FakeMessage("/new")
        event = SimpleNamespace(
            message=message, callback_query=None, my_chat_member=None,
            pre_checkout_query=None, chat_join_request=None,
        )

        async def handler(event, data):
            calls.append("handled")
            return "ok"

        with (
            patch.object(handlers.config, "ACCESS_MODE", "open"),
            patch.object(handlers.db, "get_user_language", return_value=None),
            patch.object(handlers.db, "is_approved", return_value=True),
            patch.object(handlers, "_capture_profile", lambda user: None),
        ):
            result = await handlers.AccessGate()(handler, event, {})
            assert result is None and not calls
            assert message.answers and "Choose your language" in message.answers[0][0]
            markup = message.answers[0][1]["reply_markup"]
            assert {b.callback_data for row in markup.inline_keyboard for b in row} == {
                "lang:ru", "lang:en", "lang:zh"
            }
            message.text = "/language"
            result = await handlers.AccessGate()(handler, event, {})
            assert result == "ok" and calls == ["handled"]

    asyncio.run(scenario())


def provider_language_instructions():
    import i18n

    for language, needle in (
        ("ru", "всегда отвечай по-русски"),
        ("en", "Always write your answer in English"),
        ("zh", "始终使用简体中文回复"),
    ):
        with i18n.use_language(language):
            prompt = qwen._system("text", "")
            assert needle in prompt, (language, prompt[:300])
            # Explicit internal pipelines own their output contract. They must
            # not inherit a conflicting UI-language instruction.
            assert qwen._with_override_language("internal") == "internal"
    assert "Preserve the source" in qwen._OCR_SYSTEM
    assert "never translate" in qwen._OCR_SYSTEM


def miniapp_language_rendering():
    expected = {
        "en": "Choose a chat or write a message",
        "zh": "选择聊天或发送消息",
    }
    for language, text in expected.items():
        page = webapp._render_i18n(
            webapp.CHATS_PAGE, language, TABS="", BODY="", TOKEN="token",
            VIEW="1", CUR="1", LASTID="0",
        )
        assert text in page, language
        assert "Private chats" in page if language == "en" else "私人聊天" in page
        assert "id=\"memoryinput\"" in page and "saveMemory()" in page
        assert "__H_" not in page and "__I18N__" not in page and "__TABS__" not in page
        assert "aurora" not in page and "initDodge" not in page
        for russian in ("Выберите чат", "Память", "Новый", "Изменить", "Поделиться"):
            assert russian not in page, (language, russian)


def miniapp_language_routes():
    from unittest.mock import patch
    from aiohttp.test_utils import TestClient, TestServer

    async def scenario():
        token = "language-token"
        values = {UID: None}

        def get_language(uid):
            return values.get(uid)

        def set_language(uid, language):
            values[uid] = language

        with (
            patch.object(webapp, "chats_token_uid", return_value=UID),
            patch.object(webapp.db, "get_user_language", side_effect=get_language),
            patch.object(webapp.db, "set_language", side_effect=set_language),
            patch.object(webapp, "_chats_body", return_value=("", "", 1, 1, 0)),
        ):
            app = webapp.build_app()
            server = TestServer(app)
            await server.start_server()
            client = TestClient(server)
            first = await (await client.get(f"/chats/{token}")).text()
            assert "Выберите язык интерфейса" in first and "/language/en" in first
            changed = await client.get(f"/chats/{token}/language/en", allow_redirects=False)
            assert changed.status in (302, 303, 307, 308)
            assert values[UID] == "en"
            page = await (await client.get(f"/chats/{token}")).text()
            assert "Choose a chat or write a message" in page
            await client.close()
            await server.close()

    asyncio.run(scenario())


def agent_mode_uses_terra():
    """Agent mode uses only its dedicated Terra route, not user tiers."""
    import agent as agent_mod

    old_run = agent_mod._run_agent
    old_language = agent_mod.db.get_user_language
    seen = []

    async def fake_run(prompt, history, tier, user_id):
        seen.append(tier)
        return "ok", []

    agent_mod._run_agent = fake_run
    agent_mod.db.get_user_language = lambda uid: "ru"
    try:
        result = asyncio.run(agent_mod.run_agent("short tool request", [], "flash", UID))
        assert result == ("ok", [])
        assert seen == ["agent"], seen
        route = qwen.provider_chain("agent")
        assert len(route) == 1, route
        assert route[0][0] == "https://cheaptoken.ru/v1", route
        assert route[0][2] == "gpt-6.1-terra", route
        assert route[0][3] == "cheaptoken-agent", route
        assert qwen.provider_chain("flash")[0][2] == "deepseek-v4.1-flash-1214"
        assert qwen.provider_chain("neon")[0][2] == "qwen4-max"
        assert qwen.provider_chain("carbon")[0][2] == "grok-4.7"
        assert agent_mod._t_calc("6*7", {}) == "42"
    finally:
        agent_mod._run_agent = old_run
        agent_mod.db.get_user_language = old_language


def agent_terra_tool_cycle():
    """Terra tool call executes locally, then the same route returns the answer."""
    import agent as agent_mod
    from unittest.mock import patch

    terra = ("https://agent.invalid/v1", "agent-key", "gpt-6.1-terra", "cheaptoken-agent")
    calls = []

    class Response:
        status_code = 200
        text = "synthetic"
        headers = {}

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers, **kwargs):
            calls.append((url, json))
            if len(calls) == 1:
                return Response({"choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [{
                        "id": "call-1", "type": "function",
                        "function": {"name": "calculate", "arguments": '{"expr":"6*7"}'},
                    }],
                }}]})
            return Response({"choices": [{"message": {"content": "AGENT_OK"}}]})

    old_cooldown = qwen._PROV_COOLDOWN.copy()
    with (
        patch.object(agent_mod.httpx, "AsyncClient", Client),
        patch.object(agent_mod.db, "get_memory", return_value=""),
        patch.object(qwen, "healthy_chain", return_value=[terra]),
    ):
        qwen._PROV_COOLDOWN.clear()
        try:
            result, steps = asyncio.run(agent_mod._run_agent("calculate", [], "agent", UID))
        finally:
            qwen._PROV_COOLDOWN.clear()
            qwen._PROV_COOLDOWN.update(old_cooldown)

    assert result == "AGENT_OK", result
    assert len(calls) == 2, calls
    assert all(url == "https://agent.invalid/v1/chat/completions" for url, _ in calls)
    assert all(payload["model"] == "gpt-6.1-terra" for _, payload in calls)
    assert all("tools" in payload for _, payload in calls)
    tool_messages = [m for m in calls[1][1]["messages"] if m.get("role") == "tool"]
    assert tool_messages == [{"role": "tool", "tool_call_id": "call-1", "content": "42"}], tool_messages
    assert steps and "42" in steps[-1], steps


def agent_fixed_route_finalization():
    """A failed Terra agent call never falls through; finalization has no tools."""
    import agent as agent_mod

    old_client = agent_mod.httpx.AsyncClient
    old_healthy = qwen.healthy_chain
    old_memory = agent_mod.db.get_memory
    old_cooldown = qwen._PROV_COOLDOWN.copy()
    terra = ("https://cheaptoken.ru/v1", "test-agent", "gpt-6.1-terra", "cheaptoken-agent")
    calls = []

    class Response:
        def __init__(self, status_code, payload=None, text=""):
            self.status_code = status_code
            self._payload = payload or {}
            self.text = text
            self.headers = {}

        def json(self):
            return self._payload

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers, **kwargs):
            calls.append((url, json))
            if "tools" in json:
                return Response(400, text="synthetic failure")
            return Response(200, {"choices": [{"message": {"content": "FINAL"}}]})

    agent_mod.httpx.AsyncClient = Client
    qwen.healthy_chain = lambda tier: [terra]
    agent_mod.db.get_memory = lambda uid: ""
    try:
        history = [{"role": "user", "content": str(i)} for i in range(12)]
        result, steps = asyncio.run(agent_mod._run_agent("test", history, "agent", UID))
    finally:
        agent_mod.httpx.AsyncClient = old_client
        qwen.healthy_chain = old_healthy
        agent_mod.db.get_memory = old_memory
        qwen._PROV_COOLDOWN.clear()
        qwen._PROV_COOLDOWN.update(old_cooldown)

    assert result == "FINAL", result
    assert len(calls) == 2, calls
    assert all(url == "https://cheaptoken.ru/v1/chat/completions" for url, _ in calls)
    assert all(payload["model"] == "gpt-6.1-terra" for _, payload in calls)
    assert all("reasoning_effort" not in payload for _, payload in calls)
    assert "tools" in calls[0][1] and "tools" not in calls[1][1]
    assert len(calls[0][1]["messages"]) == 10, calls[0][1]["messages"]
    assert [m["content"] for m in calls[0][1]["messages"][1:-1]] == [str(i) for i in range(4, 12)]


# ------------------------------------------------------------- audit 17.12


def panel_token_lifecycle():
    """Both panel-token caches expire together and refresh a stale cached link."""
    from unittest.mock import patch

    old_chats = webapp._CHATS_TOKENS.copy()
    old_uid = webapp._UID_TOKENS.copy()
    now = [1_000_000.0]
    webapp._CHATS_TOKENS.clear()
    webapp._UID_TOKENS.clear()
    try:
        with patch.object(webapp.time, "time", side_effect=lambda: now[0]):
            token = webapp._uid_token(UID)
            assert webapp.chats_token_uid(token) == UID
            assert webapp._uid_token(UID) == token
            now[0] += webapp.CHATS_TOKEN_TTL - 1
            assert webapp._uid_token(UID) == token
            now[0] += 2
            replacement = webapp._uid_token(UID)
            assert replacement != token
            assert webapp.chats_token_uid(token) is None
            assert webapp.chats_token_uid(replacement) == UID
    finally:
        webapp._CHATS_TOKENS.clear()
        webapp._CHATS_TOKENS.update(old_chats)
        webapp._UID_TOKENS.clear()
        webapp._UID_TOKENS.update(old_uid)


def initdata_signature_and_expiry():
    """Telegram initData requires a valid signature and a fresh auth_date."""
    import hashlib
    import hmac
    import json
    from unittest.mock import patch
    from urllib.parse import urlencode

    now = 1_000_000

    def signed(auth_date, uid=UID):
        pairs = {
            "auth_date": str(auth_date),
            "user": json.dumps({"id": uid}, separators=(",", ":")),
        }
        check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", b"test-bot-token", hashlib.sha256).digest()
        pairs["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        return urlencode(pairs)

    with (
        patch.object(webapp.config, "BOT_TOKEN", "test-bot-token"),
        patch.object(webapp.time, "time", return_value=now),
    ):
        assert webapp._initdata_uid_raw(signed(now - 10)) == UID
        assert webapp._initdata_uid_raw(signed(now - webapp.INITDATA_TTL - 1)) is None
        assert webapp._initdata_uid_raw(signed(now + 61)) is None
        assert webapp._initdata_uid_raw(signed(now) + "x") is None


def answer_split_limits():
    """Long prose, code, entities and truncation notices stay below Telegram's limit."""
    plain = "word & <tag> " * 1800
    parts = handlers.split_llm_answer(plain, max_parts=12)
    assert len(parts) > 1
    assert all(len(part) <= handlers.HTML_LIMIT for part in parts), [len(p) for p in parts]
    entity = r"&(?:#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);"
    assert all(not re.search(r"&(?!" + entity[1:] + ")", part) for part in parts)

    code = "```python\n" + ("value = '<&>'\n" * 900) + "```"
    code_parts = handlers.split_llm_answer(code, max_parts=12)
    assert len(code_parts) > 1
    assert all(len(part) <= handlers.HTML_LIMIT for part in code_parts)
    assert all(part.count("<pre>") == part.count("</pre>") for part in code_parts)
    assert all(part.count("<code") == part.count("</code>") for part in code_parts)

    truncated = handlers.split_llm_answer("z" * 50000, max_parts=2)
    assert len(truncated) == 2
    assert all(len(part) <= handlers.HTML_LIMIT for part in truncated)
    assert "ответ сокращён" in truncated[-1]


def dead_panel_callback_removed():
    source = open("handlers.py", encoding="utf-8").read()
    assert "cb_chatstab" not in source
    assert 'F.data == "chatstab"' not in source
    import i18n
    i18n.validate_catalog()
    assert not any(key.startswith("chat_panel.") for key in i18n.TRANSLATIONS["ru"])


def panel_messages_plain_and_cursor():
    """Switching chats resets the poll cursor and never markdown-renders user text."""
    from unittest.mock import patch
    from aiohttp.test_utils import TestClient, TestServer

    async def scenario():
        token = webapp.chats_token_create(UID)
        row = {"id": 1, "user_id": UID, "title": "test"}
        messages = [{
            "id": 42, "role": "user", "content": "**plain** <text>",
            "time": "12:00",
        }]
        with (
            patch.object(webapp.db, "get_chat", return_value=row),
            patch.object(webapp.db, "chat_messages", return_value=messages),
            patch.object(webapp.db, "get_user_language", return_value="ru"),
        ):
            app = webapp.build_app()
            server = TestServer(app)
            await server.start_server()
            client = TestClient(server)
            try:
                response = await client.get(f"/chats/{token}/messages?chat_id=1")
                data = await response.json()
                assert response.status == 200
                assert data["last_id"] == 42
                assert "**plain** &lt;text&gt;" in data["html"], data["html"]
                assert "<b>plain</b>" not in data["html"]
            finally:
                await client.close()
                await server.close()
                webapp._CHATS_TOKENS.pop(token, None)

    asyncio.run(scenario())


def answer_format_contract_all_languages():
    """Chat, media executor and agent prompts share the disciplined format rule."""
    import agent as agent_mod
    import i18n

    for language in ("ru", "en", "zh"):
        with i18n.use_language(language):
            assert i18n.t("provider.answer_format", language) in qwen._system("text", "")
            assert i18n.t("provider.answer_format", language) in qwen._media_executor_system()
            assert i18n.t("agent.answer_format", language) in agent_mod._system_prompt()


def answer_trailing_whitespace_cleanup():
    """Markdown hard-break spaces are removed without changing code blocks."""
    import handlers

    rendered = handlers.split_llm_answer("1. Выполнено  \n2. Результат: 42\t\n")[0]
    assert "  \n" not in rendered
    assert "\t\n" not in rendered
    assert "1. Выполнено\n2. Результат: 42" in rendered

    code = handlers.split_llm_answer("```python\nx = 1  \ny = 2\n```")[0]
    assert "x = 1  \ny = 2" in code


def answer_quality_contract_all_languages():
    """Provider and agent prompts require clean, clear, non-repetitive answers."""
    import i18n

    required_terms = {
        "ru": ("орфографию", "лишних знаков", "объясняй"),
        "en": ("spelling", "stray characters", "explain"),
        "zh": ("拼写", "多余符号", "解释"),
    }
    for language in ("ru", "en", "zh"):
        combined = (
            i18n.t("provider.answer_format", language)
            + " "
            + i18n.t("agent.answer_format", language)
        )
        for term in required_terms[language]:
            assert term in combined, (language, term)


def agent_retry_uses_same_fixed_route():
    """A transient agent gateway failure retries only the same Terra route."""
    import agent as agent_mod
    from unittest.mock import patch

    terra = ("https://agent.invalid/v1", "agent-key", "gpt-6.1-terra", "cheaptoken-agent")
    calls = []
    usage_calls = []

    def record_usage(base, payload, data):
        usage_calls.append((base, payload["model"], data.get("usage", {}).get("total_tokens")))

    class Response:
        def __init__(self, status, payload=None):
            self.status_code = status
            self._payload = payload or {}
            self.text = "synthetic"
            self.headers = {}

        def json(self):
            return self._payload

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers, **kwargs):
            calls.append((url, json))
            if len(calls) == 1:
                return Response(503)
            return Response(200, {
                "choices": [{"message": {"content": "RETRY OK"}}],
                "usage": {"total_tokens": 31},
            })

    async def no_sleep(_seconds):
        return None

    old_cooldown = qwen._PROV_COOLDOWN.copy()
    with (
        patch.object(agent_mod.httpx, "AsyncClient", Client),
        patch.object(agent_mod.asyncio, "sleep", new=no_sleep),
        patch.object(agent_mod.db, "get_memory", return_value=""),
        patch.object(qwen, "healthy_chain", return_value=[terra]),
    ):
        qwen._PROV_COOLDOWN.clear()
        try:
            with patch.object(qwen, "_record_api_usage", record_usage):
                result, _steps = asyncio.run(agent_mod._run_agent("test", [], "agent", UID))
        finally:
            qwen._PROV_COOLDOWN.clear()
            qwen._PROV_COOLDOWN.update(old_cooldown)
    assert result == "RETRY OK", result
    assert usage_calls == [("https://agent.invalid/v1", "gpt-6.1-terra", 31)], usage_calls
    assert len(calls) == 2, calls
    assert all(url == "https://agent.invalid/v1/chat/completions" for url, _ in calls)
    assert all(payload["model"] == "gpt-6.1-terra" for _, payload in calls)
    assert all("reasoning_effort" not in payload for _, payload in calls)


def agent_malformed_response_forced_final():
    """Malformed tool response reaches tool-free finalization on the same Terra route."""
    import agent as agent_mod
    from unittest.mock import patch

    terra = ("https://agent.invalid/v1", "agent-key", "gpt-6.1-terra", "cheaptoken-agent")
    calls = []
    usage_calls = []

    def record_usage(base, payload, data):
        usage_calls.append((base, payload["model"], data.get("usage", {}).get("total_tokens")))

    class Response:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload
            self.text = "synthetic"
            self.headers = {}

        def json(self):
            return self._payload

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers, **kwargs):
            calls.append((url, json))
            if "tools" in json:
                return Response({"choices": [], "usage": {"total_tokens": 13}})
            return Response({
                "choices": [{"message": {"content": "FORCED OK"}}],
                "usage": {"total_tokens": 17},
            })

    async def no_sleep(_seconds):
        return None

    old_cooldown = qwen._PROV_COOLDOWN.copy()
    with (
        patch.object(agent_mod.httpx, "AsyncClient", Client),
        patch.object(agent_mod.asyncio, "sleep", new=no_sleep),
        patch.object(agent_mod.db, "get_memory", return_value=""),
        patch.object(qwen, "healthy_chain", return_value=[terra]),
    ):
        qwen._PROV_COOLDOWN.clear()
        try:
            with patch.object(qwen, "_record_api_usage", record_usage):
                result, _steps = asyncio.run(agent_mod._run_agent("test", [], "agent", UID))
        finally:
            qwen._PROV_COOLDOWN.clear()
            qwen._PROV_COOLDOWN.update(old_cooldown)
    assert result == "FORCED OK", result
    assert usage_calls == [
        ("https://agent.invalid/v1", "gpt-6.1-terra", 13),
        ("https://agent.invalid/v1", "gpt-6.1-terra", 17),
    ], usage_calls
    assert len(calls) == 2, calls
    assert "tools" in calls[0][1] and "tools" not in calls[1][1]
    assert all(payload["model"] == "gpt-6.1-terra" for _, payload in calls)
    assert all("reasoning_effort" not in payload for _, payload in calls)


def provider_transport_errors_are_wrapped():
    """Invalid JSON and stream network failures become ProviderError."""
    import httpx
    from unittest.mock import patch

    class BadResponse:
        status_code = 200
        headers = {}
        text = "not json"

        def json(self):
            raise ValueError("bad json")

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return BadResponse()

    with patch.object(qwen.httpx, "AsyncClient", Client):
        try:
            asyncio.run(qwen._post_chat("https://fixed.invalid", "key", {}))
        except qwen.ProviderError:
            pass
        else:
            raise AssertionError("invalid JSON escaped as a non-provider exception")

    route = ("https://fixed.invalid", "key", "fixed-model", "cheaptoken")

    async def broken_stream(*args, **kwargs):
        if False:
            yield ""
        raise httpx.HTTPError("synthetic network failure")

    old_cooldown = qwen._PROV_COOLDOWN.copy()
    with (
        patch.object(qwen, "_post_chat_stream", broken_stream),
        patch.object(qwen, "healthy_chain", return_value=[route]),
    ):
        qwen._PROV_COOLDOWN.clear()
        try:
            try:
                asyncio.run(qwen.chat_stream("test", tier="neon"))
            except qwen.ProviderError:
                pass
            else:
                raise AssertionError("stream network error was not wrapped")
        finally:
            qwen._PROV_COOLDOWN.clear()
            qwen._PROV_COOLDOWN.update(old_cooldown)


# ------------------------------------------------------------- run
def minimal_menu_and_commands():
    import commands

    menu = handlers.main_menu("en")
    buttons = [b for row in menu.inline_keyboard for b in row]
    assert len(buttons) == 5, [b.text for b in buttons]
    assert [b.callback_data for b in buttons] == [
        "mode:auto", "mode:agent", "models", "menu:new", "menu:cancel",
    ]
    names = [c.command for c in commands.make_commands("en")]
    assert "cancel" not in names and "new" in names and "language" in names
    assert "services" in names
    admin_names = [c.command for c in commands.make_commands("en", admin=True)]
    assert admin_names.count("services") == 1


def unified_chat_auto_routing():
    cases = {
        "Привет, как дела?": "text",
        "Напиши стих": "text",
        "Напиши Python-функцию для сложения": "code",
        "Сделай сайт-визитку": "code",
        "Напиши код на Python": "code",
        "Debug this function": "code",
        "Нарисуй кота": "image",
        "Сгенерируй логотип": "image",
    }
    for prompt, expected in cases.items():
        assert handlers._auto_mode(prompt) == expected, prompt
    assert handlers._auto_mode("перерисуй это фото", photo=True) == "image"
    assert handlers._auto_mode("что на этом фото?", photo=True) == "text"
    assert handlers._auto_mode("сделай четче", image_context=True) == "image"
    assert handlers._auto_mode("сделай четче") == "text"
    assert handlers._auto_mode("исправь ошибку в Python", image_context=True) == "code"

    src = open("handlers.py", encoding="utf-8").read()
    assert 'mode = data.get("mode") or "auto"' in src
    assert "mode = _auto_mode(prompt, image_context=image_context)" in src
    assert 'mode = "auto" if requested_mode in ("text", "code", "image") else requested_mode' in src
    fallback = src[src.find("async def fallback"):]
    assert 'await state.update_data(mode="auto")' in fallback
    assert 'db.set_mode(message.from_user.id, "auto")' in fallback

    async def scenario():
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock, patch

        uid = 987654
        state = SimpleNamespace(
            get_data=AsyncMock(return_value={"mode": "auto"}),
            update_data=AsyncMock(),
        )
        status = SimpleNamespace(edit_text=AsyncMock())
        message = SimpleNamespace(
            text="", photo=None, caption=None,
            from_user=SimpleNamespace(id=uid),
            answer=AsyncMock(return_value=status),
        )
        row = {"model": "flash", "memory": "", "user_id": uid}
        with (
            patch.dict(handlers._ART_LAST, {}, clear=True),
            patch.object(handlers.db, "ensure_user", return_value=row),
            patch.object(handlers.db, "set_mode", new=Mock()),
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers, "_auto_profile", return_value=[]),
            patch.object(handlers, "_run_text_task", new=AsyncMock()) as run_text,
        ):
            for prompt, expected in (("Привет", "text"), ("Напиши код на Python", "code")):
                message.text = prompt
                run_text.reset_mock()
                await handlers.on_prompt(message, state, None)
                assert run_text.await_count == 1
                assert run_text.await_args.args[3] == expected
            state.update_data.assert_not_awaited()
            handlers.db.set_mode.assert_not_called()

    asyncio.run(scenario())


def photo_edit_chat_routing():
    """«Переделай фото…» goes to the editor, never to a mode-switch answer."""
    caption = (
        "переделай фото, этот миньон должен быть на пляже на песочке под солнцем "
        "рядом с морем под большим красивым зонтом и вокруг такие же сородичи его"
    )
    assert handlers._EDIT_CMD_RE.search(caption)
    assert handlers._auto_mode(caption, photo=True) == "image"
    assert handlers._auto_mode("что на этом фото?", photo=True) == "text"
    # A code request must not be swallowed by the broader photo-edit command.
    assert handlers._auto_mode("исправь ошибку в Python", image_context=True) == "code"

    async def scenario():
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock, patch

        uid = 987655
        row = {"model": "flash", "memory": "", "user_id": uid}
        state = SimpleNamespace(get_data=AsyncMock(return_value={"mode": "auto"}))
        message = SimpleNamespace(
            text=None,
            photo=[SimpleNamespace(file_id="photo")],
            caption=caption,
            media_group_id=None,
            from_user=SimpleNamespace(id=uid),
            answer=AsyncMock(),
        )
        with (
            patch.object(handlers.db, "ensure_user", return_value=row),
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers, "_auto_profile", return_value=[]),
            patch.object(handlers, "_try_photo_tool", new=AsyncMock(return_value=False)),
            patch.object(handlers, "_handle_photo_edit", new=AsyncMock()) as edit,
            patch.object(handlers, "_handle_photo_analysis", new=AsyncMock()) as analyze,
        ):
            await handlers.on_prompt(message, state, None)
            edit.assert_awaited_once()
            analyze.assert_not_awaited()

        # Legacy explicit Text state must not be rewritten just because the
        # text contains an image-intent phrase. Auto/Chat still routes it.
        state = SimpleNamespace(
            get_data=AsyncMock(return_value={"mode": "text"}),
            update_data=AsyncMock(),
        )
        status = SimpleNamespace(edit_text=AsyncMock())
        message = SimpleNamespace(
            text="нарисуй кота",
            photo=None,
            caption=None,
            media_group_id=None,
            from_user=SimpleNamespace(id=uid),
            answer=AsyncMock(return_value=status),
        )
        with (
            patch.object(handlers.db, "ensure_user", return_value=row),
            patch.object(handlers.db, "set_mode", new=Mock()) as set_mode,
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers, "_auto_profile", return_value=[]),
            patch.object(handlers, "_run_text_task", new=AsyncMock()) as run_text,
        ):
            await handlers.on_prompt(message, state, None)
            assert run_text.await_count == 1
            assert run_text.await_args.args[3] == "text"
            state.update_data.assert_not_awaited()
            set_mode.assert_not_called()

    asyncio.run(scenario())


def miniapp_copy_contract():
    answer = "Before\n```py\nprint('x')\n```\nAfter"
    rendered = webapp._answer_html(answer)
    assert "copyEl(this)" in rendered and "copy-code" in rendered
    message = webapp._message_html({"role": "assistant", "content": answer, "time": "12:00"})
    assert "copyAnswer(this)" in message and "answer-source" in message
    assert "print(&#x27;x&#x27;)" in message or "print('x')" in message
    page = webapp._render_i18n(
        webapp.PAGE, "en", REQUEST="question", ANSWER=rendered,
        ANSWER_SOURCE=webapp._answer_source(answer, "answer-source"),
    )
    assert "source.value" in page and "copyAll(this)" in page
    assert "document.body.innerText.replace" not in page
    assert 'type="file"' not in page and "FormData" not in page


def miniapp_pin_permission_and_reuse():
    from types import SimpleNamespace
    from unittest.mock import patch

    class FakeBot:
        def __init__(self, pinned=None, pin_error=False):
            self.pinned = pinned
            self.pin_error = pin_error
            self.sent = []
            self.pins = []
            self.unpins = []

        async def get_chat(self, uid):
            return SimpleNamespace(pinned_message=self.pinned)

        async def send_message(self, uid, text, **kwargs):
            self.sent.append((uid, text, kwargs))
            return SimpleNamespace(message_id=98 + len(self.sent))

        async def pin_chat_message(self, uid, message_id, **kwargs):
            if self.pin_error:
                raise RuntimeError("pin denied")
            self.pins.append((uid, message_id))
            self.pinned = SimpleNamespace(
                message_id=message_id, text=self.sent[-1][1]
            )
            return True

    async def scenario():
        with (
            patch.object(handlers.config, "WEBAPP_READY", True),
            patch.object(handlers.config, "PUBLIC_URL", "https://example.invalid"),
            patch.object(handlers.db, "get_user_language", return_value="en"),
        ):
            bot = FakeBot()
            assert await handlers.ensure_miniapp_pin(bot, 1001) is True
            assert len(bot.sent) == 1 and bot.pins == [(1001, 99)]
            assert bot.sent[0][2]["reply_markup"].inline_keyboard[0][0].web_app.url

            # A second reconciliation must not send another launcher.
            assert await handlers.ensure_miniapp_pin(bot, 1001) is True
            assert len(bot.sent) == 1

            # Every later /start uses the existing pin; it never sends another
            # launcher or changes the pin.
            assert await handlers.ensure_miniapp_pin(bot, 1001) is True
            assert len(bot.sent) == 1 and len(bot.pins) == 1

            # If the first attempt was blocked, the first start after
            # unblocking retries and pins the launcher successfully.
            class BlockedBot(FakeBot):
                def __init__(self):
                    super().__init__()
                    self.blocked = True

                async def get_chat(self, uid):
                    if self.blocked:
                        raise RuntimeError("bot is blocked")
                    return await super().get_chat(uid)

                async def send_message(self, uid, text, **kwargs):
                    if self.blocked:
                        raise RuntimeError("bot is blocked")
                    return await super().send_message(uid, text, **kwargs)

            blocked = BlockedBot()
            assert await handlers.ensure_miniapp_pin(blocked, 1004) is False
            blocked.blocked = False
            assert await handlers.ensure_miniapp_pin(blocked, 1004) is True
            assert await handlers.ensure_miniapp_pin(blocked, 1004) is True
            assert len(blocked.sent) == 1 and len(blocked.pins) == 1

            denied = FakeBot(pin_error=True)
            assert await handlers.ensure_miniapp_pin(denied, 1002) is False
            assert denied.pins == []

            # /start and bot startup must not request a fresh launcher.
            handler_src = open("handlers.py", encoding="utf-8").read()
            start_src = handler_src[
                handler_src.find("async def cmd_start"):
                handler_src.find("async def cmd_new")
            ]
            assert "ensure_miniapp_pin(bot, uid)" in start_src
            assert "force=True" not in start_src
            assert "pin_miniapp_for_users" not in open("bot.py", encoding="utf-8").read()

    asyncio.run(scenario())


def fallback_ignores_service_messages():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    async def scenario():
        state = SimpleNamespace(clear=AsyncMock())
        service = SimpleNamespace(
            photo=None,
            text=None,
            pinned_message=SimpleNamespace(message_id=1),
            answer=AsyncMock(),
        )
        await handlers.fallback(service, state)
        service.answer.assert_not_awaited()
        state.clear.assert_not_awaited()

        other = SimpleNamespace(
            photo=None,
            text=None,
            from_user=SimpleNamespace(id=1001),
            answer=AsyncMock(),
        )
        with patch.object(handlers, "_language_for", return_value="ru"):
            await handlers.fallback(other, state)
        assert other.answer.await_count == 1

    asyncio.run(scenario())


def miniapp_secondary_panels():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    from aiohttp.test_utils import TestClient, TestServer

    async def scenario():
        with TemporaryDirectory() as directory:
            base = Path(directory) / str(UID)
            (base / "nested").mkdir(parents=True)
            (base / "index.html").write_text("<h1>site</h1>", encoding="utf-8")
            (base / "nested" / "a.txt").write_text("agent file", encoding="utf-8")
            with (
                patch.object(webapp, "_panel_workspace", return_value=base),
                patch.object(
                    webapp, "chats_token_uid",
                    side_effect=lambda token: UID if token == "panel-token" else None,
                ),
                patch.object(
                    webapp.db_helpers, "list_user_settings",
                    return_value={"github_pat": "do-not-expose"},
                ),
                patch.object(webapp.db_helpers, "ensure_site_token", return_value="site-token"),
                patch.object(webapp.config, "PUBLIC_URL", "https://example.invalid"),
            ):
                app = webapp.build_app()
                server = TestServer(app)
                await server.start_server()
                client = TestClient(server)
                try:
                    response = await client.get("/chats/panel-token/files")
                    payload = await response.json()
                    assert response.status == 200
                    assert {item["name"] for item in payload["files"]} == {"index.html", "nested/a.txt"}
                    assert payload["site_url"] == "/site/site-token"
                    download = await client.get("/chats/panel-token/files/nested/a.txt")
                    assert download.status == 200 and await download.text() == "agent file"
                    archive = await client.get("/chats/panel-token/files.zip")
                    assert archive.status == 200 and (await archive.read()).startswith(b"PK")
                    services = await client.get("/chats/panel-token/services")
                    service_payload = await services.json()
                    assert services.status == 200
                    assert service_payload["services"][0]["linked"] is True
                    assert "do-not-expose" not in await services.text()
                    assert (await client.get("/chats/bad/files")).status == 404
                    assert webapp._safe_panel_file(UID, "../secret.txt") is None
                finally:
                    await client.close()
                    await server.close()

    asyncio.run(scenario())


# ------------------------------------------------------- optional GitHub + UI
class _OfferState:
    def __init__(self):
        self.current = None
        self.data = {}

    async def clear(self):
        self.current = None
        self.data = {}

    async def set_state(self, value):
        self.current = value

    async def update_data(self, **values):
        self.data.update(values)

    async def get_data(self):
        return dict(self.data)


class _OfferMessage:
    def __init__(self, uid):
        self.from_user = type("User", (), {"id": uid})()
        self.chat = type("Chat", (), {"id": uid})()
        self.message_id = 7001
        self.text = ""
        self.edits = []
        self.answers = []
        self.deleted = False

    async def edit_text(self, text, reply_markup=None):
        self.edits.append((text, reply_markup))

    async def answer(self, text, reply_markup=None):
        self.answers.append((text, reply_markup))
        return self

    async def delete(self):
        self.deleted = True


class _OfferCallback:
    def __init__(self, uid, data):
        self.from_user = type("User", (), {"id": uid})()
        self.data = data
        self.message = _OfferMessage(uid)
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


def _callback_values(kb):
    return [
        button.callback_data
        for row in kb.inline_keyboard for button in row
        if button.callback_data
    ]


def agent_github_offer_flow():
    """The offer is per explicit Agent selection, never a blocking prompt."""
    import inspect
    from unittest.mock import patch

    class OfferBot:
        def __init__(self):
            self.edits = []

        async def edit_message_text(self, **kwargs):
            self.edits.append(kwargs)

    async def scenario():
        state = _OfferState()
        cb = _OfferCallback(990001, "mode:agent")
        with (
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers.db, "set_mode"),
            patch.object(handlers, "_github_linked", return_value=False),
        ):
            await handlers.cb_mode(cb, state)
            assert state.current == handlers.Wait.prompt
            assert state.data["mode"] == "agent"
            assert state.data["agent_github_prompt"] is True
            first_kb = cb.message.edits[-1][1]
            assert "agent:github_link" in _callback_values(first_kb)
            assert "agent:github_continue" in _callback_values(first_kb)
            bot = OfferBot()
            await handlers._dismiss_agent_github_offer(cb.message, state, bot)
            assert state.data["agent_github_prompt"] is False
            assert bot.edits[0]["message_id"] == 7001
            assert "agent:github_link" not in _callback_values(bot.edits[0]["reply_markup"])
            # A second explicit selection offers it again, as requested.
            await handlers.cb_mode(cb, state)
            assert len(cb.message.edits) == 2
            assert "agent:github_link" in _callback_values(cb.message.edits[-1][1])

        with (
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers.db, "set_mode"),
            patch.object(handlers, "_github_linked", return_value=True),
        ):
            await handlers.cb_mode(cb, state)
            assert "agent:github_link" not in _callback_values(cb.message.edits[-1][1])

        link_state = _OfferState()
        link_state.data["mode"] = "agent"
        link_cb = _OfferCallback(990001, "agent:github_link")
        with (
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers, "_github_linked", return_value=False),
        ):
            await handlers.cb_agent_github_link(link_cb, link_state)
        assert link_state.current == handlers.ServiceToken.input
        assert link_state.data["return_to_agent"] is True
        buttons = [b for row in link_cb.message.edits[-1][1].inline_keyboard for b in row]
        assert any(b.url == handlers.GITHUB_TOKEN_URL for b in buttons)
        with (
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers.db, "set_mode"),
        ):
            await handlers.cb_agent_github_continue(link_cb, link_state)
        assert link_state.current == handlers.Wait.prompt
        assert link_state.data["mode"] == "agent"

    asyncio.run(scenario())
    source = inspect.getsource(handlers.on_prompt)
    assert "agent.github_prompt" not in source
    assert "agent:github_link" not in source, "normal Agent messages must not re-offer GitHub"
    assert "_dismiss_agent_github_offer" in source


def github_token_restores_agent():
    """A verified PAT closes the input flow and resumes the originating Agent."""
    from types import SimpleNamespace
    from unittest.mock import patch

    async def scenario():
        state = _OfferState()
        state.current = handlers.ServiceToken.input
        state.data = {
            "service": "github", "return_to_agent": True, "mode": "agent",
            "agent_github_prompt": True, "agent_github_prompt_message_id": 7001,
        }
        message = _OfferMessage(990002)
        message.text = "test-token"
        edits = []

        async def edit_message_text(**kwargs):
            edits.append(kwargs)

        message.bot = SimpleNamespace(edit_message_text=edit_message_text)
        response = SimpleNamespace(status_code=200, json=lambda: {"login": "octocat"})
        with (
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers.httpx, "get", return_value=response),
            patch.object(handlers.db_helpers, "set_user_setting") as save,
            patch.object(handlers.db, "set_mode") as set_mode,
        ):
            await handlers.on_service_token(message, state)
        save.assert_called_once_with(990002, "github_pat", "test-token")
        set_mode.assert_called_once_with(990002, "agent")
        assert state.current == handlers.Wait.prompt
        assert state.data["mode"] == "agent"
        assert state.data["agent_github_prompt"] is False
        assert edits and edits[0]["message_id"] == 7001
        assert "agent:github_link" not in _callback_values(edits[0]["reply_markup"])
        assert message.deleted
        answer = message.answers[-1][0]
        assert "GitHub" in answer and "Агент" in answer
        assert "test-token" not in answer

    asyncio.run(scenario())

    async def cancel_scenario():
        state = _OfferState()
        state.current = handlers.ServiceToken.input
        state.data = {
            "service": "github", "return_to_agent": True,
            "agent_github_prompt": True, "agent_github_prompt_message_id": 7001,
        }
        message = _OfferMessage(990003)
        edits = []

        async def edit_message_text(**kwargs):
            edits.append(kwargs)

        message.bot = SimpleNamespace(edit_message_text=edit_message_text)
        with (
            patch.object(handlers, "_language_for", return_value="ru"),
            patch.object(handlers.db, "get_user_language", return_value="ru"),
            patch.object(handlers.db, "set_mode"),
        ):
            await handlers.cmd_cancel(message, state)
        assert edits and edits[0]["message_id"] == 7001
        assert state.current == handlers.Wait.prompt
        assert state.data["mode"] == "agent"
        assert state.data["agent_github_prompt"] is False

    asyncio.run(cancel_scenario())


def help_command_guide():
    import commands
    import inspect

    assert "help" in [cmd.command for cmd in commands.make_commands("ru")]
    assert "help" in [cmd.command for cmd in commands.make_commands("en")]
    for language in ("ru", "en", "zh"):
        guide = __import__("i18n").t("guide.text", language)
        assert "/help" in guide and "GitHub" in guide
        assert " آنجا" not in guide
    assert "guide.text" in inspect.getsource(handlers.cmd_help)


def miniapp_translucent_pill_ui():
    page = asyncio.run(_page())
    assert 'class="brand dynamic-island"' in page
    assert "<span>Отправить</span>" in page
    assert "border-radius:999px" in page
    assert ".navbtn,.tab,#switch,#chatbar button" in page
    assert "border-radius:14px" in page
    assert "#chatbar button{min-height:46px" in page
    assert "grid-template-columns:repeat(4,minmax(0,1fr));gap:2px" in page
    assert "box-shadow:inset 0 -1px 0 rgba(167,139,250,.65)" in page
    assert "#sendbtn{min-width:58px;height:50px" in page
    assert "background:rgba(96,165,250,.035)" in page
    assert "background:var(--nav-soft,rgba(167,139,250,.10))" in page
    assert "#chatsnav{--nav-soft:rgba(251,146,60,.10)" in page
    assert "width:max-content;max-width:100%;margin:0 auto" in page
    assert "gap:5px;flex:0 0 auto" in page
    assert "#chatbar button:nth-child(1){background:rgba(34,211,238,.10)" in page
    assert "#chatbar button:nth-child(4){background:rgba(45,212,191,.10)" in page
    assert "rgba(18,20,26,.72)" in page
    assert "#appbar{width:100%;max-width:860px" in page
    assert "background:transparent;border:0;border-radius:0" in page
    assert "linear-gradient(135deg,rgba(35,31,48,.94)" in page
    assert "box-shadow:0 8px 24px" in page
    assert page.rfind(".brandtext{display:block}") > page.rfind(".brandtext{display:none}")
    assert page.rfind("#chatbar button span{display:block}") > page.rfind("#chatbar button span{display:none}")


def miniapp_scroll_header():
    """Scroll down hides navigation; scroll up restores it, brand stays put."""
    page = asyncio.run(_page())
    assert "#appbar.header-collapsed .nav{max-height:0" in page
    assert "#appbar.header-collapsed .brand{margin:0 auto}" in page
    assert 'id="chatcontrols"' in page
    assert "#appbar.header-collapsed ~ #chatview #chatcontrols{grid-template-rows:0fr" in page
    assert "transition:grid-template-rows .55s cubic-bezier(.4,0,.2,1)" in page
    assert "opacity .36s cubic-bezier(.4,0,.2,1)" in page
    assert "transition:max-height .50s cubic-bezier(.4,0,.2,1)" in page
    assert "#appbar.header-collapsed .nav{display:none}" not in page
    assert "_scrollBody.addEventListener('scroll'" in page
    assert "delta>0&&top>64" in page and "delta<0" in page
    assert "_setHeaderCollapsed(false)" in page


def miniapp_chat_bubbles():
    """User requests and ARMANI answers keep distinct bubble identities."""
    user = webapp._message_html({"role": "user", "content": "Вопрос", "time": "12:00"})
    assistant = webapp._message_html({"role": "assistant", "content": "Ответ", "time": "12:01"})
    assert "msg user" in user and "msghead" in user
    assert "msg assistant" in assistant and "msg-avatar" in assistant
    assert "ARMANI AI" in assistant and "copyAnswer(this)" in assistant
    assert 'font-family="Georgia, serif"' in assistant and ">A</text>" in assistant
    assert ">AI</text>" not in assistant
    assert "M8 6v36M40 6v36" in assistant
    assert "M24 43 5 7h38L24 43Z" not in assistant
    page = asyncio.run(_page())
    assert 'font-family="Georgia, serif"' in page
    assert "M24 43 5 7h38L24 43Z" not in page
    assert "M12 3 3 20h18L12 3Z" not in page
    assert "M8 6v36M40 6v36" in page
    assert "#body .msg.user" in page and "#body .msg.assistant" in page
    assert "#chatbar button{min-height:46px" in page
    assert "#chatsnav{--nav:#fb923c" in page
    assert "rgba(34,211,238,.16)" in page and "rgba(167,139,250,.20)" in page
    assert "border-bottom-right-radius:7px" in page
    assert "border-bottom-left-radius:7px" in page
    assert "msg empty-state" in page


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
    ("промпт: без устаревшей подсказки выбирать режим", prompt_rule8_honest),
    ("личность бота + референс-аватар в картинках", bot_identity_in_image_pipeline),
    ("пул: фиксированные маршруты neon/carbon/flash", fixed_route_mapping),
    ("модель: Flash → DeepSeek V4.1 Flash 1214 на том же CheapToken ключе", deepseek_flash_1214_route),
    ("пул: сбой не вызывает fallback", fixed_routes_no_fallback),
    ("Carbon: Grok xhigh reasoning + bounded history", carbon_grok_request_controls),
    ("admin: ключи работают без env readiness", fixed_route_admin_key_overrides),
    ("admin: /addkey fixed routes + redaction", admin_addkey_fixed_keys),
    ("agent: dedicated Terra route, user tiers unchanged", agent_mode_uses_terra),
    ("agent: Terra tool call and final answer", agent_terra_tool_cycle),
    ("agent: no fallback + tool-free finalization", agent_fixed_route_finalization),
    ("media: Flash фото прямо через DeepSeek vision", flash_photo_direct_vision),
    ("vision: Flash image_url + low reasoning budget", flash_vision_payload_controls),
    ("меню: Flash/Neon/Carbon + широкие кнопки", model_menu_labels_and_shape),
    ("меню: единый чат с авто-режимом и отдельным агентом", minimal_menu_and_commands),
    ("чат: авто-выбор текста, кода и картинки", unified_chat_auto_routing),
    ("фото: «переделай фото» не отправляет в текстовый режим", photo_edit_chat_routing),
    ("TG: память удалена, управление только в мини-апе", telegram_memory_removed),
    ("профили: username/имя/ID и постраничный запрос", profile_storage_and_users_query),
    ("middleware: сохранение Telegram-профиля", profile_capture_middleware),
    ("admin /users: список, refresh, статусы и гейт", admin_users_command),
    ("автопамять: только явные сведения пользователя", explicit_self_fact_extraction),
    ("автопамять: Telegram факт доступен в текущем ответе", telegram_auto_memory_current_turn),
    ("мини-ап: authenticated редактирование/очистка памяти", memory_api_edit_and_auth),
    ("мини-ап: /send сохраняет чат, IDs и автопамять", miniapp_chat_send_preserved),
    ("Carbon: пароль + неверный/верный код", carbon_password_flow),
    ("пустой ответ модели → ошибка без фейовера", chat_empty_answer_is_error),
    ("интент поиска («посмотри на вб»)", search_intent),
    ("vision: делёж таймаута + 2 прохода + MIME", vision_limits),
    ("vision: слепая отписка → ошибка без фейовера", vision_blind_is_error),
    ("vision: 2 прохода при общем падении", vision_retries_same_route),
    ("vision: сжатие фото ≤1280px", vision_shrink),
    ("media: видео → кадры + audio + fixed vision", media_pipeline),
    ("media: direct Flash/Neon/Carbon photo routes", media_reader_routing),
    ("учёт: persistent usage по ключу и модели", model_usage_storage),
    ("учёт: usage mapping CheapToken/CheapDev", api_usage_by_key_and_model),
    ("admin: /keys два ключа, модели и Terra", keys_report_by_key_and_model),
    ("admin: /keys missing key + history", keys_report_missing_key_and_history),
    ("admin: /keys доступ и ошибки", keys_admin_feedback),
    ("стрим: usage по ключу и модели", stream_usage_recording),
    ("стрим: обрыв SSE usage записан один раз", stream_interrupted_usage_recorded_once),
    ("санитайзер: \\text, \\%, ^{n}⁄_{m} (скрин IMG_2513)", sanitizer_latex_leaks),
    ("стрим: fixed route + живой on_chunk", chat_stream_fixed_route),
    ("стрим: обрыв середины → ProviderError", chat_stream_midstream_fail),
    ("фото: интент «реши» по tier", photo_solve_intent_re),
    ("фото: direct Flash solve; Carbon OCR→solver; Neon direct", photo_solve_routes),
    ("эскалация: сложные → fixed Carbon", hard_tier_escalation),
    ("санитайзер: стрелки/⇌/{,}/)_2 (IMG_2505)", sanitizer_chem_arrows),
    ("стрим-превью: без ** и недописанных формул", stream_preview_clean),
    ("картинка: фото с подписью/ожидание инструкции", photo_edit_routing),
    ("картинка: img2img-резерв + дословный текст", img2img_fallback),
    ("картинка: CheapToken schema + billing + edits", cheaptoken_image_request_schema),
    ("картинка: Cloudflare primary для tier/Agent + безопасный fallback", image_primary_tiers_and_fallback),
    ("картинка: итеративная правка (память контекста)", image_edit_continuity),
    ("ссылки: md→<a> + правило 9 прямых ссылок", md_links_and_direct_urls),
    ("инструменты: убрать фон → прозрачный PNG", imagetools_bg),
    ("инструменты: апскейл ×2 + гейт-интенты", imagetools_up_and_routing),
    ("альбом: буфер + композиция + выбор фото", album_multi_photo),
    ("режиссёр: мультифото-инструкция", transform_prompt_multi),
    ("image prompt director: fixed Carbon", image_prompt_director_carbon),
    ("систем-промпт: дата + актуальность (IMG_2539)", system_date_and_recency),
    ("/new чистит фото-контекст + гард вопросов + эскалация ОС", new_clears_pending_and_question_guard),
    ("панель: запрет iOS-зума + flex-лейаут", page_zoom_fix),
    ("панель: крупные кнопки, SVG, flex и poll", page_features),
    ("панель: плоский redesign + вкладка памяти", miniapp_redesign),
    ("панель: мягкий интерфейс и стрелки назад", miniapp_soft_navigation),
    ("панель: копирование ответа и блоков кода", miniapp_copy_contract),
    ("панель: Services/Files и защита токена", miniapp_secondary_panels),
    ("панель: pin только при первом старте, повтор не дублирует", miniapp_pin_permission_and_reuse),
    ("панель: service updates не дают лишнего fallback", fallback_ignores_service_messages),
    ("share-страница: фото, без плейсхолдеров", share_page_ok),
    ("фото: битые/чужие pid → 404", photo_security),
    ("БД: id реплик и chat_messages_after", db_row_ids),
    ("БД: возвращение пользователя восстанавливает существующий чат", returning_user_restores_existing_chat),
    ("вход: /start и просмотр mini-app не создают чат", returning_user_entry_points_preserve_chat),
    ("БД: явный новый чат и история без переключения", explicit_new_chat_and_targeted_history),
    ("метка «🗂 чат» в ленте", mirror_label_signature),
    ("маршруты фото зарегистрированы", photo_routes_registered),
    ("локализация: каталог RU/EN/ZH и меню", localization_catalog_and_menus),
    ("команды: startup fallback остаётся русским", command_menu_registration_defaults),
    ("команды: admin всегда на русском", admin_commands_always_russian),
    ("команды: /Language не попадает в fallback", command_filters_accept_capitalized),
    ("язык: персистентность и валидация", language_persistence),
    ("язык: обязательный первый вход", first_entry_language_gate),
    ("язык: инструкции модели и internal pipeline", provider_language_instructions),
    ("мини-ап: локализованный рендер RU/EN/ZH", miniapp_language_rendering),
    ("мини-ап: маршрут выбора языка", miniapp_language_routes),
    ("панель: единый TTL и обновление токена", panel_token_lifecycle),
    ("панель: подпись и срок initData", initdata_signature_and_expiry),
    ("ответы: лимит длинных HTML и обрезки", answer_split_limits),
    ("панель: мёртвый callback удалён", dead_panel_callback_removed),
    ("панель: plain user text и cursor при переключении", panel_messages_plain_and_cursor),
    ("формат: единый контракт во всех языках", answer_format_contract_all_languages),
    ("качество: грамотный аккуратный ответ во всех языках", answer_quality_contract_all_languages),
    ("формат: удаление лишних пробелов перед переводом строки", answer_trailing_whitespace_cleanup),
    ("агент: retry остаётся на Terra", agent_retry_uses_same_fixed_route),
    ("агент: malformed response -> tool-free Terra final", agent_malformed_response_forced_final),
    ("провайдер: JSON и stream errors обёрнуты", provider_transport_errors_are_wrapped),
    ("агент: optional GitHub offer и повтор при выборе", agent_github_offer_flow),
    ("агент: GitHub токен восстанавливает режим", github_token_restores_agent),
    ("команды: /help и инструкция пользователя", help_command_guide),
    ("панель: прозрачность, pill-кнопки и Dynamic Island", miniapp_translucent_pill_ui),
    ("мини-ап: отдельные пузыри запросов и ответов ARMANI", miniapp_chat_bubbles),
    ("мини-ап: скрытие навигации при скролле, бренд остаётся", miniapp_scroll_header),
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
