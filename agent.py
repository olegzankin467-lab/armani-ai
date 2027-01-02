"""ARMANI Agent — оркестратор на function calling.

Цикл: модель решает -> вызывает инструмент -> видит результат -> продолжает,
пока не готов финальный ответ. Все инструменты падают мягко (в модель отдаётся
текст ошибки), чтобы агент мог перестроиться.
"""

import asyncio
import json
import logging
import re
import sqlite3
import time
from pathlib import Path

import httpx

import config
import db
import i18n
from agent_prompts import SYSTEM_EN, SYSTEM_ZH

log = logging.getLogger("agent")

MAX_STEPS = 16  # предохранитель цикла
AGENT_HISTORY_LIMIT = 8  # только для оркестратора; Carbon history не меняем


# ================================================================== ИНСТРУМЕНТЫ

def _t_read_file(path: str, args: dict) -> str:
    p = Path(path).expanduser()
    if not p.exists():
        return i18n.t("agent.file_missing", path=path)
    if p.is_dir():
        return i18n.t("agent.directory_listing", path=path, items=", ".join(sorted(x.name for x in p.iterdir())[:50]))
    text = p.read_text(errors="replace")
    return text[:8000]


def _t_write_file(path: str, args: dict) -> str:
    content = args.get("content", "")
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return i18n.t("agent.write_file", count=len(content), path=path)


def _t_run_python(code: str, args: dict) -> str:
    """Изолированный запуск Python (sandbox-файл, subprocess с тайм-аутом)."""
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(code)
        fname = f.name
    try:
        r = subprocess.run(
            ["python3", fname], capture_output=True, text=True, timeout=60
        )
        out = (r.stdout + ("\nSTDERR: " + r.stderr if r.stderr else "")).strip()
        return out[:4000] or i18n.t("agent.empty_python_output")
    except subprocess.TimeoutExpired:
        return i18n.t("agent.python_timeout")
    finally:
        Path(fname).unlink(missing_ok=True)


def _t_web_fetch(url: str, args: dict) -> str:
    """Читает страницу (свой httpx + резерв r.jina.ai)."""
    from providers.qwen import _UA

    try:
        r = httpx.get(url, headers={"User-Agent": _UA}, timeout=30, follow_redirects=True)
        if r.status_code == 200 and len(r.text) > 500:
            import html as _html

            t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", r.text)
            t = _html.unescape(re.sub(r"(?s)<[^>]+>", " ", t))
            return re.sub(r"\s+", " ", t).strip()[:6000]
        raise ValueError(r.status_code)
    except Exception:
        try:
            r = httpx.get(
                f"https://r.jina.ai/{url}", headers={"User-Agent": _UA},
                timeout=45, follow_redirects=True,
            )
            return r.text[:6000]
        except Exception as e:
            return i18n.t("agent.web_fetch_failed", url=url, error=type(e).__name__)


def _t_web_search(query: str, args: dict) -> str:
    from providers.qwen import web_search

    try:
        results = asyncio.run_coroutine_threadsafe(
            web_search(query[:300]), _loop
        ).result(timeout=40)
        return "\n".join(
            f"{i+1}. {r['title']} — {r['url']}\n   {r['snippet'][:150]}"
            for i, r in enumerate(results[:6])
        )
    except Exception as e:
        return i18n.t("agent.web_search_failed", error=str(e))


def _t_calc(expr: str, args: dict) -> str:
    import ast

    ops = {
        ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
        ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
        ast.Pow: lambda a, b: a ** b, ast.Mod: lambda a, b: a % b,
        ast.USub: lambda a: -a, ast.UAdd: lambda a: a,
    }

    def ev(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            return ops[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
            return ops[type(node.op)](ev(node.operand))
        raise ValueError(i18n.t("agent.unsupported_operation"))

    try:
        tree = ast.parse(expr.replace("^", "**"), mode="eval")
        return str(ev(tree.body if isinstance(tree, ast.Expression) else tree))
    except Exception as e:
        return i18n.t("agent.calc_error", error=str(e))


def _t_notes(action: str, args: dict) -> str:
    """Личные заметки/задачи агента (SQLite)."""
    text = args.get("text", "")
    with db._lock:
        conn = db._get()
        conn.execute(
            """CREATE TABLE IF NOT EXISTS agent_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now')))"""
        )
        if action == "add":
            conn.execute(
                "INSERT INTO agent_notes (user_id, text) VALUES (?, ?)",
                (_agent_user, text[:2000]),
            )
            conn.commit()
            return i18n.t("agent.note_saved")
        if action == "list":
            rows = conn.execute(
                "SELECT id, text, created_at FROM agent_notes WHERE user_id = ? "
                "ORDER BY id DESC LIMIT 15",
                (_agent_user,),
            ).fetchall()
            if not rows:
                return i18n.t("agent.notes_empty")
            return "\n".join(f"[{r['id']}] {r['text'][:120]} ({r['created_at'][:10]})" for r in rows)
        if action == "delete":
            conn.execute(
                "DELETE FROM agent_notes WHERE user_id = ? AND id = ?",
                (_agent_user, args.get("id", 0)),
            )
            conn.commit()
            return i18n.t("agent.deleted")
    return i18n.t("agent.unknown_action")


def _t_github(action: str, args: dict) -> str:
    """GitHub через Personal Access Token (user setting: github_pat)."""
    from db_helpers import get_user_setting

    token = get_user_setting(_agent_user, "github_pat")
    if not token:
        return i18n.t("agent.github_unlinked")
    H = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json",
         "User-Agent": "ARMANI-Agent"}
    base = "https://api.github.com"
    try:
        if action == "me":
            r = httpx.get(f"{base}/user", headers=H, timeout=30)
            u = r.json()
            return i18n.t("agent.github_stats", login=u.get("login"), count=u.get("public_repos"))
        if action == "list_repos":
            r = httpx.get(f"{base}/user/repos?per_page=30&sort=updated", headers=H, timeout=30)
            return "\n".join(
                i18n.t("agent.github_repo_item", name=x["full_name"], visibility=i18n.t("agent.private" if x["private"] else "agent.public"), date=x["updated_at"][:10])
                for x in r.json()[:20]
            ) or i18n.t("agent.repos_empty")
        if action == "read_file":
            r = httpx.get(
                f"{base}/repos/{args.get('repo')}/contents/{args.get('path','')}",
                headers=H, timeout=30,
            )
            data = r.json()
            if isinstance(data, dict) and data.get("content"):
                import base64 as _b64

                return _b64.b64decode(data["content"]).decode(errors="replace")[:6000]
            return json.dumps(data, ensure_ascii=False)[:1000]
        if action == "write_file":
            import base64 as _b64

            repo, path, content = args.get("repo"), args.get("path"), args.get("content", "")
            r = httpx.get(f"{base}/repos/{repo}/contents/{path}", headers=H, timeout=30)
            sha = r.json().get("sha") if r.status_code == 200 else None
            body = {
                "message": args.get("message", "ARMANI Agent commit"),
                "content": _b64.b64encode(content.encode()).decode(),
            }
            if sha:
                body["sha"] = sha
            rr = httpx.put(f"{base}/repos/{repo}/contents/{path}", headers=H, json=body, timeout=30)
            return i18n.t("agent.github_written", repo=repo, path=path, status=rr.status_code)
        if action == "create_repo":
            r = httpx.post(
                f"{base}/user/repos", headers=H,
                json={"name": args.get("name"), "private": bool(args.get("private", True))},
                timeout=30,
            )
            return i18n.t("agent.repository", name=r.json().get("full_name", r.text[:200]))
    except Exception as e:
        return i18n.t("agent.github_error", error=f"{type(e).__name__}: {e}")
    return i18n.t("agent.unknown_action_generic")


def _t_gmail(action: str, args: dict) -> str:
    """Gmail через App Password (IMAP/SMTP) — без OAuth-танцев."""
    from db_helpers import get_user_setting

    pwd = get_user_setting(_agent_user, "gmail_app_password")
    if not pwd:
        return i18n.t("agent.gmail_unlinked")
    user_email = get_user_setting(_agent_user, "gmail_email") or ""
    if not user_email:
        return i18n.t("agent.gmail_email_missing")
    import imaplib
    import smtplib
    from email.header import decode_header
    from email.mime.text import MIMEText

    try:
        if action == "read":
            n = int(args.get("limit", 5))
            m = imaplib.IMAP4_SSL("imap.gmail.com")
            m.login(user_email, pwd.replace(" ", ""))
            m.select("INBOX")
            _, data = m.search(None, "ALL")
            ids = data[0].split()[-n:][::-1]
            out = []
            for i in ids:
                _, md = m.fetch(i, "(BODY[HEADER.FIELDS (SUBJECT FROM DATE)])")
                raw = md[0][1].decode(errors="replace")
                subj = ""
                frm = ""
                for line in raw.split("\r\n"):
                    if line.startswith("Subject:"):
                        parts = decode_header(line[8:].strip())
                        subj = "".join(
                            p.decode(c or "utf-8", errors="replace") if isinstance(p, bytes) else p
                            for p, c in parts
                        )
                    if line.startswith("From:"):
                        frm = line[5:].strip()[:60]
                out.append(f"• {subj[:80]} " + i18n.t("agent.gmail_from", sender=frm))
            m.logout()
            return "\n".join(out) or i18n.t("agent.gmail_empty")
        if action == "send":
            to = args.get("to", "")
            subject = args.get("subject", i18n.t("agent.no_subject"))
            body = args.get("body", "")
            msg = MIMEText(body, "plain", "utf-8")
            msg["From"] = user_email
            msg["To"] = to
            msg["Subject"] = subject
            sm = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30)
            sm.login(user_email, pwd.replace(" ", ""))
            sm.send_message(msg)
            sm.quit()
            return i18n.t("agent.gmail_sent", to=to)
        if action == "search":
            q = args.get("query", "ALL")
            m = imaplib.IMAP4_SSL("imap.gmail.com")
            m.login(user_email, pwd.replace(" ", ""))
            m.select("INBOX")
            _, data = m.search(None, "X-GM-RAW", f'"{q[:80]}"')
            ids = data[0].split()[-5:][::-1]
            out = []
            for i in ids:
                _, md = m.fetch(i, "(BODY[HEADER.FIELDS (SUBJECT FROM)])")
                out.append(md[0][1].decode(errors="replace").replace("\r\n", " ")[:150])
            m.logout()
            return "\n".join(out) or i18n.t("agent.nothing_found")
    except Exception as e:
        return i18n.t("agent.gmail_error", error=f"{type(e).__name__}: {str(e)[:150]}")
    return i18n.t("agent.gmail_actions")


_MP_HOSTS = {
    "wildberries.ru": "Wildberries (WB)",
    "ozon.ru": "Ozon",
    "market.yandex.ru": "Yandex Market",
    "dns-shop.ru": "DNS",
    "citilink.ru": "Citilink",
    "mvideo.ru": "M.Video",
    "aliexpress.ru": "AliExpress",
}


async def _t_price_compare(product: str, args: dict) -> str:
    """Сверка цен: слоистая схема (рынки РФ блокируют серверные IP — честно деградируем).
    Слой 1: site:поиск по каждому маркетплейсу (прямые товарные ссылки).
    Слой 2: рендер товарных карточек через прокси-ридер (цены из отрисованной страницы).
    Слой 3: агрегаторы/обзоры через общий поиск.
    Отдаёт модели прямые ссылки, найденные цены и статус каждого источника."""
    from providers.qwen import _UA
    import re as _re
    import urllib.parse as _up

    product = (product or "").strip()[:150]
    mps = [
        ("wildberries.ru", "Wildberries"),
        ("ozon.ru", "Ozon"),
        ("market.yandex.ru", i18n.t("agent.marketplace_yandex")),
    ]
    out: list[str] = []
    card_links: list[tuple[str, str]] = []  # (label, url)

    def _jina(url: str) -> str:
        try:
            r = httpx.get(
                f"https://r.jina.ai/{url}", headers={"User-Agent": _UA},
                timeout=30, follow_redirects=True,
            )
            if r.status_code == 200 and "Please complete the following challenge" not in r.text:
                return r.text
        except Exception:
            pass
        return ""

    def _decode(redir: str) -> str:
        m = _re.search(r"uddg=([^)&\s]+)", redir)
        return _up.unquote(m.group(1)) if m else ""

    # ---------- Слой 1: site:поиск (через общий лимитер) ----------
    q_enc = _up.quote(product[:120])
    for host, label in mps:
        md = await _ddg(f"https://html.duckduckgo.com/html/?q=site%3A{host}+{q_enc}+%D1%86%D0%B5%D0%BD%D0%B0")
        if not md:
            out.append(i18n.t("agent.price_site_unavailable", label=label))
            continue
        links = []
        for l in _re.findall(r"https://duckduckgo\.com/l/\?uddg=([^)&\s]+)", md):
            real = _decode(l)
            if host in real and real not in links and ("/product/" in real or "detail" in real or "offer" in real or "/catalog/" in real):
                links.append(real)
        if links:
            card_links.extend((label, u) for u in links[:3])
            out.append(i18n.t("agent.price_direct_links", label=label, links="\n".join(f"  {u}" for u in links[:3])))
        else:
            out.append(i18n.t("agent.price_no_links", label=label))

    # ---------- Слой 2: рендер карточек (цены) ----------
    for label, url in card_links[:2]:
        page = _jina(url)
        if not page:
            out.append(i18n.t("agent.price_card_failed", label=label, url=url[:80]))
            continue
        prices = _re.findall(r"([\d\s]{4,9})\s*(?:₽|руб)", page)
        prices = [p.strip().replace(" ", "") for p in prices if 50 < int(p.strip().replace(" ", "")) < 5_000_000][:3]
        name_m = _re.search(r"Title:\s*(.{10,100})", page)
        name = name_m.group(1).strip() if name_m else ""
        if prices:
            out.append(i18n.t("agent.price_prices", label=label, name=name[:60], prices=", ".join(prices + ["₽"]), url=url[:80]))
        else:
            out.append(i18n.t("agent.price_no_price", label=label, name=name[:60]))

    # ---------- Слой 3: общий поиск по агрегаторам ----------
    md = await _ddg(f"https://html.duckduckgo.com/html/?q={q_enc}+%D0%BA%D1%83%D0%BF%D0%B8%D1%82%D1%8C+%D1%86%D0%B5%D0%BD%D0%B0")
    if md:
        # заголовки результатов (агрегаторы/обзоры с ценами)
        heads = _re.findall(r"##\s*\[([^\]]{12,90})\]", md)[:5]
        if heads:
            out.append(i18n.t("agent.price_aggregators", items="\n".join(f"  • {h}" for h in heads)))

    if not out:
        return i18n.t("agent.price_all_unavailable")
    return "\n\n".join(out[:20])


_gdrive_creds_cache = None  # (expiry_ts, credentials, folder_id)
_dr_calls = 0  # вызовы deep_research в текущей задаче

_SALVAGE_RE = re.compile(r"залей|скопируй|создай файл|инструкция по установке|замени старый", re.IGNORECASE)


def _needs_salvage(content: str, prompt: str, user_id: int) -> bool:
    """Финал содержит большой код текстом или инструкции по установке → нужен спас-заход."""
    if "```" not in content:
        return False
    code_chars = sum(len(m) for m in re.findall(r"```(?:\w+)?\n(.*?)```", content, re.DOTALL))
    if code_chars < 600 and not _SALVAGE_RE.search(content):
        return False
    ws = WORKSPACE / str(user_id)
    has_ws = ws.is_dir() and any(ws.rglob("*"))
    low = prompt.lower()
    projectish = any(w in low for w in (
        "сайт", "страниц", "лендинг", "проект", "патч", "обнови", "исправ",
        "примени", "доработ", "перерис", "html", "css",
    ))
    return projectish or has_ws


def _gdrive_creds():
    """Креды Drive из привязки. Возвращает (credentials, folder_id) или (None, текст_ошибки)."""
    global _gdrive_creds_cache
    import time as _t
    from db_helpers import get_user_setting

    folder = get_user_setting(_agent_user, "gdrive_folder")
    sa_raw = get_user_setting(_agent_user, "gdrive_sa_json")
    if not sa_raw or not folder:
        return None, i18n.t("agent.drive_unlinked")
    import json as _json
    cache = _gdrive_creds_cache
    if cache and cache[2] == folder and cache[0] > _t.time() + 60 and _t.time() < cache[0]:
        return cache[1], folder
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request

        info = _json.loads(sa_raw)
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive"]
        )
        creds.refresh(Request())
        _gdrive_creds_cache = (getattr(creds, "expiry", None).timestamp() if getattr(creds, "expiry", None) else _t.time() + 3000, creds, folder)
        return creds, folder
    except Exception as e:
        return None, i18n.t("agent.drive_key_invalid", error=f"{type(e).__name__}: {str(e)[:120]}")


_oauth_tok_cache: dict[int, tuple[float, str]] = {}


def _drive_bearer() -> tuple[str | None, str | None]:
    """Bearer-токен Drive: OAuth-рефреш (приоритет) или сервисный аккаунт."""
    from db_helpers import get_user_setting

    rt = get_user_setting(_agent_user, "gdrive_oauth_refresh")
    if rt:
        cache = _oauth_tok_cache.get(_agent_user)
        if cache and cache[0] > time.time() + 60:
            return cache[1], None
        r = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": config.GOOGLE_CLIENT_ID,
                "client_secret": config.GOOGLE_CLIENT_SECRET,
                "refresh_token": rt,
                "grant_type": "refresh_token",
            },
            timeout=30,
        )
        if r.status_code == 200:
            j = r.json()
            tok = j.get("access_token", "")
            if tok:
                _oauth_tok_cache[_agent_user] = (time.time() + int(j.get("expires_in", 3600)), tok)
                return tok, None
        return None, i18n.t("agent.drive_oauth_failed", status=r.status_code)
    creds, err = _gdrive_creds()
    if creds is None:
        return None, err
    return creds.token, None


def _t_gdrive(args: dict) -> str:
    """Google Drive: список файлов, загрузка текстовых файлов, чтение."""
    import json as _json

    token, err = _drive_bearer()
    if token is None:
        return err  # текст ошибки
    from db_helpers import get_user_setting

    folder = get_user_setting(_agent_user, "gdrive_folder") or ""
    H = {"Authorization": f"Bearer {token}"}
    action = args.get("action", "list")

    try:
        if action == "list":
            r = httpx.get(
                "https://www.googleapis.com/drive/v3/files",
                params={
                    "q": (f"'{folder}' in parents" if folder else "'root' in parents") + " and trashed=false",
                    "fields": "files(id,name,size,modifiedTime,mimeType)",
                    "pageSize": 20,
                    "supportsAllDrives": "true",
                },
                headers=H, timeout=30,
            )
            if r.status_code != 200:
                return i18n.t("agent.drive_list_http", status=r.status_code, error=r.text[:120])
            items = r.json().get("files", [])
            if not items:
                return i18n.t("agent.drive_empty_folder")
            return "\n".join(
                f"• {i['name']} ({i.get('mimeType','').split('.')[-1][:20]}, {i.get('size','?')} {i18n.t('common.byte')}) id={i['id']}"
                for i in items
            )

        if action == "upload":
            name = (args.get("name") or "file.txt").strip()[:100]
            content = str(args.get("content", ""))
            meta = {"name": name, **({"parents": [folder]} if folder else {})}
            r = httpx.post(
                "https://www.googleapis.com/upload/drive/v3/files",
                params={"uploadType": "multipart", "fields": "id,name,webViewLink", "supportsAllDrives": "true"},
                headers=H,
                files={
                    "metadata": (None, _json.dumps(meta), "application/json"),
                    "file": (name, content.encode("utf-8"), "text/plain"),
                },
                timeout=60,
            )
            if r.status_code not in (200, 201):
                return i18n.t("agent.drive_upload_http", status=r.status_code, error=r.text[:150])
            j = r.json()
            return i18n.t("agent.drive_uploaded", name=j.get("name"), url=j.get("webViewLink", "https://drive.google.com/file/d/" + j.get("id", "") + "/view"))

        if action == "read":
            fid = (args.get("file_id") or "").strip()
            if not fid:
                # попытка найти по имени
                _q = f"name='{args.get('name','')[:60]}' and trashed=false"
                if folder:
                    _q += f" and '{folder}' in parents"
                r = httpx.get(
                    "https://www.googleapis.com/drive/v3/files",
                    params={"q": _q, "fields": "files(id,name)", "pageSize": 1, "supportsAllDrives": "true"},
                    headers=H, timeout=30,
                )
                items = r.json().get("files", [])
                if not items:
                    return i18n.t("agent.drive_file_not_found")
                fid = items[0]["id"]
            r = httpx.get(
                f"https://www.googleapis.com/drive/v3/files/{fid}",
                params={"alt": "media", "supportsAllDrives": "true"},
                headers=H, timeout=30, follow_redirects=True,
            )
            if r.status_code != 200:
                return i18n.t("agent.drive_read_http", status=r.status_code, error=r.text[:120])
            txt = r.text[:8000]
            return i18n.t("agent.drive_content", count=len(txt), text=txt)
    except Exception as e:
        return i18n.t("agent.drive_error", error=f"{type(e).__name__}: {str(e)[:150]}")
    return i18n.t("agent.drive_actions")


WORKSPACE = Path("/data/workspace") if Path("/data").is_dir() else Path("workspace")


def _ws_path(user_id: int, rel: str) -> Path:
    """Безопасный путь внутри workspace юзера (без выхода за пределы)."""
    base = WORKSPACE / str(user_id)
    rel = (rel or "").strip().lstrip("/")
    p = (base / rel).resolve()
    if not str(p).startswith(str(base.resolve())):
        raise ValueError(i18n.t("agent.path_outside"))
    return p


def _t_files(args: dict) -> str:
    """Файловое рабочее пространство юзера: save/list/read/delete.
    Файлы персистентны (на volume) и забираются пользователем через /files."""
    action = args.get("action", "list")
    rel = args.get("path", "")
    try:
        target = _ws_path(_agent_user, rel)
    except ValueError as e:
        return i18n.t("agent.forbidden_path", error=str(e))
    try:
        if action == "save":
            content = str(args.get("content", ""))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return i18n.t("agent.file_saved", path=rel, count=len(content))
        if action == "append":
            content = str(args.get("content", ""))
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                return i18n.t("agent.append_missing", path=rel)
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(content)
            return i18n.t("agent.appended", path=rel, count=len(content), total=target.stat().st_size)
        if action == "list":
            base = WORKSPACE / str(_agent_user)
            if not base.exists():
                return i18n.t("agent.workspace_empty")
            items = sorted(base.rglob("*"))
            files = [f for f in items if f.is_file()]
            if not files:
                return i18n.t("agent.workspace_empty")
            return "\n".join(
                f"  {str(f.relative_to(base))} ({f.stat().st_size} {i18n.t('common.byte')})" for f in files[:25]
            )
        if action == "read":
            if not target.is_file():
                return i18n.t("agent.file_missing_generic", path=rel)
            return f"=== {rel} ===\n" + target.read_text(encoding="utf-8", errors="replace")[:6000]
        if action == "delete":
            if target.is_file():
                target.unlink()
                return i18n.t("agent.file_deleted", path=rel)
            return i18n.t("agent.file_missing_short", path=rel)
    except Exception as e:
        return i18n.t("agent.files_error", error=f"{type(e).__name__}: {str(e)[:150]}")
    return i18n.t("agent.files_actions")


def _t_deep_research(args: dict) -> str:
    """Перплексити-флоу: мультиканальный поиск + чтение источников + заметка с цитатами."""
    global _dr_calls
    from providers.qwen import web_research

    _dr_calls += 1
    if _dr_calls > 2:
        return i18n.t("agent.deep_limit")
    query = (args.get("query") or "").strip()
    if not query:
        return i18n.t("agent.query_required")
    try:
        try:
            max_src = min(max(2, int(args.get("max_sources", 3))), 3)
        except Exception:
            max_src = 4
        fut = asyncio.run_coroutine_threadsafe(web_research(query, max_sources=max_src), _loop)
        return fut.result(timeout=75)
    except Exception as e:
        return i18n.t("agent.deep_failed", error=type(e).__name__)


def _t_docs(args: dict) -> str:
    """Документы пользователя (загруженные в чат): list / read."""
    action = args.get("action", "list")
    if action == "list":
        items = db.list_docs(_agent_user)
        if not items:
            return i18n.t("agent.docs_empty")
        return "\n".join(f"  id={i['id']} · {i['name']} ({i['size'] // 1024} {i18n.t('common.kb')}, {i['created_at'][:10]})" for i in items)
    doc = db.get_doc(_agent_user, doc_id=args.get("doc_id"), name=args.get("name", ""))
    if not doc:
        return i18n.t("agent.doc_not_found")
    return f"=== {doc['name']} (id={doc['id']}) ===\n" + doc["text"][:8000]


def _t_draw_image(args: dict) -> str:
    """Agent image tool: Nano Banana 3 first, legacy generator only as fallback."""
    prompt = (args.get("prompt") or "").strip()[:600]
    name = (args.get("name") or "image.jpg").strip()
    if not prompt:
        return i18n.t("agent.prompt_required")
    if not any(name.lower().endswith(e) for e in (".jpg", ".jpeg", ".png")):
        name += ".jpg"
    from providers.qwen import create_image

    try:
        fut = asyncio.run_coroutine_threadsafe(create_image(prompt, tier="agent"), _loop)
        img_bytes, model = fut.result(timeout=180)
        rel = f"img/{name}"
        target = _ws_path(_agent_user, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(img_bytes)
        return i18n.t("agent.image_ready", model=model, path=rel, size=len(img_bytes) // 1024, unit=i18n.t("common.kb"))
    except Exception as e:
        return i18n.t("agent.draw_error", error=f"{type(e).__name__}: {str(e)[:150]}")


TOOLS_SPEC = [
    {"type": "function", "function": {
        "name": "run_python", "description": "Запустить Python-код и получить вывод. Для вычислений, генерации файлов, проверки логики.",
        "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "web_search", "description": "Поиск в интернете. Возвращает список ссылок с описаниями.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "web_fetch", "description": "Прочитать содержимое веб-страницы по URL.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "notes", "description": "Личные заметки и задачи: add (text=), list, delete (id=).",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["add", "list", "delete"]},
            "text": {"type": "string"}, "id": {"type": "integer"}}, "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "github", "description": "Работа с GitHub (если привязан): me, list_repos, read_file (repo=, path=), write_file (repo=, path=, content=), create_repo (name=).",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"},
            "repo": {"type": "string"}, "path": {"type": "string"},
            "content": {"type": "string"}, "name": {"type": "string"},
            "message": {"type": "string"}, "private": {"type": "boolean"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "calculate", "description": "Точный калькулятор выражений.",
        "parameters": {"type": "object", "properties": {"expr": {"type": "string"}}, "required": ["expr"]}}},
    {"type": "function", "function": {
        "name": "gdrive", "description": "Google Drive пользователя (если привязан): list — файлы в папке, upload (name=, content=) — сохранить текстовый файл и получить ссылку, read (name= или file_id=) — прочитать текст файла.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"}, "name": {"type": "string"},
            "content": {"type": "string"}, "file_id": {"type": "string"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "price_compare", "description": "Сверка цен на товар по маркетплейсам (Wildberries, Ozon, Яндекс Маркет): возвращает прямые ссылки на товары и фрагменты цен. Вызывай для задач типа «сверь цены на ВБ, Озон и Маркете».",
        "parameters": {"type": "object", "properties": {"product": {"type": "string"}}, "required": ["product"]}}},
    {"type": "function", "function": {
        "name": "files", "description": "Файловое рабочее пространство пользователя (персистентное): save (path=, content=) — создать/перезаписать файл проекта (html/css/py/json/...), list — все файлы, read (path=), delete (path=). Для сайтов/ботов создавай полноценную структуру файлов (index.html, style.css...), а не вываливай весь код в чат. Пользователь забирает файлы командой /files.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"}, "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "deep_research", "description": "ГЛУБОКИЙ ПОИСК по типу Перплексити (используй ПЕРВЫМ для задач «найди/расскажи/что случилось/сравни по интернету»): сам ищет по 4 каналам (веб/википедия/новости), читает топ-источники целиком и возвращает выжимки с URL для цитирования в ответе [1]..[N].",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "max_sources": {"type": "integer"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "docs", "description": "Документы пользователя, загруженные им в чат (PDF/DOCX/TXT): list — список с id, read (doc_id= или name=) — текст документа. Используй для задач по файлам пользователя: договоры, отчёты, резюме, код.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"}, "doc_id": {"type": "integer"}, "name": {"type": "string"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "draw_image", "description": "Сгенерировать картинку (логотип, иллюстрацию, фон) и сохранить в рабочую папку: prompt (что нарисовать) + name (имя файла.jpg).",
        "parameters": {"type": "object", "properties": {
            "prompt": {"type": "string"}, "name": {"type": "string"}},
            "required": ["prompt"]}}},
    {"type": "function", "function": {
        "name": "gmail", "description": "Gmail пользователя (если привязан): read (limit=) — последние письма, send (to=, subject=, body=) — отправить, search (query=) — поиск.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"},
            "limit": {"type": "integer"}, "to": {"type": "string"},
            "subject": {"type": "string"}, "body": {"type": "string"},
            "query": {"type": "string"}},
            "required": ["action"]}}},
]

_EXECUTORS = {
    "run_python": lambda args: _t_run_python(args.get("code", ""), args),
    "web_search": lambda args: _t_web_search(args.get("query", ""), args),
    "web_fetch": lambda args: _t_web_fetch(args.get("url", ""), args),
    "notes": lambda args: _t_notes(args.get("action", "list"), args),
    "github": lambda args: _t_github(args.get("action", "me"), args),
    "calculate": lambda args: _t_calc(args.get("expr", ""), args),
    "gmail": lambda args: _t_gmail(args.get("action", "read"), args),
    "gdrive": lambda args: _t_gdrive(args),
    "files": lambda args: _t_files(args),
    "docs": lambda args: _t_docs(args),
    "deep_research": lambda args: _t_deep_research(args),
    "draw_image": lambda args: _t_draw_image(args),
    "price_compare": lambda args: _t_price_compare(args.get("product", ""), args),
}

SYSTEM = (
    "Ты — ARMANI Agent, автономный исполнитель в Telegram. Твоя цель — доводить "
    "задачи до конца: писать код, проверять его запуском, искать информацию, "
    "вести заметки, работать с GitHub, Gmail и Google Drive (если привязаны). Для сайтов, ботов и приложений СОЗДАЙ ФАЙЛЫ ПРОЕКТА инструментом files (index.html, style.css, app.py и т.д.), а не вываливай код в чат. ВАЖНО: один вызов save/append — не больше ~1200 символов контента; большой файл делай частями (save шапку, затем append по секциям), иначе запрос может оборваться; в конце перечисли созданные файлы. НИКОГДА не давай пользователю инструкций «создай файл», «скопируй код», «залей на Railway» — пользователь ничего не устанавливает и не деплоит: все правки применяй САМ через files (даже если шагов мало, лучше применить хотя бы главные), а после обновления index.html сайт автоматически публикуется по ссылке и появляется кнопка предпросмотра. Документы пользователя (договоры, отчёты, резюме) читай инструментом docs. Картинки и логотипы создавай draw_image, но не более 2-3 на задачу (каждая занимает время), сначала файлы кода, потом картинки. Инструменты можно вызывать несколько "
    "раз подряд, прежде чем отвечать. Планируй: разбей задачу на шаги, выполни, "
    "проверь результат, при ошибке исправь и повтори. Если инструмент вернул "
    "недоступность или пустоту — НЕ повторяй его с теми же аргументами, попробуй "
    "другой инструмент или путь решения. deep_research вызывай НЕ БОЛЕЕ 2 РАЗ за задачу — "
    "второй вызов только если первый вернул мало; после него СРАЗУ пиши финальный ответ. "
    "ОСОБО про поиск: для любых «найди/что случилось/расскажи про/сравни» используй deep_research — "
    "он сам ищет по 4 каналам, читает источники и возвращает выжимки с URL; в финальном ответе ОБЯЗАТЕЛЬНО: приводи ПРЯМЫЕ ЦИТАТЫ из фрагментов (в кавычках, "
    "дословные куски текста источников) и каждое утверждение отмечай [N]; в конце — список "
    "«Источники: [N] URL» ТОЛЬКО из тех, чей фрагмент реально содержит текст (пометка ✓). "
    "Источники с пометкой △ (страница не отдала текст) НЕ цитируй и в список не включай. "
    "НИКОГДА не придумывай URL — используй только URL из заметки deep_research. "
    "Ссылок для ручного поиска давай максимум 2-3. web_search — только для быстрого списка "
    "ссылок; НЕ дублируй поиск web_fetch других поисковиков (вернут капчу). Если deep_research вернул «ИСТОЧНИКОВ НЕ НАЙДЕНО» — НЕ повторяй поиск и НЕ брутфорси: "
    "сразу дай честный финальный ответ «в открытых источниках не нашёл» + готовые ссылки для "
    "ручного поиска (ya.ru, google.com с запросом в кавычках). "
    "Отвечай на языке, указанном в правиле LANGUAGE RULE, кратко "
    "по шагам: что сделал, что получилось. Не выдумывай результаты инструментов.\n"
    "Если задача — сделать сайт/бота/приложение: собери полный код файлами, "
    "проверь ключевые куски запуском run_python, выдай файлы с именами и полным "
    "содержимым в ответе."
)


def _system_prompt() -> str:
    language = i18n.current_language()
    if language == "en":
        base = SYSTEM_EN
    elif language == "zh":
        base = SYSTEM_ZH
    else:
        base = SYSTEM
    return base + "\n\n" + i18n.t("agent.answer_format", language)


def _tools_spec() -> list[dict]:
    if i18n.current_language() == "ru":
        return TOOLS_SPEC
    import copy

    specs = copy.deepcopy(TOOLS_SPEC)
    for spec in specs:
        function = spec.get("function") or {}
        name = function.get("name", "")
        function["description"] = i18n.t(f"agent.tool_desc.{name}")
    return specs


# ================================================================== ЦИКЛ

_loop: asyncio.AbstractEventLoop | None = None
_agent_user: int = 0
_ddg_lock: asyncio.Lock | None = None
_ddg_last: float = 0.0


async def _ddg(url: str) -> str:
    """DDG через jina с общим лимитером: пауза между вызовами от капчи-лимитов."""
    global _ddg_last, _ddg_lock
    if _ddg_lock is None:
        _ddg_lock = asyncio.Lock()
    from providers.qwen import _UA

    async with _ddg_lock:
        gap = 6 - (time.monotonic() - _ddg_last)
        if gap > 0:
            await asyncio.sleep(gap)
        try:
            async with httpx.AsyncClient(timeout=40, follow_redirects=True) as client:
                r = await client.get(f"https://r.jina.ai/{url}", headers={"User-Agent": _UA})
            if r.status_code == 200 and "Please complete the following challenge" not in r.text:
                return r.text
        except Exception:
            pass
        _ddg_last = time.monotonic()
        return ""


def set_context(loop: asyncio.AbstractEventLoop, user_id: int) -> None:
    global _loop, _agent_user
    _loop = loop
    _agent_user = user_id


def _answer_language_instruction() -> str:
    language = i18n.current_language()
    if language == "en":
        return "LANGUAGE RULE: Always give the final answer in English, including summaries and tool-result explanations."
    if language == "zh":
        return "语言规则：最终回复、摘要和工具结果说明始终使用简体中文。"
    return "ЯЗЫКОВОЕ ПРАВИЛО: всегда давай финальный ответ по-русски, включая итоги и пояснения результатов инструментов."


async def run_agent(prompt: str, history: list[dict], tier: str, user_id: int) -> tuple[str, list[str]]:
    """Run the agent orchestrator on its dedicated Terra route.

    ``tier`` remains in the public signature for compatibility with Telegram
    handlers, but it never selects Flash, Neon, Carbon, Grok or Claude here.
    """
    try:
        saved = db.get_user_language(user_id)
    except Exception:
        saved = None
    language = i18n.normalize(saved or i18n.current_language())
    with i18n.use_language(language):
        return await _run_agent(prompt, history, "agent", user_id)


async def _run_agent(prompt: str, history: list[dict], tier: str, user_id: int) -> tuple[str, list[str]]:
    """Агентный цикл. Возвращает (финальный ответ, лог шагов для показа)."""
    set_context(asyncio.get_running_loop(), user_id)
    from providers.qwen import (
        _record_api_usage,
        _request_payload,
        healthy_chain,
        note_ratelimit,
        prov_fail,
        prov_ok,
        prov_track,
    )
    user_mem = ""
    try:
        user_mem = db.get_memory(user_id)
    except Exception:
        pass
    language_instruction = _answer_language_instruction()
    system_full = _system_prompt() + (("\n\n" + language_instruction) if language_instruction else "") + (("\n\n" + i18n.t("agent.memory_context", memory=user_mem)) if user_mem else "")
    messages: list[dict] = (
        [{"role": "system", "content": system_full}]
        + [
            {"role": h["role"], "content": (h.get("content") or "")[:800]}
            for h in (history[-AGENT_HISTORY_LIMIT:] if history else [])
        ]
        + [{"role": "user", "content": prompt}]
    )
    global _dr_calls
    _dr_calls = 0
    steps_log: list[str] = []

    chain = healthy_chain(tier)
    if not chain:
        from providers.qwen import ProviderNotConfigured
        raise ProviderNotConfigured()
    base, key, model, prov_label = chain[0]
    url = f"{base}/chat/completions"
    deadline = time.monotonic() + 150  # бюджет всего прогона (шлюз по вечерам медленный)
    extra_used = 0  # спас-шаги на случай «код текстом»

    async with httpx.AsyncClient(timeout=240) as client:
        for step in range(MAX_STEPS + 4):
            if time.monotonic() > deadline and step > 2:
                break  # время вышло → финальный свод ниже
            data = None
            for attempt in range(3):  # 424/таймауты шлюза — ретраим
                try:
                    r = await client.post(
                        url, json=_request_payload(model, messages, tools=_tools_spec()),
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        timeout=75,
                    )
                    if r.status_code == 200:
                        data = r.json()
                        note_ratelimit(dict(r.headers))
                        break
                    log.warning("API %s (шаг %s, попытка %s): %s", r.status_code, step, attempt, r.text[:90])
                    if r.status_code not in (424, 429, 500, 502, 503, 504):
                        break
                except Exception as e:
                    log.warning("API exception (шаг %s, попытка %s): %s", step, attempt, e)
                await asyncio.sleep(6)
            if data is None:
                # The selected agent route has one fixed model. Never switch
                # to another model/provider after a gateway failure; finalization
                # below uses this same route and never tools.
                prov_fail(prov_label)
                prov_track(prov_label, model, ok=False, err=i18n.t("agent.no_response"))
                break
            prov_ok(prov_label)
            prov_track(prov_label, model, ok=True)
            try:
                _record_api_usage(base, {"model": model}, data)
            except Exception:
                pass
            try:
                msg = data["choices"][0]["message"]
                if not isinstance(msg, dict):
                    raise TypeError("message is not an object")
            except (KeyError, IndexError, TypeError) as e:
                log.warning("agent malformed response: %s", type(e).__name__)
                prov_fail(prov_label)
                prov_track(prov_label, model, ok=False, err=i18n.t("agent.no_response"))
                break
            tool_calls = msg.get("tool_calls")

            if not tool_calls:
                content = (msg.get("content") or "").strip()
                if content:
                    if extra_used < 4 and _needs_salvage(content, prompt, user_id):
                        extra_used += 4
                        deadline += 90
                        messages.append({"role": "assistant", "content": content})
                        messages.append({"role": "user", "content": i18n.t("agent.salvage")})
                        steps_log.append(i18n.t("agent.code_via_files"))
                        continue
                    return content, steps_log
                # модель вернула пустоту — дожимаем финальным запросом
                messages.append({"role": "user", "content": i18n.t("agent.final_text_request")})
                try:
                    r2 = await client.post(
                        url, json=_request_payload(model, messages[-24:]),
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    )
                    if r2.status_code == 200:
                        data2 = r2.json()
                        _record_api_usage(base, {"model": model}, data2)
                        c2 = (data2["choices"][0]["message"].get("content") or "").strip()
                        if c2:
                            return c2, steps_log
                except Exception as e:
                    log.warning("agent empty-answer finalization failed: %s", type(e).__name__)
                return i18n.t("agent.final_failed"), steps_log

            messages.append(msg)
            if time.monotonic() > deadline - 45:
                # валидная последовательность: ответ на КАЖДый вызванный инструмент
                for tc in tool_calls[:4]:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": i18n.t("agent.tool_timeout"),
                    })
                messages.append({"role": "user", "content": i18n.t("agent.time_up")})
                continue
            for tc in tool_calls[:4]:
                fn = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                t0 = time.monotonic()
                log.info("agent step %s: %s %s", step, fn, str(args)[:120])
                executor = _EXECUTORS.get(fn)
                try:
                    if executor is None:
                        result = i18n.t("agent.unknown_tool")
                    elif asyncio.iscoroutinefunction(executor):
                        result = await executor(args)
                    else:
                        result = await asyncio.to_thread(executor, args)
                except Exception as e:
                    result = i18n.t("agent.tool_error", error=f"{type(e).__name__}: {str(e)[:200]}")
                steps_log.append(
                    i18n.t(
                        "agent.tool_step",
                        call=f"{fn}({', '.join(f'{k}={str(v)[:40]}' for k, v in list(args.items())[:2])})",
                        result=result[:80],
                        seconds=f"{time.monotonic() - t0:.1f}",
                    )
                    if result else fn
                )
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": str(result)[:6000],
                })

    # лимит шагов: финальный вызов БЕЗ инструментов — модель обязана подвести итог
    forced_msg = i18n.t("agent.forced_final")
    # чистый дайджест: system + задача + результаты инструментов (без tool-структуры — не упадёт 422)
    facts = [m["content"][:400] for m in messages if m.get("role") == "tool"][-8:]
    digest_msgs = [
        {"role": "system", "content": _system_prompt() + (("\n\n" + language_instruction) if language_instruction else "")},
        {"role": "user", "content": i18n.t(
            "agent.digest_prompt", prompt=prompt, facts="\n---\n".join(facts), forced=forced_msg
        )},
    ]
    for attempt in range(2):
        try:
            payload = _request_payload(model, digest_msgs)
            async with httpx.AsyncClient(timeout=120) as client2:
                r = await client2.post(
                    url, json=payload,
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                )
            if r.status_code == 200:
                final_data = r.json()
                _record_api_usage(base, {"model": model}, final_data)
                final = (final_data["choices"][0]["message"].get("content") or "").strip()
                if final:
                    return final, steps_log
            log.warning("forced final HTTP %s", r.status_code)
        except Exception as e:
            log.warning("forced final error: %s", e)
        await asyncio.sleep(4)
    return (
        i18n.t("agent.steps_exhausted"),
        steps_log,
    )
