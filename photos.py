"""Хранение фото (загруженных и сгенерированных) для мини-апа.

Маркер в истории: [фото:<pid>] или [картинка:<pid>], pid — 16 hex.
Файлы: {PHOTO_DIR}/{uid}_{pid}.jpg.
В проде PHOTO_DIR=/data/photos (volume), локально — фолбэк photo_files/.
"""
import os
import pathlib
import re
from uuid import uuid4

_PID_RE = re.compile(r"^[0-9a-f]{16}$")
_MARKER_RE = re.compile(r"\[(?:фото|картинка):([0-9a-f]{16})\]")


def _candidates() -> list[pathlib.Path]:
    env = os.getenv("PHOTO_DIR")
    if env:
        return [pathlib.Path(env)]
    return [
        pathlib.Path("/data/photos"),
        pathlib.Path(__file__).resolve().parent / "photo_files",
    ]


def _writable_dir() -> pathlib.Path:
    for d in _candidates():
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".probe"
            probe.write_bytes(b"")
            probe.unlink()
            return d
        except Exception:
            continue
    raise RuntimeError("PHOTO_DIR: нет записываемой папки")


def save_photo(uid: int, data: bytes) -> str:
    """Сохраняет фото, возвращает pid для маркера."""
    pid = uuid4().hex[:16]
    (_writable_dir() / f"{uid}_{pid}.jpg").write_bytes(data)
    return pid


def photo_path(uid: int, pid: str) -> pathlib.Path | None:
    if not _PID_RE.match(pid or ""):
        return None
    for d in _candidates():
        f = d / f"{uid}_{pid}.jpg"
        if f.is_file():
            return f
    return None


def render_photos(escaped_content: str, url_prefix: str) -> str:
    """Заменяет маркеры (в УЖЕ экранированном тексте) на <img class='photo'>."""
    return _MARKER_RE.sub(
        rf"<img class='photo' loading='lazy' src='{url_prefix}/photo/\1'>",
        escaped_content,
    )


def render_history_labels(escaped_content: str, language: str | None = None) -> str:
    """Localize only the bot's internal history markers at display time.

    The stored message remains byte-for-byte unchanged.  Valid photo markers
    should be passed through :func:`render_photos` first; this function handles
    the remaining agent/document/photo labels without touching message text.
    """
    import i18n

    if not escaped_content:
        return escaped_content
    for raw, key in (
        ("[агент]", "history.agent_marker"),
        ("[фото]", "history.photo_marker"),
    ):
        if escaped_content.startswith(raw):
            return i18n.t(key, language) + escaped_content[len(raw):]
    match = re.match(r"^\[(фото|картинка):([^\]]*)\]", escaped_content)
    if match:
        key = "history.photo_with_id" if match.group(1) == "фото" else "history.image_with_id"
        return i18n.t(key, language, id=match.group(2)) + escaped_content[match.end():]
    match = re.match(r"^\[документ:\s*([^\]]*)\]\s?", escaped_content)
    if match:
        return i18n.t("history.document_marker", language, name=match.group(1)) + escaped_content[match.end():]
    return escaped_content
