import os

from dotenv import load_dotenv

load_dotenv()

# --- Telegram ---
BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")

# --- Провайдер нейросети (текст/код): прямой Alibaba или реселлер ---
API_KEY: str = os.getenv("DASHSCOPE_API_KEY", "").strip()
TEXT_API_BASE: str = (
    os.getenv("TEXT_API_BASE", "").strip()
    or os.getenv("DASHSCOPE_BASE_URL", "https://dashscope-intl.aliyuncs.com").rstrip("/")
    + "/compatible-mode/v1"
)
# Текущая платная модель cheapdev. Старые qwen3.8-* ID провайдер уже удалил (404).
CHEAPDEV_MODEL: str = os.getenv("CHEAPDEV_MODEL", "qwen4-max").strip()
TEXT_MODEL: str = os.getenv("TEXT_MODEL", CHEAPDEV_MODEL).strip()

# --- Gemini (опционально): если задан ключ — уровни моделей идут через Gemini ---
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_BASE: str = "https://generativelanguage.googleapis.com/v1beta/openai"
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()
GROQ_READY: bool = bool(GROQ_API_KEY)
GROQ_BASE: str = "https://api.groq.com/openai/v1"
GEMINI_READY: bool = bool(GEMINI_API_KEY)

# --- Уровни моделей (пользователь сам выбирает, сколько токенов потратить) ---
TIERS: dict = {
    "flash": {
        "label": "Flash",
        "emoji": "⚡",
        "desc": "быстрый — для повседневных вопросов",
        "mult": "×1",
        "qwen": CHEAPDEV_MODEL,
        "gemini": "gemini-flash-lite-latest",
        "groq": "qwen/qwen3.8-27b",
        # решение 27.12: только Gemini (без бесплатных резервов)
        "pool": ["gemini"],
    },
    "neon": {
        "label": "Neon",
        "emoji": "🌟",
        "desc": "умнее и креативнее — для сложных задач",
        "mult": "×2",
        # В пользовательском выборе моделей коэффициент не показываем.
        "menu_mult": "",
        # Текущая платная модель cheapdev; бесплатных резервов по решению пользователя нет.
        "qwen": CHEAPDEV_MODEL,
        "gemini": "gemini-flash-latest",
        "groq": "qwen/qwen3.8-27b",
        "pool": ["cheapdev"],
    },
    "carbon": {
        "label": "Carbon",
        "emoji": "🔒",
        "desc": "максимальное качество и глубокие рассуждения",
        "mult": "×9",
        # Пароль запрашивается при выборе Carbon; коэффициент в меню не показываем.
        "menu_mult": "",
        # cheapdev сейчас отдаёт только qwen4-max; удалённый qwen3.8-max убрали,
        # иначе каждый запрос начинался с 404 и терял время.
        "qwen": CHEAPDEV_MODEL,
        "gemini": "gemini-pro-latest",
        "groq": "openai/gpt-oss-120b",
        "pool": ["cheapdev"],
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

# --- Cloudflare Workers AI (FLUX.2) — основной канал картинок, как на сайте ---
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
