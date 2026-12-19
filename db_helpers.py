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


def ensure_site_token(user_id: int) -> str:
    """Постоянный секретный токен публикации сайта юзера."""
    import secrets

    t = get_user_setting(user_id, "site_token")
    if not t:
        t = secrets.token_urlsafe(24)
        set_user_setting(user_id, "site_token", t)
    return t


def find_user_by_site_token(token: str) -> int | None:
    with db._lock:
        row = db._get().execute(
            "SELECT key FROM admin_config WHERE value = ? AND key LIKE '%:site_token'",
            (token,),
        ).fetchone()
    if not row:
        return None
    try:
        return int(row["key"].split(":")[0][1:])
    except Exception:
        return None
