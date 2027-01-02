"""SQLite: пользователи, память, модели, чат-сессии (как на сайте), история."""

import sqlite3
import threading
import uuid
from pathlib import Path

import config
import i18n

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
                created_at    TEXT DEFAULT (datetime('now'))
            )
            """
        )
        # миграции под новый функционал (аналог сайта armani-ai)
        for stmt in (
            "ALTER TABLE users ADD COLUMN model TEXT DEFAULT 'qwen3.8-flash'",
            "ALTER TABLE users ADD COLUMN memory TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN current_chat INTEGER",
            "ALTER TABLE users ADD COLUMN mode TEXT DEFAULT 'text'",
            "ALTER TABLE users ADD COLUMN approved INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN username TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN first_name TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN last_name TEXT DEFAULT ''",
            # NULL means that the first-entry language choice is still required.
            "ALTER TABLE users ADD COLUMN language TEXT",
            "ALTER TABLE chat_history ADD COLUMN chat_id INTEGER DEFAULT 1",
        ):
            try:
                _conn.execute(stmt)
            except sqlite3.OperationalError:
                pass  # колонка уже есть
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_history (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                role       TEXT NOT NULL,
                content    TEXT NOT NULL,
                chat_id    INTEGER DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chats (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                title       TEXT NOT NULL,
                share_token TEXT NOT NULL,
                created_at  TEXT DEFAULT (datetime('now'))
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invites (
                code       TEXT PRIMARY KEY,
                used_by    INTEGER,
                created_at TEXT DEFAULT (datetime('now')),
                used_at    TEXT
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS admin_config (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS model_usage (
                key_id        TEXT NOT NULL,
                model         TEXT NOT NULL,
                tokens        INTEGER NOT NULL DEFAULT 0,
                requests      INTEGER NOT NULL DEFAULT 0,
                usage_reports INTEGER NOT NULL DEFAULT 0,
                updated_at    TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (key_id, model)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS docs (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                name       TEXT NOT NULL,
                text       TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS long_answers (
                id         TEXT PRIMARY KEY,
                user_id    INTEGER NOT NULL,
                request    TEXT NOT NULL,
                answer     TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        # разовая миграция: юзеры, которые уже пользовались ботом, сохраняют доступ
        if _conn.execute(
            "SELECT 1 FROM admin_config WHERE key = 'approved_migrated'"
        ).fetchone() is None:
            _conn.execute(
                "UPDATE users SET approved = 1 WHERE user_id IN ("
                "SELECT DISTINCT user_id FROM chat_history)"
            )
            _conn.execute(
                "INSERT INTO admin_config (key, value) VALUES ('approved_migrated', '1')"
            )
            _conn.commit()
        _conn.commit()
    return _conn


def _default_chat_title(conn: sqlite3.Connection, user_id: int) -> str:
    try:
        row = conn.execute("SELECT language FROM users WHERE user_id = ?", (user_id,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    language = row["language"] if row else None
    import i18n

    return i18n.t("chat.default_title", language or "ru")


def ensure_user(user_id: int, *, create_missing_chat: bool = True) -> sqlite3.Row:
    """Ensure a user row and, when needed, initialize their first chat.

    ``create_missing_chat=False`` is used by the explicit New Chat action:
    that action must create exactly one chat, not an automatic first chat plus
    a second one. Existing chats are never created or replaced by this repair.
    """
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        # Если чаты уже есть, восстановление сессии не должно создавать новый
        # чат. Старые строки и прерванные миграции могут оставить current_chat
        # NULL или ссылку на удалённый чат: тогда восстанавливаем последний
        # активный существующий чат, а явно выбранный валидный не перезаписываем.
        latest_chat = conn.execute(
            "SELECT c.id FROM chats c "
            "LEFT JOIN chat_history h ON h.chat_id = c.id AND h.user_id = c.user_id "
            "WHERE c.user_id = ? "
            "GROUP BY c.id "
            "ORDER BY COALESCE(MAX(h.id), 0) DESC, c.id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        user_row = conn.execute(
            "SELECT current_chat FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        current_chat = user_row["current_chat"] if user_row else None
        valid_current = False
        if current_chat is not None:
            valid_current = conn.execute(
                "SELECT 1 FROM chats WHERE id = ? AND user_id = ?",
                (current_chat, user_id),
            ).fetchone() is not None
        if latest_chat is None:
            if create_missing_chat:
                # только действительно новый пользователь или отсутствующие чаты
                token = uuid.uuid4().hex[:16]
                cur = conn.execute(
                    "INSERT INTO chats (user_id, title, share_token) VALUES (?, ?, ?)",
                    (user_id, _default_chat_title(conn, user_id), token),
                )
                first_chat = cur.lastrowid
                conn.execute(
                    "UPDATE chat_history SET chat_id = ? WHERE user_id = ? AND chat_id = 1",
                    (first_chat, user_id),
                )
                conn.execute(
                    "UPDATE users SET current_chat = ? WHERE user_id = ?",
                    (first_chat, user_id),
                )
            # With create_missing_chat=False, create_chat() inserts the single
            # explicit chat itself; do not leave a second automatic chat behind.
        elif not valid_current:
            conn.execute(
                "UPDATE users SET current_chat = ? WHERE user_id = ?",
                (latest_chat["id"], user_id),
            )
        conn.commit()
        return conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()


def update_profile(
    user_id: int,
    username: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
) -> None:
    """Сохранить публичные данные Telegram-профиля без создания чата."""
    values = (
        str(username or "").strip().lstrip("@")[:32],
        str(first_name or "").strip()[:64],
        str(last_name or "").strip()[:64],
    )
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT username, first_name, last_name FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        current = tuple((row[key] or "") for key in ("username", "first_name", "last_name")) if row else None
        if current == values:
            return
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.execute(
            "UPDATE users SET username = ?, first_name = ?, last_name = ? WHERE user_id = ?",
            (*values, user_id),
        )
        conn.commit()


def get_user_language(user_id: int) -> str | None:
    """Return the saved UI language, or None when first entry is incomplete."""
    with _lock:
        row = _get().execute(
            "SELECT language FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return row["language"] if row else None


def set_language(user_id: int, language: str) -> None:
    """Persist the per-user RU/EN/ZH preference without creating a chat."""
    language = str(language or "").strip().lower()
    if language not in {"ru", "en", "zh"}:
        raise ValueError("unsupported language")
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        # Only unnamed/default titles follow the interface language.  A user-
        # supplied chat name is storage content and must remain untouched.
        default_titles = ("Мой чат", "My chat", "我的聊天", "New chat", "Новый чат")
        conn.execute(
            "UPDATE users SET language = ? WHERE user_id = ?", (language, user_id)
        )
        has_chats = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chats'"
        ).fetchone()
        if has_chats:
            conn.execute(
                "UPDATE chats SET title = ? WHERE user_id = ? AND title IN (?,?,?,?,?)",
                (i18n.t("chat.default_title", language), user_id, *default_titles),
            )
        conn.commit()


# ------------------------------------------------------------------- чаты

def get_current_chat_token(user_id: int) -> str:
    """Share-токен текущего чата (для публичной ссылки на фото в img2img-резерве)."""
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT c.share_token FROM chats c "
            "JOIN users u ON u.current_chat = c.id WHERE u.user_id = ?",
            (user_id,),
        ).fetchone()
        return row["share_token"] if row else ""


def get_current_chat(user_id: int) -> int:
    ensure_user(user_id)
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT current_chat FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return int(row["current_chat"])


def create_chat(user_id: int, title: str = "") -> int:
    """Создать ровно один явный новый чат и сделать его текущим."""
    # ensure_user() normally initializes a first chat for a new user.  The
    # explicit New Chat action must not get an automatic chat *and* this one.
    ensure_user(user_id, create_missing_chat=False)
    with _lock:
        conn = _get()
        had_chats = conn.execute(
            "SELECT 1 FROM chats WHERE user_id = ? LIMIT 1", (user_id,)
        ).fetchone() is not None
        if not title:
            title = _default_chat_title(conn, user_id)
        cur = conn.execute(
            "INSERT INTO chats (user_id, title, share_token) VALUES (?, ?, ?)",
            (user_id, title[:60], uuid.uuid4().hex[:16]),
        )
        chat_id = cur.lastrowid
        if not had_chats:
            # Preserve the legacy chat_id=1 migration when the first explicit
            # chat is created for a user who only had old history rows.
            conn.execute(
                "UPDATE chat_history SET chat_id = ? WHERE user_id = ? AND chat_id = 1",
                (chat_id, user_id),
            )
        conn.execute(
            "UPDATE users SET current_chat = ? WHERE user_id = ?", (chat_id, user_id)
        )
        conn.commit()
        return chat_id


def set_current_chat(user_id: int, chat_id: int) -> None:
    with _lock:
        conn = _get()
        conn.execute(
            "UPDATE users SET current_chat = ? WHERE user_id = ? AND EXISTS ("
            "SELECT 1 FROM chats WHERE id = ? AND user_id = ?)",
            (chat_id, user_id, chat_id, user_id),
        )
        conn.commit()


def list_chats(user_id: int, limit: int = 6) -> list[dict]:
    ensure_user(user_id)
    with _lock:
        conn = _get()
        rows = conn.execute(
            "SELECT c.id, c.title, c.share_token, COUNT(m.id) AS msgs, "
            "COALESCE(MAX(m.id), 0) AS last_msg, c.id * 0 AS _o, "
            "COALESCE((SELECT content FROM chat_history m2 WHERE m2.chat_id = c.id "
            "ORDER BY m2.id DESC LIMIT 1), '') AS last_text "
            "FROM chats c LEFT JOIN chat_history m ON m.chat_id = c.id "
            "WHERE c.user_id = ? "
            "GROUP BY c.id ORDER BY MAX(m.id) DESC, c.id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [
            {
                "id": r["id"],
                "last_text": (r["last_text"] or "") if "last_text" in r.keys() else "",
                "title": r["title"],
                "share_token": r["share_token"],
                "msgs": r["msgs"],
            }
            for r in rows
        ]


def get_chat(chat_id: int) -> sqlite3.Row | None:
    with _lock:
        return _get().execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()


def get_chat_by_token(token: str) -> sqlite3.Row | None:
    with _lock:
        return (
            _get()
            .execute("SELECT * FROM chats WHERE share_token = ?", (token,))
            .fetchone()
        )


def rename_chat(user_id: int, chat_id: int, title: str) -> None:
    with _lock:
        conn = _get()
        conn.execute(
            "UPDATE chats SET title = ? WHERE id = ? AND user_id = ?",
            (title[:60], chat_id, user_id),
        )
        conn.commit()


def delete_chat(user_id: int, chat_id: int) -> None:
    with _lock:
        conn = _get()
        conn.execute(
            "DELETE FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id)
        )
        conn.execute(
            "DELETE FROM chat_history WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        # если удалили текущий — переключаем на последний оставшийся (или создаём новый)
        row = conn.execute(
            "SELECT current_chat FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row and row["current_chat"] == chat_id:
            left = conn.execute(
                "SELECT id FROM chats WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if left:
                conn.execute(
                    "UPDATE users SET current_chat = ? WHERE user_id = ?",
                    (left["id"], user_id),
                )
            else:
                cur = conn.execute(
                    "INSERT INTO chats (user_id, title, share_token) VALUES (?, ?, ?)",
                    (user_id, _default_chat_title(conn, user_id), uuid.uuid4().hex[:16]),
                )
                conn.execute(
                    "UPDATE users SET current_chat = ? WHERE user_id = ?",
                    (cur.lastrowid, user_id),
                )
        conn.commit()


def chat_messages(chat_id: int, limit: int = 100) -> list[dict]:
    with _lock:
        rows = _get().execute(
            "SELECT id, role, content, created_at FROM ("
            "SELECT id, role, content, created_at FROM chat_history "
            "WHERE chat_id = ? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
            (chat_id, limit),
        ).fetchall()
        return [
            {"id": r["id"], "role": r["role"], "content": r["content"], "time": r["created_at"]}
            for r in rows
        ]


def chat_messages_after(chat_id: int, after_id: int, limit: int = 50) -> list[dict]:
    """Реплики чата с id больше after_id (живая синхронизация мини-апа)."""
    with _lock:
        rows = _get().execute(
            "SELECT id, role, content, created_at FROM chat_history "
            "WHERE chat_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
            (chat_id, after_id, limit),
        ).fetchall()
        return [
            {"id": r["id"], "role": r["role"], "content": r["content"], "time": r["created_at"]}
            for r in rows
        ]


def chat_export_text(chat_id: int) -> str:
    import i18n

    chat = get_chat(chat_id)
    language = get_user_language(chat["user_id"])
    msgs = chat_messages(chat_id, limit=500)
    import photos

    lines = [i18n.t("export.chat_title", language, title=chat["title"]), ""]
    for m in msgs:
        who = i18n.t("chat.user", language) if m["role"] == "user" else "ARMANI AI"
        lines.append(f"[{who}] ({m['time']})")
        lines.append(photos.render_history_labels(m["content"], language))
        lines.append("")
    return "\n".join(lines) or i18n.t("export.empty_chat", language)


# ------------------------------------------------------- модель и память

def set_model(user_id: int, model: str) -> None:
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.execute("UPDATE users SET model = ? WHERE user_id = ?", (model, user_id))
        conn.commit()


def set_memory(user_id: int, memory: str) -> None:
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.execute("UPDATE users SET memory = ? WHERE user_id = ?", (memory, user_id))
        conn.commit()


# --------------------------------------------------------------- история

def save_long_answer(user_id: int, request: str, answer: str) -> str:
    """Сохраняет запрос и полный ответ; возвращает id для мини-приложения."""
    rid = uuid.uuid4().hex[:12]
    with _lock:
        _get().execute(
            "INSERT INTO long_answers (id, user_id, request, answer) VALUES (?, ?, ?, ?)",
            (rid, user_id, request[:4000], answer),
        )
        _get().commit()
    return rid


def get_long_answer(rid: str) -> sqlite3.Row | None:
    with _lock:
        return _get().execute(
            "SELECT * FROM long_answers WHERE id = ?", (rid,)
        ).fetchone()


def add_history(
    user_id: int, role: str, content: str, chat_id: int | None = None
) -> int:
    """Save a replica in the current chat or in an explicit owned chat.

    An explicit ``chat_id`` is for mini-app sends: it must not change the
    user's current chat. Each chat keeps at most its 10 latest replicas.
    """
    ensure_user(user_id, create_missing_chat=chat_id is None)
    with _lock:
        conn = _get()
        if chat_id is None:
            row = conn.execute(
                "SELECT current_chat FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            chat_id = int(row["current_chat"])
        else:
            target = conn.execute(
                "SELECT id FROM chats WHERE id = ? AND user_id = ?",
                (chat_id, user_id),
            ).fetchone()
            if target is None:
                raise ValueError("chat not found")
            chat_id = int(target["id"])
        cur = conn.execute(
            "INSERT INTO chat_history (user_id, role, content, chat_id) VALUES (?, ?, ?, ?)",
            (user_id, role, content, chat_id),
        )
        new_id = cur.lastrowid
        conn.execute(
            "DELETE FROM chat_history WHERE user_id = ? AND chat_id = ? AND id NOT IN ("
            "SELECT id FROM chat_history WHERE user_id = ? AND chat_id = ? "
            "ORDER BY id DESC LIMIT 10)",
            (user_id, chat_id, user_id, chat_id),
        )
        conn.commit()
        return int(new_id)


def get_history(
    user_id: int, limit: int = 8, chat_id: int | None = None
) -> list[dict]:
    """Return context from the current chat or an explicit owned chat.

    The optional chat is a read target, not a selection: it never updates
    ``users.current_chat``. Unknown/foreign chat IDs simply have no context.
    """
    ensure_user(user_id, create_missing_chat=chat_id is None)
    with _lock:
        conn = _get()
        if chat_id is None:
            row = conn.execute(
                "SELECT current_chat FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            chat_id = int(row["current_chat"])
        rows = conn.execute(
            "SELECT role, content FROM ("
            "SELECT id, role, content FROM chat_history "
            "WHERE user_id = ? AND chat_id = ? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
            (user_id, chat_id, limit),
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in rows]


def clear_history(user_id: int) -> None:
    """Очистить текущий чат."""
    ensure_user(user_id)
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT current_chat FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        conn.execute(
            "DELETE FROM chat_history WHERE user_id = ? AND chat_id = ?",
            (user_id, int(row["current_chat"])),
        )
        conn.commit()


# ------------------------------------------------------------------ админ

def admin_get_setting(key: str) -> str | None:
    with _lock:
        row = _get().execute(
            "SELECT value FROM admin_config WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None


def admin_set_setting(key: str, value: str) -> None:
    with _lock:
        conn = _get()
        conn.execute(
            "INSERT INTO admin_config (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def all_user_ids() -> list[int]:
    with _lock:
        rows = _get().execute("SELECT user_id FROM users").fetchall()
        return [r["user_id"] for r in rows]


def user_count() -> int:
    with _lock:
        return int(_get().execute("SELECT COUNT(*) FROM users").fetchone()[0])


def list_users(limit: int = 10, offset: int = 0) -> list[dict]:
    """Постраничный список профилей для admin-команды /users."""
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    with _lock:
        rows = _get().execute(
            "SELECT user_id, username, first_name, last_name, approved, created_at "
            "FROM users ORDER BY created_at DESC, user_id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        return [dict(row) for row in rows]


def stats() -> dict:
    with _lock:
        conn = _get()
        q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "users": q("SELECT COUNT(*) FROM users"),
            "chats": q("SELECT COUNT(*) FROM chats"),
            "messages": q("SELECT COUNT(*) FROM chat_history"),
            "long_answers": q("SELECT COUNT(*) FROM long_answers"),
            "users_today": q(
                "SELECT COUNT(*) FROM users WHERE created_at >= date('now')"
            ),
        }


def user_info(user_id: int) -> dict | None:
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT user_id, model, memory, username, first_name, last_name, approved, created_at "
            "FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            return None
        chats = conn.execute(
            "SELECT COUNT(*) FROM chats WHERE user_id = ?", (user_id,)
        ).fetchone()[0]
        msgs = conn.execute(
            "SELECT COUNT(*) FROM chat_history WHERE user_id = ?", (user_id,)
        ).fetchone()[0]
        cur = conn.execute(
            "SELECT c.title FROM users u JOIN chats c ON c.id = u.current_chat "
            "WHERE u.user_id = ?",
            (user_id,),
        ).fetchone()
        return {
            "user_id": row["user_id"],
            "model": row["model"],
            "memory": row["memory"],
            "username": row["username"] or "",
            "first_name": row["first_name"] or "",
            "last_name": row["last_name"] or "",
            "approved": bool(row["approved"]),
            "created_at": row["created_at"],
            "chats": chats,
            "messages": msgs,
            "current_chat": cur["title"] if cur else "—",
        }


# ------------------------------------------------------------------ токены

TOKEN_PACK: int = 5_000_000  # объём пакета ключа (cheapdev, заказ 66431490177)


def save_doc(user_id: int, name: str, text: str) -> int:
    """Сохраняет извлечённый текст документа (последние 5 на юзера)."""
    with _lock:
        conn = _get()
        conn.execute(
            "DELETE FROM docs WHERE user_id = ? AND id NOT IN ("
            "SELECT id FROM docs WHERE user_id = ? ORDER BY id DESC LIMIT 4)",
            (user_id, user_id),
        )
        cur = conn.execute(
            "INSERT INTO docs (user_id, name, text) VALUES (?, ?, ?)",
            (user_id, name[:120], text[:60000]),
        )
        conn.commit()
        return cur.lastrowid


def list_docs(user_id: int) -> list[sqlite3.Row]:
    with _lock:
        return _get().execute(
            "SELECT id, name, length(text) AS size, created_at FROM docs "
            "WHERE user_id = ? ORDER BY id DESC", (user_id,),
        ).fetchall()


def get_doc(user_id: int, doc_id: int | None = None, name: str = "") -> sqlite3.Row | None:
    with _lock:
        if doc_id:
            return _get().execute(
                "SELECT id, name, text FROM docs WHERE user_id = ? AND id = ?",
                (user_id, doc_id),
            ).fetchone()
        if name:
            return _get().execute(
                "SELECT id, name, text FROM docs WHERE user_id = ? AND name LIKE ? "
                "ORDER BY id DESC LIMIT 1", (user_id, f"%{name[:60]}%"),
            ).fetchone()
        return _get().execute(
            "SELECT id, name, text FROM docs WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()


def get_memory(user_id: int) -> str:
    with _lock:
        row = _get().execute(
            "SELECT memory FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (row["memory"] if row else "") or ""


def tokens_remaining() -> int:
    """Оценка остатка токенов (счётчик бота; сверяется вручную через /settokens)."""
    with _lock:
        val = _get().execute(
            "SELECT value FROM admin_config WHERE key = 'tokens_remaining'"
        ).fetchone()
        if val is None:
            _get().execute(
                "INSERT INTO admin_config (key, value) VALUES ('tokens_remaining', ?)",
                (str(TOKEN_PACK),),
            )
            _get().commit()
            return TOKEN_PACK
        return int(val["value"])


def set_tokens_remaining(n: int) -> None:
    with _lock:
        _get().execute(
            "INSERT INTO admin_config (key, value) VALUES ('tokens_remaining', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(max(0, n)),),
        )
        _get().commit()


def tokens_used_total() -> int:
    return max(0, TOKEN_PACK - tokens_remaining())


def record_usage(n: int) -> None:
    """Списывает фактически потраченные токены (из usage ответа API)."""
    if n <= 0:
        return
    with _lock:
        cur = _get().execute(
            "SELECT value FROM admin_config WHERE key = 'tokens_remaining'"
        ).fetchone()
        left = int(cur["value"]) if cur else TOKEN_PACK
        left = max(0, left - n)
        _get().execute(
            "INSERT INTO admin_config (key, value) VALUES ('tokens_remaining', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(left),),
        )
        _get().commit()


def record_model_usage(
    tokens: int,
    key_id: str,
    model: str,
    *,
    usage_reported: bool = True,
) -> None:
    """Accumulate API usage without storing the secret API key.

    ``requests`` counts successful HTTP responses. ``usage_reports`` counts
    responses that actually contained ``usage.total_tokens``; this lets the
    admin report distinguish missing usage from a genuine zero.
    """
    if not key_id or not model:
        return
    tokens = max(0, int(tokens or 0))
    reported = 1 if usage_reported else 0
    with _lock:
        conn = _get()
        conn.execute(
            """
            INSERT INTO model_usage
                (key_id, model, tokens, requests, usage_reports, updated_at)
            VALUES (?, ?, ?, 1, ?, datetime('now'))
            ON CONFLICT(key_id, model) DO UPDATE SET
                tokens = model_usage.tokens + excluded.tokens,
                requests = model_usage.requests + 1,
                usage_reports = model_usage.usage_reports + excluded.usage_reports,
                updated_at = datetime('now')
            """,
            (key_id, model, tokens, reported),
        )
        conn.commit()


def model_usage_rows(key_id: str | None = None) -> list[dict]:
    """Return aggregated usage rows, optionally for one provider key id."""
    with _lock:
        if key_id is None:
            rows = _get().execute(
                "SELECT key_id, model, tokens, requests, usage_reports "
                "FROM model_usage ORDER BY key_id, model"
            ).fetchall()
        else:
            rows = _get().execute(
                "SELECT key_id, model, tokens, requests, usage_reports "
                "FROM model_usage WHERE key_id = ? ORDER BY model",
                (key_id,),
            ).fetchall()
        return [dict(row) for row in rows]


def set_mode(user_id: int, mode: str) -> None:
    """Запоминает активный режим (текст/код/поиск/генерация)."""
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.execute("UPDATE users SET mode = ? WHERE user_id = ?", (mode, user_id))
        conn.commit()


def get_mode(user_id: int) -> str:
    """Активный режим юзера: FSM-стейт очищен, а режим живёт в БД."""
    with _lock:
        conn = _get()
        row = conn.execute("SELECT mode FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return (row[0] if row and row[0] else "text")


# ------------------------------------------------------------------ доступ

def is_approved(user_id: int) -> bool:
    """Пропущен ли юзер в бота (админ определяется отдельно в handlers)."""
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.commit()
        row = conn.execute(
            "SELECT approved FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return bool(row and row["approved"])


def approve_user(user_id: int) -> None:
    with _lock:
        conn = _get()
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        conn.execute(
            "UPDATE users SET approved = 1 WHERE user_id = ?", (user_id,)
        )
        conn.commit()


def revoke_user(user_id: int) -> None:
    """Отключить юзера от бота (история остаётся)."""
    with _lock:
        conn = _get()
        conn.execute(
            "UPDATE users SET approved = 0 WHERE user_id = ?", (user_id,)
        )
        conn.commit()


def approved_count() -> int:
    with _lock:
        return _get().execute(
            "SELECT COUNT(*) FROM users WHERE approved = 1"
        ).fetchone()[0]


# ------------------------------------------------- одноразовые приглашения

def create_invite(code: str) -> None:
    """Создаёт инвайт; все прежние неиспользованные гаснут."""
    with _lock:
        conn = _get()
        conn.execute("DELETE FROM invites WHERE used_by IS NULL")
        conn.execute(
            "INSERT OR REPLACE INTO invites (code) VALUES (?)", (code,)
        )
        conn.commit()


def redeem_invite(code: str, user_id: int) -> bool:
    """Одноразовое погашение: True — код сработал для этого юзера."""
    with _lock:
        conn = _get()
        row = conn.execute(
            "SELECT used_by FROM invites WHERE code = ?", (code,)
        ).fetchone()
        if row is None or row["used_by"] is not None:
            return False
        conn.execute(
            "UPDATE invites SET used_by = ?, used_at = datetime('now') WHERE code = ?",
            (user_id, code),
        )
        conn.commit()
        return True


def invite_active_code() -> str | None:
    row = _get().execute(
        "SELECT code FROM invites WHERE used_by IS NULL LIMIT 1"
    ).fetchone()
    return row["code"] if row else None
