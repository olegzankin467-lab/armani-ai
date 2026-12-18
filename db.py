"""Простая SQLite-база: пользователи и их кредиты на видеогенерации."""

import sqlite3
import threading
from pathlib import Path

import config

_conn: sqlite3.Connection | None = None
_lock = threading.Lock()


def _get() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        db_path = Path(config.DB_PATH)
        _conn = sqlite3.connect(db_path, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id       INTEGER PRIMARY KEY,
                videos        INTEGER NOT NULL DEFAULT 0,
                total_videos  INTEGER NOT NULL DEFAULT 0,
                created_at    TEXT DEFAULT (datetime('now'))
            )
            """
        )
        _conn.commit()
    return _conn


def ensure_user(user_id: int) -> sqlite3.Row:
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.commit()
        return conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()


def add_videos(user_id: int, count: int) -> int:
    """Начислить кредиты. Возвращает новый остаток."""
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.execute(
            "UPDATE users SET videos = videos + ? WHERE user_id = ?",
            (count, user_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT videos FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return row["videos"]


def try_use_video(user_id: int) -> bool:
    """Списать 1 кредит, если он есть. True — успех, False — кредитов нет."""
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT videos FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row or row["videos"] <= 0:
            return False
        conn.execute(
            "UPDATE users SET videos = videos - 1, total_videos = total_videos + 1"
            " WHERE user_id = ?",
            (user_id,),
        )
        conn.commit()
        return True


def refund_video(user_id: int) -> None:
    """Вернуть кредит, если генерация не удалась по нашей вине."""
    with _lock:
        conn = _get()
        conn.execute(
            "UPDATE users SET videos = videos + 1, total_videos = MAX(total_videos - 1, 0)"
            " WHERE user_id = ?",
            (user_id,),
        )
        conn.commit()


def stats() -> dict:
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT COUNT(*) AS users, COALESCE(SUM(total_videos), 0) AS videos"
            " FROM users"
        ).fetchone()
        return {"users": row["users"], "videos": row["videos"]}
