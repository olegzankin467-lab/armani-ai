import os

from dotenv import load_dotenv

load_dotenv()

# --- Telegram ---
BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")

# --- Qwen / Alibaba Model Studio ---
DASHSCOPE_API_KEY: str = os.getenv("DASHSCOPE_API_KEY", "").strip()
DASHSCOPE_BASE_URL: str = os.getenv(
    "DASHSCOPE_BASE_URL", "https://dashscope-intl.aliyuncs.com"
).rstrip("/")

TEXT_MODEL: str = os.getenv("TEXT_MODEL", "qwen3.8-flash")
IMAGE_MODEL: str = os.getenv("IMAGE_MODEL", "qwen-image")
VIDEO_MODEL: str = os.getenv("VIDEO_MODEL", "wan2.2-t2v-plus")

# --- Оплата видео ---
VIDEO_PRICE_RUB: int = int(os.getenv("VIDEO_PRICE_RUB", "25"))
STARS_PRICE: int = int(os.getenv("STARS_PRICE", "25"))

# --- Админы ---
ADMIN_IDS: set[int] = {
    int(x)
    for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
    if x.isdigit()
}

# --- База данных ---
DB_PATH: str = os.getenv("DB_PATH", "bot.db")

API_READY: bool = bool(DASHSCOPE_API_KEY)
