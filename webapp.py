"""Мини-приложение Telegram: страница полного ответа с кнопкой «Копировать».

Ничего лишнего: запрос, ответ нейронки, копирование. Тёмная тема ARMANI.
"""

import html

from sanitizer import _math_to_unicode
import re
import secrets
import time

import httpx
from aiohttp import web

import config
import db
import db_helpers

CODE_RE = re.compile(r"```(\w+)?\n(.*?)```", re.DOTALL)

_HEAD_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_LIST_RE = re.compile(r"^\s*([-*•]|\d+[.)])\s+(.*)$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:\-|]+\|?\s*$")
_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITAL_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_CODE_IN_RE = re.compile(r"`([^`]+)`")


def _inline(s: str) -> str:
    """Инлайн-разметка (строка уже экранирована от HTML)."""
    s = _LINK_RE.sub(r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    s = _BOLD_RE.sub(r"<strong>\1</strong>", s)
    s = _ITAL_RE.sub(r"<em>\1</em>", s)
    s = _CODE_IN_RE.sub(r"<code>\1</code>", s)
    return s


def _md_blocks(text: str) -> str:
    """Markdown-блоки без кодовых ограждений -> HTML."""
    out: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        m = _HEAD_RE.match(line)
        if m:
            lvl = min(len(m.group(1)) + 1, 4)  # # -> h2, ## -> h3 ...
            out.append(f"<h{lvl}>{_inline(html.escape(m.group(2).strip()))}</h{lvl}>")
            i += 1
            continue
        if line.strip().startswith("|"):
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                raw = lines[i].strip().strip("|")
                cells = [c.strip() for c in raw.split("|")]
                if not _TABLE_SEP_RE.match(lines[i]):
                    rows.append(cells)
                i += 1
            if rows:
                head = rows[0]
                body = rows[1:]
                t = "<div class='tblwrap'><table><thead><tr>"
                t += "".join(f"<th>{_inline(html.escape(c))}</th>" for c in head)
                t += "</tr></thead><tbody>"
                for r in body:
                    r = r + [""] * (len(head) - len(r))
                    t += "<tr>" + "".join(f"<td>{_inline(html.escape(c))}</td>" for c in r[: len(head)]) + "</tr>"
                t += "</tbody></table></div>"
                out.append(t)
            continue
        m = _LIST_RE.match(line)
        if m:
            ordered = m.group(1).isdigit()
            items: list[str] = []
            while i < len(lines):
                mm = _LIST_RE.match(lines[i])
                if not mm:
                    break
                items.append(_inline(html.escape(mm.group(2).strip())))
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{it}</li>" for it in items) + f"</{tag}>")
            continue
        stripped = line.strip()
        if stripped.startswith(">"):
            quote: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(_inline(html.escape(lines[i].strip()[1:].strip())))
                i += 1
            out.append("<blockquote>" + "<br>".join(quote) + "</blockquote>")
            continue
        if len(stripped) >= 3 and set(stripped) <= set("-—•*"):
            out.append("<hr>")
            i += 1
            continue
        para: list[str] = []
        while i < len(lines):
            cur = lines[i]
            if (
                not cur.strip()
                or _HEAD_RE.match(cur)
                or cur.strip().startswith("|")
                or _LIST_RE.match(cur)
                or cur.strip().startswith(">")
            ):
                break
            para.append(_inline(html.escape(cur.rstrip())))
            i += 1
        if para:
            out.append("<p>" + "<br>".join(para) + "</p>")
    return "".join(out)


def _answer_html(answer: str) -> str:
    """Ответ -> HTML: markdown-разметка + код в <pre> с кнопкой копирования."""
    out: list[str] = []
    parts = CODE_RE.split(answer)
    for idx, part in enumerate(parts):
        rem = idx % 3
        if rem == 1:  # язык кодового блока
            continue
        if rem == 2:  # код
            lang = parts[idx - 1] or "код"
            out.append(
                f"<div class='codebox'><div class='codebar'>"
                f"<span>{html.escape(lang)}</span>"
                f"<button onclick='copyEl(this)'>копировать</button></div>"
                f"<pre><code>{html.escape(part.rstrip())}</code></pre></div>"
            )
            continue
        md = _md_blocks(_math_to_unicode(part))
        if md:
            out.append(md)
    return "".join(out).strip() or "<p>(пусто)</p>"


PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ARMANI AI — ответ</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d0d0f;color:#e9e9ee;font:15px/1.55 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;padding:14px 14px 40px}
.hdr{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.logo{width:30px;height:30px;border-radius:9px;background:#fff;color:#000;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:17px;font-family:Arial}
.brand{font-weight:700;font-size:15px;letter-spacing:.12em}
.card{background:#16161a;border:1px solid #26262c;border-radius:14px;padding:13px;margin-bottom:12px}
.lbl{font-size:11px;letter-spacing:.14em;color:#8b8b94;text-transform:uppercase;margin-bottom:7px}
.txt{white-space:pre-wrap;word-wrap:break-word}
#answer p{margin:0 0 10px;line-height:1.6}
#answer h2,#answer h3,#answer h4{color:#fff;margin:18px 0 8px;line-height:1.3}
#answer h2{font-size:18px}#answer h3{font-size:16px}#answer h4{font-size:14.5px;color:#c9c9d4}
#answer strong{color:#fff}
#answer em{color:#c9c9d4}
#answer code{background:#23232b;border:1px solid #30303a;border-radius:6px;padding:1px 6px;font:12.5px ui-monospace,Menlo,Consolas,monospace;color:#b8a6ff;word-break:break-word}
#answer .tblwrap{overflow-x:auto;margin:0 0 12px;border-radius:10px;border:1px solid #26262c}
#answer table{width:100%;border-collapse:collapse;font-size:13.5px}
#answer th{background:#1f1f26;color:#cfcfda;text-align:left;padding:7px 10px;border:1px solid #2c2c34;font-weight:600;white-space:nowrap}
#answer td{padding:6px 10px;border:1px solid #26262c;color:#d8d8e0}
#answer tr:nth-child(even) td{background:#191920}
#answer ul,#answer ol{margin:0 0 12px 22px;line-height:1.55}
#answer li{margin:0 0 5px}
#answer hr{border:0;border-top:1px solid #2c2c34;margin:14px 0}
#answer blockquote{border-left:3px solid #7c5cff;background:#1a1a22;padding:8px 12px;margin:0 0 12px;border-radius:0 10px 10px 0;color:#c9c9d4}
#answer a{color:#9d8cff}
.codebox{background:#16161a;border:1px solid #26262c;border-radius:14px;overflow:hidden;margin-bottom:12px}
.codebar{display:flex;justify-content:space-between;align-items:center;background:#1c1c21;padding:8px 13px;font-size:12px;color:#8b8b94}
.codebar button{background:#2c2c33;color:#e9e9ee;border:0;border-radius:8px;padding:5px 12px;font-size:12px;cursor:pointer}
.codebar button:active{background:#3a3a42}
pre{padding:13px;overflow-x:auto;font:12.5px/1.5 ui-monospace,Menlo,Consolas,monospace;color:#dcdce4}
.big{position:fixed;left:14px;right:14px;bottom:12px;background:#fff;color:#000;border:0;border-radius:13px;padding:14px;font-size:15px;font-weight:700;cursor:pointer;box-shadow:0 6px 24px rgba(0,0,0,.5)}
.big:active{background:#d8d8d8}
.done{background:#1d1d22!important;color:#9d9da6!important}
</style></head><body>
<div class="hdr"><div class="logo">A</div><div class="brand">ARMANI AI</div></div>
<div class="card"><div class="lbl">Запрос</div><div class="txt">__REQUEST__</div></div>
<div class="lbl">Ответ нейронки</div>
<div id="answer">__ANSWER__</div>
<button class="big" onclick="copyAll(this)">Скопировать всё</button>
<script>
function copyEl(btn){
  const code=btn.closest('.codebox').querySelector('code').innerText;
  copyText(code,btn);
}
function copyAll(btn){
  copyText(document.body.innerText.replace('Скопировать всё','').trim(),btn);
}
function copyText(text,btn){
  const ok=()=>{const old=btn.innerText;btn.innerText='Скопировано';btn.classList.add('done');
    setTimeout(()=>{btn.innerText=old;btn.classList.remove('done');},1600);};
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(text).then(ok).catch(()=>fallback(text,ok));
  }else fallback(text,ok);
}
function fallback(text,ok){
  const ta=document.createElement('textarea');ta.value=text;
  ta.style.cssText='position:fixed;opacity:0';document.body.appendChild(ta);
  ta.focus();ta.select();try{document.execCommand('copy');ok();}catch(e){}
  document.body.removeChild(ta);
}
</script></body></html>"""


# ------------------------------------------------- Google OAuth (Drive)

_oauth_states: dict[str, tuple[int, float]] = {}


def _oauth_page(title: str, body: str, ok: bool = True) -> web.Response:
    color = "#31c48d" if ok else "#f97066"
    return web.Response(
        text=(
            "<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)}</title><style>"
            "body{background:#0d0d0f;color:#e9e9ee;font:16px/1.5 -apple-system,'Segoe UI',Roboto,sans-serif;"
            "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}"
            ".c{max-width:420px;padding:32px;border:1px solid #26262c;border-radius:16px;text-align:center}"
            f"h1{{color:{color};font-size:20px}}p{{color:#9d9da6}}"
            "</style></head><body><div class=\"c\"><h1>"
            + html.escape(title) + "</h1><p>" + body + "</p></div></body></html>"
        ),
        content_type="text/html", headers={"Cache-Control": "no-store"},
    )


async def oauth_start(request: web.Request) -> web.StreamResponse:
    if not config.GOOGLE_READY:
        return _oauth_page("Не настроено", "OAuth Google ещё не подключён к боту.", ok=False)
    try:
        uid = int(request.query["uid"])
    except Exception:
        return _oauth_page("Ошибка", "Неверная ссылка.", ok=False)
    state = secrets.token_urlsafe(16)
    _oauth_states[state] = (uid, time.time())
    while len(_oauth_states) > 500:  # мусор не копим
        _oauth_states.pop(next(iter(_oauth_states)))
    from urllib.parse import urlencode

    q = urlencode({
        "client_id": config.GOOGLE_CLIENT_ID,
        "redirect_uri": config.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/drive.file",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    })
    raise web.HTTPFound(f"https://accounts.google.com/o/oauth2/v2/auth?{q}")


async def oauth_callback(request: web.Request) -> web.Response:
    err = request.query.get("error")
    if err == "access_denied":
        return _oauth_page(
            "Доступ заблокирован Google",
            "Приложение в режиме «Testing», а твой аккаунт не в списке тестировщиков.<br><br>"
            "Фикс за 1 минуту: Google Cloud Console → «Экран согласия OAuth» → "
            "кнопка <b>PUBLISH APP</b> (Опубликовать приложение).<br><br>"
            "Затем вернись в бот и жми «Войти через Google» ещё раз.",
            ok=False,
        )
    if err:
        return _oauth_page("Отменено", "Ты отклонил доступ. Привязка не выполнена.", ok=False)
    code = request.query.get("code", "")
    state = request.query.get("state", "")
    uid_ts = _oauth_states.pop(state, None)
    if not code or not uid_ts or time.time() - uid_ts[1] > 600:
        return _oauth_page("Ссылка устарела", "Открой привязку заново через /services в боте.", ok=False)
    uid = uid_ts[0]
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post("https://oauth2.googleapis.com/token", data={
                "code": code,
                "client_id": config.GOOGLE_CLIENT_ID,
                "client_secret": config.GOOGLE_CLIENT_SECRET,
                "redirect_uri": config.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            })
        j = r.json()
        refresh = j.get("refresh_token", "")
        if not refresh:
            return _oauth_page("Не удалось", "Google не вернул ключ сессии. Повтори привязку — в этот раз подтвердй доступ заново.", ok=False)
        db_helpers.set_user_setting(uid, "gdrive_oauth_refresh", refresh)
        # папка ARMANI на Диске юзера (если ещё нет)
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                lst = await c.get(
                    "https://www.googleapis.com/drive/v3/files",
                    params={"q": "name='ARMANI' and mimeType='application/vnd.google-apps.folder' and trashed=false",
                            "fields": "files(id)", "pageSize": 1},
                    headers={"Authorization": f"Bearer {j['access_token']}"},
                )
                items = lst.json().get("files", [])
                if items:
                    folder_id = items[0]["id"]
                else:
                    mk = await c.post(
                        "https://www.googleapis.com/drive/v3/files",
                        json={"name": "ARMANI", "mimeType": "application/vnd.google-apps.folder"},
                        headers={"Authorization": f"Bearer {j['access_token']}"},
                    )
                    folder_id = mk.json().get("id", "")
            if folder_id:
                db_helpers.set_user_setting(uid, "gdrive_folder", folder_id)
        except Exception:
            pass
        return _oauth_page("✓ Google Drive привязан", "Возвращайся в бот — агент уже умеет работать с твоим Диском. Эту вкладку можно закрыть.")
    except Exception as e:
        return _oauth_page("Ошибка", f"{type(e).__name__}. Попробуй ещё раз через /services.", ok=False)


# ------------------------------------------------- Хостинг сайтов агента


def _site_root(token: str):
    """(путь к workspace юзера, user_id) по токену публикации."""
    import agent as agent_mod

    uid = db_helpers.find_user_by_site_token(token)
    if uid is None:
        return None, None
    root = (agent_mod.WORKSPACE / str(uid)).resolve()
    return (root if root.is_dir() else None), uid


def _site_404(msg: str) -> web.Response:
    return web.Response(
        text=(
            "<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>ARMANI AI</title><style>body{background:#0d0d0f;color:#9d9da6;"
            "font:16px/1.5 sans-serif;display:flex;align-items:center;justify-content:center;"
            "min-height:100vh;margin:0}.c{text-align:center}</style></head>"
            f'<body><div class=\"c\">{msg}</div></body></html>'
        ),
        status=404, content_type="text/html", headers={"Cache-Control": "no-store"},
    )


async def site_index(request: web.Request) -> web.StreamResponse:
    root, _uid = _site_root(request.match_info["token"])
    if root is None:
        return _site_404("Ссылка недействительна или сайт ещё не создан.<br>Попроси агента: «сделай сайт».")
    index = root / "index.html"
    if not index.is_file():
        return _site_404("У агента пока нет index.html.<br>Попроси: «опубликуй сайт».")
    return web.FileResponse(index, headers={"Cache-Control": "no-store"})


async def site_file(request: web.Request) -> web.StreamResponse:
    root, _uid = _site_root(request.match_info["token"])
    if root is None:
        return _site_404("Ссылка недействительна.")
    rel = request.match_info["path"].rstrip("/")
    if not rel:  # "/site/xxx/" — это главная страница
        index = root / "index.html"
        if index.is_file():
            return web.FileResponse(index, headers={"Cache-Control": "no-store"})
        return _site_404("У агента пока нет index.html.<br>Попроси: «опубликуй сайт».")
    target = (root / rel).resolve()
    if not str(target).startswith(str(root)) or not target.is_file():
        return _site_404("Файл не найден.")
    return web.FileResponse(target, headers={"Cache-Control": "no-store"})


async def app_page(request: web.Request) -> web.Response:
    rid = request.match_info["rid"]
    row = db.get_long_answer(rid)
    if row is None:
        return web.Response(text="Ответ не найден", status=404)
    html_page = (
        PAGE.replace("__REQUEST__", html.escape(row["request"]))
        .replace("__ANSWER__", _answer_html(row["answer"]))
    )
    return web.Response(
        text=html_page, content_type="text/html", headers={"Cache-Control": "no-store"}
    )


CHAT_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ARMANI AI — чат</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d0d0f;color:#e9e9ee;font:15px/1.55 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;padding:14px 14px 40px}
.hdr{display:flex;align-items:center;gap:10px;margin-bottom:6px}
.logo{width:30px;height:30px;border-radius:9px;background:#fff;color:#000;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:17px;font-family:Arial}
.brand{font-weight:700;font-size:15px;letter-spacing:.12em}
.sub{font-size:12px;color:#8b8b94;margin-bottom:14px}
.msg{background:#16161a;border:1px solid #26262c;border-radius:14px;padding:12px;margin-bottom:10px}
.msg.user{background:#1c1c22;border-color:#2c2c34}
.who{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:#8b8b94;margin-bottom:6px}
.txt{white-space:pre-wrap;word-wrap:break-word}
.time{font-size:11px;color:#5f5f68;margin-top:6px}
</style></head><body>
<div class="hdr"><div class="logo">A</div><div class="brand">ARMANI AI</div></div>
<div class="sub">Чат «__TITLE__» · режим чтения</div>
__MESSAGES__
</body></html>"""


async def chat_page(request: web.Request) -> web.Response:
    token = request.match_info["token"]
    chat = db.get_chat_by_token(token)
    if chat is None:
        return web.Response(text="Чат не найден", status=404)
    msgs = db.chat_messages(chat["id"], limit=100)
    blocks: list[str] = []
    for m in msgs:
        who = "Пользователь" if m["role"] == "user" else "ARMANI AI"
        cls = "msg user" if m["role"] == "user" else "msg"
        blocks.append(
            f"<div class='{cls}'><div class='who'>{who}</div>"
            f"<div class='txt'>{html.escape(m['content'])}</div>"
            f"<div class='time'>{html.escape(m['time'])}</div></div>"
        )
    body = "".join(blocks) or "<div class='msg'><div class='txt'>Чат пуст</div></div>"
    page = (
        CHAT_PAGE.replace("__TITLE__", html.escape(chat["title"]))
        .replace("__MESSAGES__", body)
    )
    return web.Response(
        text=page, content_type="text/html", headers={"Cache-Control": "no-store"}
    )


async def healthz(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "armani-webapp"})


def build_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/oauth/google/start", oauth_start)
    app.router.add_get("/oauth/google/callback", oauth_callback)
    app.router.add_get("/site/{token}", site_index)
    app.router.add_get("/site/{token}/{path:.*}", site_file)
    app.router.add_get("/app/{rid}", app_page)
    app.router.add_get("/chat/{token}", chat_page)
    app.router.add_get("/healthz", healthz)
    return app
