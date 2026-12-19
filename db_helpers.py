"""Хелперы доступа к пользовательским настройкам (токены сервисов и т.п.)."""

import sqlite3

import db


def get_user_setting(user_id: int, key: str) -> str | None:
    """Настройка юзера из admin_config с префиксом 'u<id>:'."""
    with db._lock:
        row = db._get().execute(
            "SELECT value FROM admin_config WHERE key = ?", (f"u{user_id}:{key}",)
        ).fetchone()
        return row["value"] if row else None


def set_user_setting(user_id: int, key: str, value: str) -> None:
    with db._lock:
        db._get().execute(
            "INSERT INTO admin_config (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (f"u{user_id}:{key}", value),
        )
        db._get().commit()


def delete_user_setting(user_id: int, key: str) -> None:
    with db._lock:
        db._get().execute(
            "DELETE FROM admin_config WHERE key = ?", (f"u{user_id}:{key}",)
        )
        db._get().commit()


def list_user_settings(user_id: int) -> dict:
    with db._lock:
        rows = db._get().execute(
            "SELECT key, value FROM admin_config WHERE key LIKE ?", (f"u{user_id}:%",)
        ).fetchall()
    return {r["key"].split(":", 1)[1]: r["value"] for r in rows}
