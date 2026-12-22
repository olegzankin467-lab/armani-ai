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
