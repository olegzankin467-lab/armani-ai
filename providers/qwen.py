"""Реальные вызовы Alibaba Model Studio (DashScope).

Текст и код  -> OpenAI-совместимый эндпоинт (compatible-mode), модель qwen3.8-flash
Картинки     -> async task text2image, модель qwen-image
Видео        -> async task video-synthesis, модель wan2.2-t2v-plus

Пока DASHSCOPE_API_KEY пуст, любой вызов бросает ProviderNotConfigured —
бот вежливо сообщит об этом пользователю. Как только вставишь ключ в .env,
всё заработает без изменений в коде.
"""

import asyncio

import httpx

import config


class ProviderNotConfigured(Exception):
    """API-ключ ещё не подключён."""


class ProviderError(Exception):
    """Провайдер вернул ошибку (исчерпан баланс, ошибка модели и т.п.)."""


def _require_key() -> None:
    if not config.API_READY:
        raise ProviderNotConfigured()


def _headers(extra: dict | None = None) -> dict:
    h = {
        "Authorization": f"Bearer {config.DASHSCOPE_API_KEY}",
        "Content-Type": "application/json",
    }
    if extra:
        h.update(extra)
    return h


def _describe_error(payload: dict) -> str:
    out = payload.get("output") or {}
    return out.get("message") or payload.get("message") or "неизвестная ошибка"


# ---------------------------------------------------------------- текст и код

SYSTEM_TEXT = (
    "Ты — дружелюбный русскоязычный ассистент в Telegram-боте. "
    "Отвечай по делу, красиво форматируй ответ (короткие абзацы, списки)."
)

SYSTEM_CODE = (
    "Ты — опытный программист. Отвечай на русском, пояснения кратко, "
    "а код — в блоке ``` с указанием языка. Пиши рабочий, чистый код."
)


async def generate_text(prompt: str) -> str:
    _require_key()
    return await _chat(prompt, SYSTEM_TEXT)


async def generate_code(prompt: str) -> str:
    _require_key()
    return await _chat(prompt, SYSTEM_CODE)


async def _chat(prompt: str, system: str) -> str:
    url = f"{config.DASHSCOPE_BASE_URL}/compatible-mode/v1/chat/completions"
    payload = {
        "model": config.TEXT_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
    }
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.post(url, json=payload, headers=_headers())
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as e:
            raise ProviderError(f"Неожиданный ответ модели: {data}") from e


# ------------------------------------------------------- общее для async-задач

PENDING = {"PENDING", "RUNNING", "SUSPENDED"}


async def _wait_task(client: httpx.AsyncClient, task_id: str, timeout: int = 600) -> dict:
    url = f"{config.DASHSCOPE_BASE_URL}/api/v1/tasks/{task_id}"
    waited = 0
    while waited < timeout:
        r = await client.get(url, headers=_headers())
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        status = (data.get("output") or {}).get("task_status", "")
        if status == "SUCCEEDED":
            return data
        if status not in PENDING:
            raise ProviderError(f"Задача {status}: {_describe_error(data)}")
        await asyncio.sleep(5)
        waited += 5
    raise ProviderError("Превышено время ожидания генерации")


def _extract_urls(data: dict) -> list[str]:
    """Результаты приходят то списком, то словарём — поддержим оба варианта."""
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

async def generate_image(prompt: str) -> list[str]:
    """Возвращает список ссылок на картинки (1 шт)."""
    _require_key()
    url = f"{config.DASHSCOPE_BASE_URL}/api/v1/services/aigc/text2image/image-synthesis"
    payload = {
        "model": config.IMAGE_MODEL,
        "input": {"prompt": prompt},
        "parameters": {"size": "1024*1024", "n": 1},
    }
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, json=payload, headers=_headers({"X-DashScope-Async": "enable"}))
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        task_id = (r.json().get("output") or {}).get("task_id")
        if not task_id:
            raise ProviderError(f"Не удалось запустить задачу: {r.text[:300]}")
    async with httpx.AsyncClient(timeout=60) as client:
        data = await _wait_task(client, task_id)
    urls = _extract_urls(data)
    if not urls:
        raise ProviderError("Модель не вернула картинку")
    return urls


# ----------------------------------------------------------------------- видео

async def generate_video(prompt: str) -> str:
    """Возвращает ссылку на mp4 (5 секунд, 480p — самый дешёвый тариф)."""
    _require_key()
    url = f"{config.DASHSCOPE_BASE_URL}/api/v1/services/aigc/video-generation/video-synthesis"
    payload = {
        "model": config.VIDEO_MODEL,
        "input": {"prompt": prompt},
        "parameters": {"size": "832*480", "duration": 5},
    }
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, json=payload, headers=_headers({"X-DashScope-Async": "enable"}))
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        task_id = (r.json().get("output") or {}).get("task_id")
        if not task_id:
            raise ProviderError(f"Не удалось запустить задачу: {r.text[:300]}")
    async with httpx.AsyncClient(timeout=60) as client:
        data = await _wait_task(client, task_id, timeout=900)
    urls = _extract_urls(data)
    if not urls:
        raise ProviderError("Модель не вернула видео")
    return urls[0]
