import os

from dotenv import load_dotenv

load_dotenv()

# --- Telegram ---
BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")

# --- Neon: только CheapDev, канонический OpenAI-совместимый endpoint ---
# DASHSCOPE_API_KEY остаётся legacy-именем для существующих Railway/deployment.
API_KEY: str = (
    os.getenv("CHEAPDEV_API_KEY", "").strip()
    or os.getenv("DASHSCOPE_API_KEY", "").strip()
)
TEXT_API_BASE: str = (
    os.getenv("TEXT_API_BASE", "").strip() or "https://cheapdev.ru/v1"
).rstrip("/")
# Neon always uses this exact model; no DashScope or other provider fallback.
CHEAPDEV_MODEL: str = "qwen4-max"
TEXT_MODEL: str = CHEAPDEV_MODEL

# --- Agent orchestrator: dedicated CheapToken route, independent of user tiers ---
AGENT_MODEL: str = "gpt-6.1-terra"
AGENT_BASE_URL: str = "https://cheaptoken.ru/v1"

# --- Voice transcription only (not a text-tier provider) ---
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()
GROQ_READY: bool = bool(GROQ_API_KEY)
GROQ_BASE: str = "https://api.groq.com/openai/v1"

# --- CheapToken: строгие маршруты для Flash/Carbon ---
CHEAPTOKEN_API_KEY: str = os.getenv("CHEAPTOKEN_API_KEY", "").strip()
CHEAPTOKEN_BASE_URL: str = os.getenv(
    "CHEAPTOKEN_BASE_URL", "https://cheaptoken.ru/v1"
).rstrip("/")
CHEAPTOKEN_FLASH_MODEL: str = os.getenv(
    "CHEAPTOKEN_FLASH_MODEL", "deepseek-v4.1-flash-1214"
).strip()
CHEAPTOKEN_CARBON_MODEL: str = os.getenv(
    "CHEAPTOKEN_CARBON_MODEL", "grok-4.7"
).strip()
# Image generation shares the existing CheapToken key and base URL. The old
# IMAGE_* settings remain only as part of the legacy fallback cascade.
CHEAPTOKEN_IMAGE_MODEL: str = os.getenv(
    "CHEAPTOKEN_IMAGE_MODEL", "nano-banana-3"
).strip()
CHEAPTOKEN_READY: bool = bool(CHEAPTOKEN_API_KEY)
# --- Уровни моделей (пользователь сам выбирает, сколько токенов потратить) ---
TIERS: dict = {
    "flash": {
        "label": "Flash",
        "emoji": "⚡",
        "desc": "быстрый — для повседневных вопросов",
        "mult": "×1",
        "qwen": CHEAPDEV_MODEL,
        "cheaptoken": CHEAPTOKEN_FLASH_MODEL,
        # Final fixed route: CheapToken DeepSeek V4.1 Flash 1214, no fallback.
        "pool": ["cheaptoken"],
    },
    "neon": {
        "label": "Neon",
        "emoji": "🌟",
        "desc": "умнее и креативнее — для сложных задач",
        "mult": "×2",
        # В пользовательском выборе моделей коэффициент не показываем.
        "menu_mult": "",
        # Final fixed route: cheapdev Qwen 4 Max, no fallback.
        "qwen": "qwen4-max",
        "pool": ["cheapdev"],
    },
    "carbon": {
        "label": "Carbon",
        "emoji": "🔒",
        "desc": "универсальный супер-агент: текст, анализ, инструменты и код",
        # Public CheapToken all-network catalog multiplier; key-specific billing may vary.
        "mult": "×2.04",
        # Пароль запрашивается при выборе Carbon; коэффициент в меню не показываем.
        "menu_mult": "",
        # Final fixed route: CheapToken Grok 4.7, no fallback.
        "qwen": CHEAPDEV_MODEL,
        "cheaptoken": CHEAPTOKEN_CARBON_MODEL,
        "pool": ["cheaptoken"],
    },
}
DEFAULT_TIER: str = "flash"

# --- Картинки и видео: только прямой Alibaba, отдельный ключ (появится позже) ---
IMAGE_API_KEY: str = os.getenv("IMAGE_API_KEY", "").strip()
IMAGE_API_BASE: str = os.getenv(
    "IMAGE_API_BASE", "https://dashscope-intl.aliyuncs.com"
).rstrip("/")
IMAGE_MODEL: str = os.getenv("IMAGE_MODEL", "qwen-image")

# --- Оплата видео ---

# --- Доступ: open (всем) / private (white-list + код-приглашение) ---
ACCESS_MODE: str = os.getenv("ACCESS_MODE", "private").strip().lower()
INVITE_CODE: str = os.getenv("INVITE_CODE", "").strip()
# Тихий режим: чужие не получают НИКАКОГО ответа (бот для них выглядит мёртвым)
ACCESS_SILENT: bool = os.getenv("ACCESS_SILENT", "true").strip().lower() in ("1", "true", "yes")

# --- Доступ к Carbon ---
# Задаётся в Railway как CARBON_PASSWORD. Пустое значение = Carbon закрыт.
CARBON_PASSWORD: str = os.getenv("CARBON_PASSWORD", "").strip()

# --- Админы ---
ADMIN_IDS: set[int] = {
    int(x)
    for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
    if x.isdigit()
}

# --- База данных ---
DB_PATH: str = os.getenv("DB_PATH", "bot.db")

# legacy-имена моделей в базе -> уровни
TIER_BY_LEGACY: dict = {
    "qwen3.8-flash": "flash",
    "qwen3.8-max": "neon",
    "qwen4-max": "carbon",
}

# --- Cloudflare Workers AI (FLUX.2) — legacy fallback для картинок ---
# URL воркера целиком с эндпоинтом, например: https://my-image-proxy.user.workers.dev/ai/image
CF_WORKER_URL: str = os.getenv("CF_WORKER_URL", "").strip()
CF_READY: bool = bool(CF_WORKER_URL)

# --- Мини-приложение (полный ответ + копирование) ---
# Публичный URL сервиса Railway, например https://armani-ai-....up.railway.app
PUBLIC_URL: str = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
WEB_PORT: int = int(os.getenv("PORT", "8080") or "8080")

# Google OAuth (Drive в один клик). Клиент создаёт владелец бота один раз.
GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI: str = (
    os.getenv("GOOGLE_REDIRECT_URI", "").strip()
    or (PUBLIC_URL + "/oauth/google/callback" if PUBLIC_URL else "")
)
GOOGLE_READY: bool = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and GOOGLE_REDIRECT_URI)
WEBAPP_READY: bool = bool(PUBLIC_URL)

TEXT_READY: bool = bool(API_KEY)
IMAGE_READY: bool = bool(IMAGE_API_KEY)
