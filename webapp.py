"""Мини-приложение Telegram: страница полного ответа с кнопкой «Копировать».

Ничего лишнего: запрос, ответ нейронки, копирование. Тёмная тема ARMANI.
"""

import html

from sanitizer import _math_to_unicode, fractions_stash
import re
import secrets
import time

import httpx
from aiohttp import web

import config
import db
import photos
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
    frac_tokens: list[str] = []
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
        part, ft = fractions_stash(part, "web")
        frac_tokens.extend(ft)
        md = _md_blocks(_math_to_unicode(part))
        if md:
            out.append(md)
    joined = "".join(out).strip()
    if frac_tokens:
        joined = re.sub(r"\x03(\d+)\x03", lambda m: frac_tokens[int(m.group(1))], joined)
    return joined or "<p>(пусто)</p>"


PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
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
#answer .frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 3px}#answer .frac .fn{border-bottom:1.5px solid #c9c9d4;padding:0 5px}#answer .frac .fd{padding:0 5px}\n#answer .tblwrap{overflow-x:auto;margin:0 0 12px;border-radius:10px;border:1px solid #26262c}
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
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>ARMANI AI — чат</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d0d0f;color:#e9e9ee;font:15px/1.55 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;padding:14px 14px 40px}
.hdr{display:flex;align-items:center;gap:10px;margin-bottom:6px}
.logo{width:30px;height:30px;border-radius:9px;background:#fff;color:#000;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:17px;font-family:Arial}
.brand{font-weight:700;font-size:15px;letter-spacing:.12em}
.sub{font-size:12px;color:#8b8b94;margin-bottom:14px}
.msg{background:rgba(22,22,26,.86);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);border:1px solid #2a2a32;border-radius:14px;padding:12px;margin-bottom:10px}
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
        inner = html.escape(m["content"]) if m["role"] == "user" else _answer_html(m["content"])
        inner = photos.render_photos(inner, f"/chat/{token}")
        blocks.append(
            f"<div class='{cls}'><div class='who'>{who}</div>"
            f"<div class='txt'>{inner}</div>"
            f"<div class='time'>{html.escape(m['time'])}</div></div>"
        )
    body = "".join(blocks) or "<div class='msg'><div class='txt'>Чат пуст</div></div>"
    page = (
        SHARE_PAGE.replace("__TITLE__", html.escape(chat["title"]))
        .replace("__BODY__", body)
    )
    return web.Response(
        text=page, content_type="text/html", headers={"Cache-Control": "no-store"}
    )


# ---------------------------------------------------------------- панель чатов

_CHATS_TOKENS: dict[str, tuple[int, float]] = {}  # token -> (uid, created_ts)


def chats_token_create(uid: int) -> str:
    now = time.time()
    for t in [t for t, (_, ts) in _CHATS_TOKENS.items() if now - ts > 7200]:
        _CHATS_TOKENS.pop(t, None)
    token = secrets.token_urlsafe(18)
    _CHATS_TOKENS[token] = (uid, now)
    return token


def chats_token_uid(token: str) -> int | None:
    ent = _CHATS_TOKENS.get(token)
    if not ent or time.time() - ent[1] > 7200:
        return None
    return ent[0]


def _tabs_html(uid: int, view_id: int) -> str:
    chats = db.list_chats(uid, limit=10)
    tabs = []
    for c in chats:
        t = html.escape(str(c["title"])[:22])
        sel = " sel" if c["id"] == view_id else ""
        tabs.append(f"<div class='tab{sel}' data-id='{c['id']}' onclick='openChat(this)'>{t}</div>")
    return "".join(tabs)


def _chats_body(uid: int, view_id: int | None = None, token: str = "") -> tuple[str, str, int, int, int]:
    chats = db.list_chats(uid, limit=10)
    current = db.get_current_chat(uid)
    if view_id is None:
        view_id = current
    if not any(c["id"] == view_id for c in chats):
        view_id = current
    tabs = []
    for c in chats:
        t = html.escape(str(c["title"])[:22])
        sel = " sel" if c["id"] == view_id else ""
        tabs.append(f"<div class='tab{sel}' data-id='{c['id']}' onclick='openChat(this)'>{t}</div>")
    msgs = db.chat_messages(view_id, limit=60)
    blocks = []
    for m in msgs:
        who = "Пользователь" if m["role"] == "user" else "ARMANI AI"
        cls = "msg user" if m["role"] == "user" else "msg"
        inner = html.escape(m["content"]) if m["role"] == "user" else _answer_html(m["content"])
        if token:
            inner = photos.render_photos(inner, f"/chats/{token}")
        blocks.append(
            f"<div class='{cls}'><div class='who'>{who}</div>"
            f"<div class='txt'>{inner}</div>"
            f"<div class='time'>{html.escape(m['time'])}</div></div>"
        )
    body = "".join(blocks) or "<div class='msg'><div class='txt'>Чат пуст — напиши боту.</div></div>"
    last_id = max((m.get("id") or 0 for m in msgs), default=0)
    return "".join(tabs), body, int(view_id), int(current), int(last_id)


_UID_TOKENS: dict[int, tuple[str, float]] = {}


def _uid_token(uid: int) -> str:
    """Стабильный токен панели на 12ч: один юзер — одна ссылка (шапка бота)."""
    now = time.time()
    ent = _UID_TOKENS.get(uid)
    if ent and now - ent[1] < 43200:
        return ent[0]
    token = chats_token_create(uid)
    _UID_TOKENS[uid] = (token, now)
    if len(_UID_TOKENS) > 2000:
        for k in [k for k, (_, ts) in _UID_TOKENS.items() if now - ts > 43200]:
            _UID_TOKENS.pop(k, None)
    return token


def _initdata_uid_raw(raw: str | None) -> int | None:
    """UID из Telegram initData (подписывается ботом — подделать нельзя)."""
    if not raw:
        return None
    try:
        import hashlib, hmac, json as _json
        from urllib.parse import parse_qsl

        pairs = dict(parse_qsl(raw))
        h = pairs.pop("hash", "")
        check = chr(10).join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
        ok = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest() == h
        if not ok:
            return None
        user = _json.loads(pairs.get("user", "{}"))
        return int(user.get("id")) or None
    except Exception:
        return None


def _initdata_uid(request: web.Request) -> int | None:
    return _initdata_uid_raw(request.headers.get("X-Tg-Init"))


LAUNCHER = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>Чаты — ARMANI AI</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>body{background:#0d0d0f;color:#e9e9ee;font:15px -apple-system,'Segoe UI',Roboto,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh}</style>
</head><body><div id="st">🗂 Открываю чаты…</div>
<script>
(async()=>{
const st=document.getElementById('st');
try{
  const init=window.Telegram&&window.Telegram.WebApp?window.Telegram.WebApp.initData:'';
  if(!init){st.textContent='Открой панель кнопкой 🗂 Чаты в шапке бота.';return}
  const r=await fetch('/chatsapp/auth',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({init})});
  if(!r.ok){st.textContent='Не удалось открыть: подпись Telegram не прошла.';return}
  const d=await r.json();
  location.replace('/chats/'+d.token);
}catch(e){st.textContent='Сеть: попробуй ещё раз'}
})();
</script></body></html>"""


async def chats_app(request: web.Request) -> web.Response:
    """Шапка бота: лаунчер берёт initData из Telegram.WebApp и обменивает на токен."""
    return web.Response(text=LAUNCHER, content_type="text/html", headers={"Cache-Control": "no-store"})


async def chats_auth(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "bad"}, status=400)
    uid = _initdata_uid_raw(data.get("init"))
    if not uid:
        return web.json_response({"error": "bad signature"}, status=401)
    return web.json_response({"token": _uid_token(uid)})


async def chats_page(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.Response(text="Ссылка устарела. Открой 🗂 Чаты в боте заново.", status=404)
    view_id = None
    try:
        qv = int(request.query["chat"])
        chat = db.get_chat(qv)
        if chat and chat["user_id"] == uid:
            view_id = qv
    except Exception:
        view_id = None
    tabs, body, vid, cur, last_id = _chats_body(uid, view_id, token=request.match_info["token"])
    page = (
        CHATS_PAGE.replace("__TABS__", tabs)
        .replace("__BODY__", body)
        .replace("__TOKEN__", request.match_info["token"])
        .replace("__VIEW__", str(vid))
        .replace("__CUR__", str(cur))
        .replace("__LASTID__", str(last_id))
    )
    return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-store"})


async def chats_messages(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    try:
        chat_id = int(request.query["chat_id"])
    except Exception:
        return web.json_response({"error": "bad chat_id"}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": "not found"}, status=404)
    blocks = []
    for m in db.chat_messages(chat_id, limit=60):
        who = "Пользователь" if m["role"] == "user" else "ARMANI AI"
        cls = "msg user" if m["role"] == "user" else "msg"
        blocks.append(
            f"<div class='{cls}'><div class='who'>{who}</div>"
            f"<div class='txt'>{_answer_html(m['content'])}</div>"
            f"<div class='time'>{html.escape(m['time'])}</div></div>"
        )
    body = "".join(blocks) or "<div class='msg'><div class='txt'>Чат пуст.</div></div>"
    return web.json_response({"html": body, "title": chat["title"]})


async def chats_switch(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
    except Exception:
        return web.json_response({"error": "bad request"}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": "not found"}, status=404)
    db.set_current_chat(uid, chat_id)
    return web.json_response({"ok": True, "title": chat["title"]})


CHAT_PAGE = CHATS_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>__TITLE__</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0b0b10;color:#f2f2f7;font:15px/1.55 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;display:flex;flex-direction:column;height:100vh;overflow:hidden;position:relative}
#aurora{position:fixed;inset:0;z-index:-2;background:linear-gradient(120deg,#12121a,#1a1030 25%,#0d1b2e 50%,#1a1030 75%,#12121a);background-size:300% 300%;animation:aur 22s ease-in-out infinite}
@keyframes aur{0%{background-position:0% 50%}50%{background-position:100% 50%}100%{background-position:0% 50%}}
#aurora::before{content:'';position:absolute;inset:-40%;background:
  radial-gradient(42% 34% at 22% 28%,rgba(124,77,255,.22),transparent 62%),
  radial-gradient(38% 30% at 76% 22%,rgba(0,176,255,.18),transparent 60%),
  radial-gradient(40% 32% at 62% 76%,rgba(255,64,129,.15),transparent 58%),
  radial-gradient(36% 30% at 18% 72%,rgba(0,230,118,.12),transparent 56%);
  animation:aur2 17s ease-in-out infinite alternate}
@keyframes aur2{0%{transform:translate(0,0) rotate(0deg)}100%{transform:translate(3%,-2%) rotate(6deg)}}
@media (prefers-reduced-motion:reduce){#aurora,#aurora::before{animation:none}}
.dodge{transform:translateX(var(--dx,0)) scale(.95)!important}
.tabs{display:flex;gap:7px;overflow-x:auto;padding:10px 12px;position:relative;z-index:5;scrollbar-width:none;flex:0 0 auto;background:rgba(18,18,24,.45);backdrop-filter:blur(22px) saturate(160%);-webkit-backdrop-filter:blur(22px) saturate(160%);border-bottom:1px solid rgba(255,255,255,.08)}
.tabs::-webkit-scrollbar{display:none}
.tab{flex:0 0 auto;background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.16);border-radius:999px;padding:6px 13px;color:rgba(255,255,255,.85);font-size:12.5px;font-weight:600;cursor:pointer;white-space:nowrap;transition:transform .45s cubic-bezier(.2,1.7,.4,1),background .25s;box-shadow:inset 0 1px 0 rgba(255,255,255,.12),0 2px 10px rgba(0,0,0,.25)}
.tab.sel{background:rgba(255,255,255,.30);color:#fff;border-color:rgba(255,255,255,.35)}
.tab:active{transform:scale(.93)}
#switchrow{padding:10px 12px 0;display:none}
#switch{background:rgba(255,255,255,.12);color:#eaeaf2;border:1px solid rgba(255,255,255,.2);border-radius:999px;padding:8px 16px;font-size:12.5px;font-weight:600;cursor:pointer;backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);transition:transform .45s cubic-bezier(.2,1.7,.4,1);box-shadow:inset 0 1px 0 rgba(255,255,255,.14)}
#switch:active{transform:scale(.94)}
#hint{font-size:10.5px;color:rgba(255,255,255,.42);text-align:center;padding:6px 14px 0}
#body{flex:1;min-height:0;overflow-y:auto;padding:12px;-webkit-overflow-scrolling:touch}
.msg{background:rgba(24,24,32,.55);backdrop-filter:blur(18px) saturate(150%);-webkit-backdrop-filter:blur(18px) saturate(150%);border:1px solid rgba(255,255,255,.12);border-radius:18px;padding:12px 14px;margin-bottom:10px;box-shadow:0 4px 18px rgba(0,0,0,.25)}
.msg.user{background:rgba(124,77,255,.20);border-color:rgba(168,140,255,.30)}
.who{font-size:10px;letter-spacing:.14em;color:rgba(255,255,255,.5);text-transform:uppercase;margin-bottom:6px}
.txt{white-space:pre-wrap;word-wrap:break-word}
.txt p{margin:0 0 10px}
.photo{width:100%;max-width:420px;border-radius:16px;display:block;margin:6px 0}
.time{font-size:10px;color:rgba(255,255,255,.4);margin-top:6px;text-align:right}
#sendrow{flex:0 0 auto;display:flex;gap:8px;padding:10px 12px calc(10px + env(safe-area-inset-bottom));background:rgba(16,16,22,.5);backdrop-filter:blur(22px) saturate(160%);-webkit-backdrop-filter:blur(22px) saturate(160%);border-top:1px solid rgba(255,255,255,.08);z-index:6}
#sendinput{flex:1;background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.18);border-radius:999px;color:#f2f2f7;padding:9px 16px;font:16px -apple-system,'Segoe UI',Roboto,Arial,sans-serif;outline:none;box-shadow:inset 0 1px 0 rgba(255,255,255,.10);transition:border-color .25s}
#sendinput:focus{border-color:rgba(184,166,255,.6)}
#sendinput::placeholder{color:rgba(255,255,255,.35)}
#sendbtn{background:rgba(255,255,255,.22);color:#fff;border:1px solid rgba(255,255,255,.3);border-radius:999px;padding:0 16px;font-size:13px;font-weight:700;cursor:pointer;backdrop-filter:blur(16px) saturate(160%);-webkit-backdrop-filter:blur(16px) saturate(160%);transition:transform .45s cubic-bezier(.2,1.7,.4,1);box-shadow:inset 0 1px 0 rgba(255,255,255,.2)}
#sendbtn:active{transform:scale(.92)}
#chatbar{display:flex;gap:7px;padding:8px 12px 2px}
#chatbar button{flex:1;background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.16);border-radius:999px;color:rgba(255,255,255,.85);padding:6px 0;font-size:11.5px;font-weight:600;cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;backdrop-filter:blur(14px) saturate(150%);-webkit-backdrop-filter:blur(14px) saturate(150%);transition:transform .45s cubic-bezier(.2,1.7,.4,1),background .25s;box-shadow:inset 0 1px 0 rgba(255,255,255,.12)}
#chatbar button:active{background:rgba(255,255,255,.2);transform:scale(.93)}
#modal{position:absolute;inset:0;background:rgba(0,0,0,.45);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);z-index:20;display:flex;align-items:center;justify-content:center}
#modalbox{background:rgba(28,28,36,.75);backdrop-filter:blur(28px) saturate(170%);-webkit-backdrop-filter:blur(28px) saturate(170%);border:1px solid rgba(255,255,255,.18);border-radius:22px;padding:18px;width:min(88vw,330px);box-shadow:0 20px 60px rgba(0,0,0,.5)}
#modaltitle{font-weight:700;margin-bottom:10px;font-size:15px}
#modalinput{width:100%;background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.18);border-radius:999px;color:#f2f2f7;padding:10px 16px;font-size:16px;outline:none}
#modalbtns{display:flex;gap:8px;margin-top:14px}
#modalbtns button{flex:1;background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.18);border-radius:999px;color:#f2f2f7;padding:8px 0;font-size:13px;font-weight:600;cursor:pointer;transition:transform .45s cubic-bezier(.2,1.7,.4,1)}
#modalbtns button:active{transform:scale(.94)}
#modalbtns #modalok{background:rgba(184,166,255,.35);border-color:rgba(184,166,255,.5)}
code{background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.14);border-radius:8px;padding:1px 6px;font:12.5px ui-monospace,Menlo,Consolas,monospace;color:#cdbfff}
pre{background:rgba(16,16,22,.6);border:1px solid rgba(255,255,255,.12);border-radius:14px;padding:10px;overflow-x:auto;font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;margin:8px 0}
.frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 3px}
.frac .fn{border-bottom:1.5px solid rgba(255,255,255,.8);padding:0 5px}
.frac .fd{padding:0 5px}
.codebox{background:rgba(16,16,22,.6);border:1px solid rgba(255,255,255,.12);border-radius:14px;margin:8px 0;overflow:hidden}
.codebar{display:flex;justify-content:space-between;align-items:center;background:rgba(30,30,40,.7);padding:6px 10px;font-size:12px;color:rgba(255,255,255,.5)}
.codebar button{background:rgba(255,255,255,.12);color:#cdbfff;border:1px solid rgba(255,255,255,.18);border-radius:999px;padding:3px 10px;cursor:pointer}
#toast{position:absolute;left:50%;bottom:88px;transform:translateX(-50%);background:rgba(40,40,50,.85);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);color:#fff;padding:8px 18px;border-radius:999px;font-weight:600;font-size:13px;border:1px solid rgba(255,255,255,.2);display:none;z-index:30}
</style></head><body>
<div id="aurora"></div>
<div class="tabs" id="tabs">__TABS__</div>
<div id="switchrow"><button id="switch" onclick="makeCurrent()"></button></div>
<div id="hint">Тапни вкладку сверху — читаешь этот чат · пиши снизу — попадёт в него же</div>
<div id="chatbar">
  <button onclick="newChat()">New</button>
  <button onclick="renStart()">Edit</button>
  <button onclick="delChat()">Delete</button>
  <button onclick="shareChat()">Share</button>
</div>
<div id="modal" style="display:none">
  <div id="modalbox">
    <div id="modaltitle">Переименовать чат</div>
    <input id="modalinput" maxlength="60">
    <div id="modalbtns">
      <button onclick="modalClose()">Отмена</button>
      <button id="modalok" onclick="renSave()">Сохранить</button>
    </div>
  </div>
</div>
<div id="body">__BODY__</div>
<div id="sendrow"><input id="sendinput" placeholder="Сообщение…" maxlength="2000"><button id="sendbtn" onclick="sendMsg()">Send</button></div>
<div id="toast"></div>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script>
const TOKEN="__TOKEN__";let viewId=__VIEW__,curIdNow=__CUR__,lastId=__LASTID__;
function fit(){
  const vv=window.visualViewport;
  let h=Math.round(vv?vv.height:window.innerHeight);
  try{const sh=Telegram.WebApp.viewportStableHeight;if(sh)h=Math.min(h,Math.round(sh))}catch(e){}
  if(h<200)h=200;
  document.body.style.height=h+'px';
  if(window.scrollY)window.scrollTo(0,0);
  const bd=document.getElementById('body');
  if(bd&&bd.scrollHeight-bd.scrollTop-bd.clientHeight<160)bd.scrollTop=bd.scrollHeight;
}
const _inp=document.getElementById('sendinput');
if(_inp){_inp.addEventListener('focus',()=>{setTimeout(fit,300);setTimeout(fit,700)})}
if(window.visualViewport){visualViewport.addEventListener('resize',fit);visualViewport.addEventListener('scroll',fit)}
window.addEventListener('resize',fit);
try{Telegram.WebApp.onEvent('viewportChanged',fit);Telegram.WebApp.expand()}catch(e){}
fit();
function toast(t){const el=document.getElementById('toast');el.textContent=t;el.style.display='block';setTimeout(()=>el.style.display='none',1800)}
async function openChat(el){
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('sel'));
  el.classList.add('sel');viewId=+el.dataset.id;
  const r=await fetch('/chats/'+TOKEN+'/messages?chat_id='+viewId);
  if(!r.ok){toast('Ошибка загрузки');return}
  const d=await r.json();
  document.getElementById('body').innerHTML=d.html;
  document.getElementById('switchrow').style.display='block';
  paintSwitch();
}

function paintSwitch(){
  const b=document.getElementById('switch');
  if(viewId===curIdNow){b.textContent='✓ Это текущий чат бота';b.disabled=true}
  else{b.textContent='📌 Сделать текущим';b.disabled=false}
}
async function makeCurrent(){
  if(viewId==null)return;
  const r=await fetch('/chats/'+TOKEN+'/switch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chat_id:viewId})});
  if(!r.ok){toast('Ошибка');return}
  const d=await r.json();curIdNow=viewId;toast('Бот теперь в чате: '+d.title);
  paintSwitch();
}
async function sendMsg(){
  const inp=document.getElementById('sendinput');
  const text=inp.value.trim();if(!text)return;
  inp.value='';inp.disabled=true;
  const body=document.getElementById('body');
  const now=new Date().toTimeString().slice(0,5);
  body.insertAdjacentHTML('beforeend',`<div class='msg user'><div class='who'>Пользователь</div><div class='txt'></div><div class='time'>${now}</div></div>`);
  body.lastElementChild.querySelector('.txt').textContent=text;
  const wantsImg=/нарисуй|сгенерируй|картинк/i.test(text);
  const pend=document.createElement('div');pend.className='msg';
  pend.innerHTML=`<div class='who'>ARMANI AI</div><div class='txt'>⏳ ${wantsImg?'Рисую — до минуты…':'Думаю…'}</div>`;
  body.appendChild(pend);window.scrollTo(0,document.body.scrollHeight);
  try{
    const r=await fetch('/chats/'+TOKEN+'/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chat_id:viewId,text})});
    const d=await r.json();
    if(!r.ok||d.error){pend.querySelector('.txt').textContent='⚠ '+(d.error||'Не вышло');}
    else{
      pend.outerHTML=d.answer_html;
      curIdNow=viewId;paintSwitch();
      const sel=document.querySelector('.tab.sel');
      if(sel&&d.title)sel.textContent=d.title;
    }
  }catch(e){pend.querySelector('.txt').textContent='⚠ Сеть: попробуй ещё раз';}
  if(typeof d!=="undefined"&&d&&d.ids){lastId=Math.max(lastId,d.ids.assistant||0)}
  inp.disabled=false;inp.focus();
  window.scrollTo(0,document.body.scrollHeight);
}
document.getElementById('sendinput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();sendMsg()}});
let renId=null;
function modalOpen(title,val){document.getElementById('modaltitle').textContent=title;const i=document.getElementById('modalinput');i.value=val||'';document.getElementById('modal').style.display='flex';setTimeout(()=>i.focus(),50)}
function modalClose(){document.getElementById('modal').style.display='none'}
async function post(path,payload){
  const r=await fetch('/chats/'+TOKEN+'/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  const d=await r.json().catch(()=>({}));
  if(!r.ok){toast(d.error||'Ошибка');return null}
  return d;
}
async function newChat(){
  const d=await post('new',{});
  if(!d)return;
  toast('Создан: '+d.title);
  const tabs=document.getElementById('tabs');
  tabs.insertAdjacentHTML('beforeend',`<div class='tab' data-id='${d.id}' onclick='openChat(this)'>${d.title.replace(/</g,'&lt;')}</div>`);
  const all=tabs.querySelectorAll('.tab');all.forEach(t=>t.classList.remove('sel'));
  tabs.lastElementChild.classList.add('sel');viewId=d.id;curIdNow=d.id;
  document.getElementById('body').innerHTML="<div class='msg'><div class='txt'>Чат пуст — напиши боту.</div></div>";
  paintSwitch();
}
function renStart(){if(viewId==null)return;const sel=document.querySelector('.tab.sel');modalOpen('Переименовать чат',sel?sel.textContent.replace(/^•\\s*/,''):'');}
async function renSave(){
  const t=document.getElementById('modalinput').value.trim();
  if(!t){modalClose();return}
  const d=await post('rename',{chat_id:viewId,title:t});
  if(d){const sel=document.querySelector('.tab.sel');if(sel)sel.textContent=t;toast('Переименовано')}
  modalClose();
}
async function delChat(){
  if(viewId==null)return;
  const ok=window.Telegram&&window.Telegram.WebApp?await new Promise(res=>window.Telegram.WebApp.showConfirm('Удалить чат со всей историей?',res)):confirm('Удалить чат?');
  if(!ok)return;
  const d=await post('delete',{chat_id:viewId});
  if(!d)return;
  toast('Чат удалён');
  document.querySelectorAll('.tab').forEach(t=>{if(+t.dataset.id===viewId)t.remove()});
  const first=document.querySelector('.tab');
  if(first){openChat(first)}else{location.reload()}
}
async function shareChat(){
  const d=await post('share',{chat_id:viewId});
  if(!d||!d.link){toast('Ссылка недоступна');return}
  try{navigator.clipboard.writeText(d.link);toast('Ссылка скопирована')}catch(e){toast(d.link)}
}
function initDodge(){
  document.querySelectorAll('#chatbar button,#sendbtn,#switch,#modalbtns button,.tab').forEach(b=>{
    b.addEventListener('pointerdown',e=>{
      const r=b.getBoundingClientRect();
      const side=(e.clientX-(r.left+r.width/2))/(r.width/2);
      const dir=side>0?-1:1; // нажал справа — кнопка чуть уходит влево, и наоборот
      b.style.setProperty('--dx',(dir*3)+'px');
      b.classList.add('dodge');
    });
  });
  ['pointerup','pointercancel','pointerleave'].forEach(ev=>
    document.addEventListener(ev,()=>document.querySelectorAll('.dodge').forEach(b=>{
      b.classList.remove('dodge');b.style.removeProperty('--dx');
    }))
  );
}
initDodge();
setInterval(async()=>{
  if(document.visibilityState!=="visible"||viewId==null)return;
  try{
    const r=await fetch('/chats/'+TOKEN+'/poll?chat_id='+viewId+'&view='+viewId+'&after='+lastId);
    if(!r.ok)return;
    const d=await r.json();
    const tb=document.getElementById('tabs');
    if(tb.innerHTML!==d.tabs)tb.innerHTML=d.tabs;
    if(d.cur!==curIdNow){curIdNow=d.cur;paintSwitch()}
    if(d.messages&&d.messages.length){
      const body=document.getElementById('body');
      const near=window.innerHeight+window.scrollY>=document.body.scrollHeight-180;
      d.messages.forEach(m=>{body.insertAdjacentHTML('beforeend',m.html);lastId=Math.max(lastId,m.id)});
      if(near)window.scrollTo(0,document.body.scrollHeight);
    }
  }catch(e){}
},3000);
paintSwitch();
function copyEl(b){navigator.clipboard.writeText(b.closest('.codebox').querySelector('code').innerText);b.textContent='✓';setTimeout(()=>b.textContent='копировать',1200)}
</script></body></html>"""


SHARE_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>__TITLE__</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0b0b10;color:#f2f2f7;font:15px/1.55 -apple-system,'Segoe UI',Roboto,Arial,sans-serif}
#aurora{position:fixed;inset:0;z-index:-2;background:linear-gradient(120deg,#12121a,#1a1030 25%,#0d1b2e 50%,#1a1030 75%,#12121a);background-size:300% 300%;animation:aur 22s ease-in-out infinite}
@keyframes aur{0%{background-position:0% 50%}50%{background-position:100% 50%}100%{background-position:0% 50%}}
#aurora::before{content:'';position:absolute;inset:-40%;background:
  radial-gradient(42% 34% at 22% 28%,rgba(124,77,255,.22),transparent 62%),
  radial-gradient(38% 30% at 76% 22%,rgba(0,176,255,.18),transparent 60%),
  radial-gradient(40% 32% at 62% 76%,rgba(255,64,129,.15),transparent 58%),
  radial-gradient(36% 30% at 18% 72%,rgba(0,230,118,.12),transparent 56%);
  animation:aur2 17s ease-in-out infinite alternate}
@keyframes aur2{0%{transform:translate(0,0) rotate(0deg)}100%{transform:translate(3%,-2%) rotate(6deg)}}
@media (prefers-reduced-motion:reduce){#aurora,#aurora::before{animation:none}}
#hdr{padding:16px 16px 10px;font-size:17px;font-weight:800;position:sticky;top:0;background:rgba(18,18,24,.45);backdrop-filter:blur(22px) saturate(160%);-webkit-backdrop-filter:blur(22px) saturate(160%);border-bottom:1px solid rgba(255,255,255,.08)}
#bd{padding:12px;padding-bottom:40px}
.msg{background:rgba(24,24,32,.55);backdrop-filter:blur(18px) saturate(150%);-webkit-backdrop-filter:blur(18px) saturate(150%);border:1px solid rgba(255,255,255,.12);border-radius:18px;padding:12px 14px;margin-bottom:10px;box-shadow:0 4px 18px rgba(0,0,0,.25)}
.msg.user{background:rgba(124,77,255,.20);border-color:rgba(168,140,255,.30)}
.who{font-size:10px;letter-spacing:.14em;color:rgba(255,255,255,.5);text-transform:uppercase;margin-bottom:6px}
.txt{white-space:pre-wrap;word-wrap:break-word}
.txt p{margin:0 0 10px}
.photo{width:100%;max-width:420px;border-radius:16px;display:block;margin:6px 0}
.time{font-size:10px;color:rgba(255,255,255,.4);margin-top:6px;text-align:right}
code{background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.14);border-radius:8px;padding:1px 6px;font:12.5px ui-monospace,Menlo,Consolas,monospace;color:#cdbfff}
pre{background:rgba(16,16,22,.6);border:1px solid rgba(255,255,255,.12);border-radius:14px;padding:10px;overflow-x:auto;font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;margin:8px 0}
.frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 3px}
.frac .fn{border-bottom:1.5px solid rgba(255,255,255,.8);padding:0 5px}
.frac .fd{padding:0 5px}
</style></head><body>
<div id="aurora"></div>
<div id="hdr">🗂 __TITLE__</div>
<div id="bd">__BODY__</div>
</body></html>"""


# ------------------------------------------------------------- отправка из панели

_TG_BOT = None
_SEND_LAST: dict[str, float] = {}


def _tg():
    global _TG_BOT
    try:
        if _TG_BOT is None:
            from aiogram import Bot

            _TG_BOT = Bot(config.BOT_TOKEN)
        return _TG_BOT
    except Exception:
        return None


async def chats_send(request: web.Request) -> web.Response:
    """Панель: юзер пишет в конкретный чат → бот отвечает; всё синхронно с Telegram."""
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    now = time.monotonic()
    if now - _SEND_LAST.get(request.match_info["token"], 0) < 1.5:
        return web.json_response({"error": "Слишком быстро — секунду."}, status=429)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
        text = str(data.get("text", "")).strip()
    except Exception:
        return web.json_response({"error": "bad request"}, status=400)
    if not text:
        return web.json_response({"error": "пусто"}, status=400)
    if len(text) > 2000:
        text = text[:2000]
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": "not found"}, status=404)
    _SEND_LAST[request.match_info["token"]] = now

    # метка чата: если пишем из панели не в тот чат, что открыт у бота —
    # в лентуTelegram сначала идёт строка «🗂 Название чата»
    prev_current = db.get_current_chat(uid)
    chat_title = str(chat["title"])[:40]
    label = "" if int(chat_id) == int(prev_current) else f"🗂 {chat_title}\n\n"
    label_html = "" if not label else f"🗂 <b>{html.escape(chat_title)}</b>\n\n"

    # продолжаем ИМЕННО этот чат
    db.set_current_chat(uid, chat_id)
    row = db.ensure_user(uid)
    memory = row["memory"] if "memory" in row.keys() else ""
    history = db.get_history(uid, limit=8)

    from handlers import (
        _IMAGE_INTENT_RE,
        _SELF_REF_RE,
        _bot_avatar_bytes,
        norm_tier,
        split_llm_answer,
    )
    from providers.qwen import ProviderError, chat as qchat

    is_image = bool(_IMAGE_INTENT_RE.search(text))
    now_str = time.strftime("%H:%M")
    user_html = (
        "<div class='msg user'><div class='who'>Пользователь</div>"
        f"<div class='txt'>{html.escape(text)}</div>"
        f"<div class='time'>{now_str}</div></div>"
    )
    try:
        if is_image:
            from providers.qwen import create_image, refine_image_prompt

            _ref = None
            if _SELF_REF_RE.search(text):
                _ref = await _bot_avatar_bytes(_tg())
            full_prompt = await refine_image_prompt(
                text, history, memory,
                ref_note=("The bot's CURRENT avatar photo is attached as the reference "
                          "image — design the new avatar/logo based on it, keeping its "
                          "recognizable core, unless the user asks for a completely "
                          "different style." if _ref else ""),
            )
            img, model = await create_image(full_prompt, ref_image=_ref)
            _gpid = photos.save_photo(uid, img)
            _u1 = db.add_history(uid, "user", text)
            _a1 = db.add_history(uid, "assistant", f"[картинка:{_gpid}] {text}")
            _img_url = f"/chats/{request.match_info['token']}/photo/{_gpid}"
            answer_html = (
                "<div class='msg'><div class='who'>ARMANI AI</div><div class='txt'>"
                f"<img class='photo' src='{_img_url}' alt='картинка'>"
                f"<div class='time'>🖼 {html.escape(model)}</div></div></div>"
            )
            _mirror_photo(uid, img, text, label)
        else:
            answer = await qchat(
                text, mode="text", memory=memory, history=history,
                tier=norm_tier(row["model"]),
            )
            _u2 = db.add_history(uid, "user", text)
            _a2 = db.add_history(uid, "assistant", answer)
            answer_html = (
                "<div class='msg'><div class='who'>ARMANI AI</div>"
                f"<div class='txt'>{_answer_html(answer)}</div>"
                f"<div class='time'>{now_str}</div></div>"
            )
            _mirror_text(uid, text, answer, split_llm_answer, label, label_html)
    except ProviderError:
        return web.json_response({"error": "Нейросети перегружены, попробуй через минуту."}, status=503)
    except Exception as e:
        return web.json_response({"error": f"Не вышло: {str(e)[:100]}"}, status=500)
    try:
        import asyncio as _aio

        import handlers as _h

        _aio.get_running_loop().create_task(_h._autoname_chat(uid, text[:120]))
    except Exception:
        pass
    _SEND_LAST[request.match_info["token"]] = time.monotonic()  # окно до конца обработки
    chat = db.get_chat(chat_id)
    return web.json_response({
        "ok": 1,
        "title": str(chat["title"])[:22],
        "user_html": user_html,
        "answer_html": answer_html,
        "ids": {"user": int(_u1 if is_image else _u2), "assistant": int(_a1 if is_image else _a2)},
    })


def _mirror_text(uid: int, question: str, answer: str, splitter, label: str = "", label_html: str = "") -> None:
    """Дублируем обмен в ленту Telegram, чтобы история бота была полной."""
    b = _tg()
    if b is None:
        return

    async def _go():
        try:
            await b.send_message(uid, f"{label}❓ {question[:500]}", parse_mode=None)
            parts = splitter(answer)[:4]
            if parts and label_html:
                try:
                    await b.send_message(uid, label_html + parts[0], parse_mode="HTML", disable_web_page_preview=True)
                    parts = parts[1:]
                except Exception:
                    pass
            for part in parts:
                try:
                    await b.send_message(uid, part, parse_mode="HTML", disable_web_page_preview=True)
                except Exception:
                    await b.send_message(uid, part[:4000], parse_mode=None)
        except Exception:
            pass

    import asyncio as _aio

    try:
        _aio.get_running_loop().create_task(_go())
    except Exception:
        pass


def _mirror_photo(uid: int, img: bytes, caption: str, label: str = "") -> None:
    b = _tg()
    if b is None:
        return

    async def _go():
        try:
            from aiogram.types import BufferedInputFile

            await b.send_photo(uid, photo=BufferedInputFile(img, filename="armani.jpg"),
                               caption=f"{label}🖼 {caption[:180]}")
        except Exception:
            pass

    import asyncio as _aio

    try:
        _aio.get_running_loop().create_task(_go())
    except Exception:
        pass


async def chats_new(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    cid = db.create_chat(uid)
    db.set_current_chat(uid, cid)
    db.set_mode(uid, "text")
    return web.json_response({"ok": 1, "id": cid, "title": db.get_chat(cid)["title"]})


async def chats_rename(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    try:
        data = await request.json()
        chat_id, title = int(data["chat_id"]), str(data["title"]).strip()[:60]
    except Exception:
        return web.json_response({"error": "bad"}, status=400)
    if not title:
        return web.json_response({"error": "пусто"}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": "not found"}, status=404)
    db.rename_chat(uid, chat_id, title)
    return web.json_response({"ok": 1, "title": title})


async def chats_delete(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
    except Exception:
        return web.json_response({"error": "bad"}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": "not found"}, status=404)
    chats = db.list_chats(uid)
    if len(chats) <= 1:
        return web.json_response({"error": "Последний чат удалить нельзя."}, status=400)
    db.delete_chat(uid, chat_id)
    if db.get_current_chat(uid) == chat_id:
        db.set_current_chat(uid, chats[0]["id"])
    return web.json_response({"ok": 1})


async def chats_share(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
    except Exception:
        return web.json_response({"error": "bad"}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": "not found"}, status=404)
    link = f"{config.PUBLIC_URL}/chat/{chat['share_token']}" if config.PUBLIC_URL else ""
    return web.json_response({"ok": 1, "link": link, "title": chat["title"]})


async def chats_poll(request: web.Request) -> web.Response:
    """Живая синхронизация: новые реплики чата (пишешь в боте → появляются в панели)."""
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": "expired"}, status=404)
    try:
        chat_id = int(request.query["chat_id"])
        after = int(request.query.get("after", "0"))
        view = int(request.query.get("view", chat_id))
    except Exception:
        return web.json_response({"error": "bad"}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": "not found"}, status=404)
    msgs = db.chat_messages_after(chat_id, after)
    out = []
    for m in msgs:
        inner = html.escape(m["content"]) if m["role"] == "user" else _answer_html(m["content"])
        inner = photos.render_photos(inner, f"/chats/{request.match_info['token']}")
        who = "Пользователь" if m["role"] == "user" else "ARMANI AI"
        cls = "msg user" if m["role"] == "user" else "msg"
        out.append({
            "id": m["id"], "role": m["role"],
            "html": (f"<div class='{cls}'><div class='who'>{who}</div>"
                     f"<div class='txt'>{inner}</div>"
                     f"<div class='time'>{html.escape(m['time'])}</div></div>"),
        })
    return web.json_response({
        "messages": out,
        "tabs": _tabs_html(uid, view),
        "cur": db.get_current_chat(uid),
        "title": chat["title"],
    })


async def chat_photo(request: web.Request) -> web.Response:
    """Фото для мини-апа и share-страницы (токен панели или share-токен)."""
    token = request.match_info["token"]
    uid = chats_token_uid(token)
    if not uid:
        chat = db.get_chat_by_token(token)
        uid = int(chat["user_id"]) if chat else None
    if not uid:
        return web.Response(status=404)
    f = photos.photo_path(uid, request.match_info["pid"])
    if not f:
        return web.Response(status=404)
    return web.FileResponse(f, headers={"Cache-Control": "public, max-age=86400"})


async def healthz(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "armani-webapp"})


def build_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/chatsapp", chats_app)
    app.router.add_post("/chatsapp/auth", chats_auth)
    app.router.add_get("/chats/{token}", chats_page)
    app.router.add_get("/chats/{token}/messages", chats_messages)
    app.router.add_post("/chats/{token}/switch", chats_switch)
    app.router.add_post("/chats/{token}/send", chats_send)
    app.router.add_post("/chats/{token}/new", chats_new)
    app.router.add_post("/chats/{token}/rename", chats_rename)
    app.router.add_post("/chats/{token}/delete", chats_delete)
    app.router.add_post("/chats/{token}/share", chats_share)
    app.router.add_get("/chats/{token}/poll", chats_poll)
    app.router.add_get("/chats/{token}/photo/{pid}", chat_photo)
    app.router.add_get("/chat/{token}/photo/{pid}", chat_photo)

    app.router.add_get("/oauth/google/start", oauth_start)
    app.router.add_get("/oauth/google/callback", oauth_callback)
    app.router.add_get("/site/{token}", site_index)
    app.router.add_get("/site/{token}/{path:.*}", site_file)
    app.router.add_get("/app/{rid}", app_page)
    app.router.add_get("/chat/{token}", chat_page)
    app.router.add_get("/healthz", healthz)
    return app
