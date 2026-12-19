"""Мини-приложение Telegram: страница полного ответа с кнопкой «Копировать».

Ничего лишнего: запрос, ответ нейронки, копирование. Тёмная тема ARMANI.
"""

import html
import re

from aiohttp import web

import db

CODE_RE = re.compile(r"```(\w+)?\n(.*?)```", re.DOTALL)


def _answer_html(answer: str) -> str:
    """Ответ -> HTML: код в <pre> с кнопкой копирования, остальное абзацами."""
    out: list[str] = []
    pos = 0
    for i, m in enumerate(CODE_RE.finditer(answer)):
        plain = html.escape(answer[pos : m.start()]).strip()
        if plain:
            out.append(f"<div class='txt'>{plain}</div>")
        lang = m.group(1) or "код"
        code = html.escape(m.group(2).rstrip())
        out.append(
            f"<div class='codebox'><div class='codebar'>"
            f"<span>{html.escape(lang)}</span>"
            f"<button onclick='copyEl(this)'>копировать</button></div>"
            f"<pre><code>{code}</code></pre></div>"
        )
        pos = m.end()
    plain = html.escape(answer[pos:]).strip()
    if plain:
        out.append(f"<div class='txt'>{plain}</div>")
    return "".join(out) or "<div class='txt'>(пусто)</div>"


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
__ANSWER__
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
    app.router.add_get("/app/{rid}", app_page)
    app.router.add_get("/chat/{token}", chat_page)
    app.router.add_get("/healthz", healthz)
    return app
