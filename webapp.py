"""ARMANI AI Telegram mini-app: chats, memory, services, files, and copying.

The interface uses original inline vector icons, a colourful dark responsive layout,
and token-protected workspace endpoints. Photo upload is intentionally not part
of this UI; existing photo rendering remains available for generated history.
"""

import html
import json

from sanitizer import _math_to_unicode, fractions_stash
import re
import secrets
import time

import httpx
from aiohttp import web

import config
import db
import i18n
import memory as memory_mod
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


COPY_SVG = (
    '<svg class="copyicon" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<rect x="8" y="8" width="11" height="12" rx="2"/>'
    '<path d="M5 16V5a2 2 0 0 1 2-2h9"/></svg>'
)
BACK_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
    'aria-hidden="true" focusable="false"><path d="m15 18-6-6 6-6"/></svg>'
)

# The ARMANI mark is a serif A between vertical side bars. The brand label
# remains separately in the Dynamic Island header; no triangle or AI caption.
ARMANI_LOGO_SVG = (
    '<svg viewBox="0 0 48 48" fill="none" aria-hidden="true" focusable="false">'
    '<path d="M8 6v36M40 6v36" stroke="#a78bfa" stroke-width="2.4" stroke-linecap="round"/>'
    '<text x="24" y="35" text-anchor="middle" fill="#a78bfa" '
    'font-family="Georgia, serif" font-size="30" font-weight="700">A</text>'
    '</svg>'
)


# Shared by the full-answer, chat, and public-reading pages.  Keeping the raw
# answer in a hidden textarea avoids copying UI labels or code-language bars.
COPY_JS = r"""
const _copyLabel=(btn,text)=>{const span=btn.querySelector('span');if(span)span.textContent=text;else btn.textContent=text};
function _copyDone(btn){
  const old=btn.querySelector('span')?btn.querySelector('span').textContent:btn.textContent;
  _copyLabel(btn,tr('answer.copied'));btn.classList.add('done');
  setTimeout(()=>{_copyLabel(btn,old);btn.classList.remove('done')},1400);
}
function fallbackCopy(text,done){
  const ta=document.createElement('textarea');ta.value=text;
  ta.setAttribute('readonly','');ta.style.cssText='position:fixed;left:-9999px;top:0;opacity:0';
  document.body.appendChild(ta);ta.focus();ta.select();
  let ok=false;try{ok=document.execCommand('copy')}catch(e){}
  document.body.removeChild(ta);if(ok)done();
}
function copyText(text,btn){
  const done=()=>_copyDone(btn);
  const fallback=()=>fallbackCopy(text,done);
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(text).then(done).catch(fallback);
  }else fallback();
}
function copyEl(btn){
  const code=btn.closest('.codebox')?.querySelector('code');
  if(code)copyText(code.innerText,btn);
}
function copyAnswer(btn){
  const source=btn.closest('.msg')?.querySelector('.answer-source');
  if(source)copyText(source.value,btn);
}
"""


def _copy_button(label: str, action: str, class_name: str = "") -> str:
    cls = f" {class_name}" if class_name else ""
    return (
        f"<button type='button' class='copybtn{cls}' onclick='{action}' "
        f"aria-label='{html.escape(label, quote=True)}'>{COPY_SVG}"
        f"<span>{html.escape(label)}</span></button>"
    )


def _answer_source(content: str, element_id: str = "") -> str:
    id_attr = f" id='{element_id}'" if element_id else ""
    return f"<textarea{id_attr} class='answer-source' hidden>{html.escape(content, quote=False)}</textarea>"


def _tr(key: str, language: str | None = None, **kwargs) -> str:
    return i18n.t(key, language, **kwargs)


def _render_i18n(template: str, language: str | None = None, **values) -> str:
    """Render HTML translation tokens and inject the JS catalog safely.

    __H_key__ is for HTML text/attributes; JavaScript uses the injected
    I18N object and t('key'), so quotes and apostrophes cannot break it.
    """
    lang = i18n.normalize(language or i18n.current_language())

    def _html_token(match):
        return html.escape(_tr(match.group(1), lang), quote=True)

    rendered = re.sub(r"__H_([A-Za-z0-9_.]+)__", _html_token, template)
    catalog = json.dumps(i18n.TRANSLATIONS[lang], ensure_ascii=False).replace("</", "<\\/")
    rendered = rendered.replace("__LANG__", lang)
    rendered = rendered.replace("__LANG_JSON__", json.dumps(lang))
    rendered = rendered.replace("__I18N__", catalog)
    rendered = rendered.replace("__COPY_JS__", COPY_JS)
    rendered = rendered.replace("__COPY_SVG__", COPY_SVG)
    rendered = rendered.replace("__BACK_SVG__", BACK_SVG)
    rendered = rendered.replace("__ARMANI_LOGO__", ARMANI_LOGO_SVG)
    for key, value in values.items():
        rendered = rendered.replace("__" + key + "__", str(value))
    return rendered


def _request_uid(request: web.Request) -> int | None:
    token = request.match_info.get("token")
    if token:
        uid = chats_token_uid(token)
        if uid:
            return uid
        chat = db.get_chat_by_token(token)
        if chat:
            return int(chat["user_id"])
        uid = db_helpers.find_user_by_site_token(token)
        return int(uid) if uid else None
    rid = request.match_info.get("rid")
    if rid:
        row = db.get_long_answer(rid)
        return int(row["user_id"]) if row else None
    # The OAuth callback carries only `state`.  Reuse the server-side state entry
    # solely to select the saved UI language; this does not grant or change access.
    state = request.query.get("state", "")
    oauth_entry = globals().get("_oauth_states", {}).get(state)
    if oauth_entry:
        return int(oauth_entry[0])
    # OAuth start links carry the Telegram user id solely to select the saved UI
    # language; no additional identity or authorization decision is made here.
    raw_uid = request.query.get("uid", "")
    return int(raw_uid) if raw_uid.isdigit() else None


@web.middleware
async def language_middleware(request: web.Request, handler):
    """Make the saved language available to every mini-app/provider call."""
    uid = _request_uid(request)
    language = None
    if uid is not None:
        try:
            language = db.get_user_language(uid)
        except Exception:
            language = None
    with i18n.use_language(language or "ru"):
        return await handler(request)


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
            lang = parts[idx - 1] or _tr("common.code")
            out.append(
                f"<div class='codebox'><div class='codebar'>"
                f"<span>{html.escape(lang)}</span>"
                f"{_copy_button(_tr('chat.copy'), 'copyEl(this)', 'copy-code')}</div>"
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
    return joined or f"<p>({_tr('common.empty')})</p>"


def _message_html(m, photo_base: str = "", *, copy_answer: bool = True) -> str:
    """Render a chat bubble with a distinct user/ARMANI visual identity."""
    is_user = m["role"] == "user"
    who = _tr("chat.user") if is_user else "ARMANI AI"
    time = html.escape(m["time"])
    if is_user:
        cls = "msg user"
        head = (
            f"<div class='msghead'><span class='who'>{who}</span>"
            f"<span class='time'>{time}</span></div>"
        )
    else:
        cls = "msg assistant"
        head = (
            f"<div class='msghead'><span class='msg-avatar' aria-hidden='true'>{ARMANI_LOGO_SVG}</span>"
            f"<span class='who'>{who}</span><span class='time'>{time}</span></div>"
        )
    inner = html.escape(m["content"]) if is_user else _answer_html(m["content"])
    if photo_base:
        inner = photos.render_photos(inner, photo_base)
    inner = photos.render_history_labels(inner)
    source = "" if is_user else _answer_source(m["content"])
    action = _copy_button(_tr("answer.copy_all"), "copyAnswer(this)", "answer-copy") if not is_user else ""
    return (
        f"<div class='{cls}'>{head}"
        f"<div class='txt'>{inner}</div>"
        f"{action}{source}</div>"
    )


PAGE = """<!doctype html><html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>ARMANI AI — __H_answer.answer__</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{color-scheme:dark;--bg:#08090c;--surface:#12141a;--surface2:#191c24;--line:#2b303b;--text:#f5f5f7;--muted:#a7adba;--accent:#a78bfa;--accent-text:#171020;--blue:#60a5fa;--blue-text:#07182c;--blue-soft:rgba(96,165,250,.13);--green:#34d399;--green-text:#052b1d;--violet:#a78bfa;--violet-text:#1b1030;--violet-soft:rgba(167,139,250,.14)}
*{box-sizing:border-box;margin:0;padding:0}
[hidden]{display:none!important}
html{background:var(--bg)}
body{background:var(--bg);color:var(--text);font:15px/1.6 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;padding:calc(14px + env(safe-area-inset-top)) 14px calc(28px + env(safe-area-inset-bottom))}
button{font:inherit;cursor:pointer;-webkit-tap-highlight-color:transparent}
button:focus-visible,a:focus-visible{outline:2px solid var(--text);outline-offset:3px}
.page{width:min(100%,820px);margin:0 auto}
.hdr{display:flex;align-items:center;gap:10px;margin-bottom:18px}
.backbtn{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:8px 10px;border:1px solid var(--line);border-radius:16px;background:var(--surface);color:var(--muted);font-size:13px;font-weight:700}.backbtn svg{width:19px;height:19px}.backbtn:active{background:var(--surface2);color:var(--text)}
.logo{width:34px;height:34px;border:1px solid var(--line);border-radius:10px;display:grid;place-items:center;color:var(--text);background:var(--surface)}
.logo svg{width:21px;height:auto}
.brand{font-weight:750;font-size:14px;letter-spacing:.14em}
.card{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:14px;margin-bottom:16px}
.lbl{font-size:11px;letter-spacing:.12em;color:var(--muted);text-transform:uppercase;margin-bottom:7px}
.txt{white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}
#answer p{margin:0 0 10px;line-height:1.65}
#answer h2,#answer h3,#answer h4{color:var(--text);margin:18px 0 8px;line-height:1.3}
#answer h2{font-size:19px}#answer h3{font-size:16px}#answer h4{font-size:14.5px;color:var(--muted)}
#answer strong{color:var(--text)}#answer em{color:var(--muted)}
#answer code{background:var(--surface2);border:1px solid var(--line);border-radius:6px;padding:1px 6px;font:12.5px ui-monospace,Menlo,Consolas,monospace;color:var(--text);word-break:break-word}
#answer .frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 3px}#answer .frac .fn{border-bottom:1.5px solid var(--text);padding:0 5px}#answer .frac .fd{padding:0 5px}
#answer .tblwrap{overflow-x:auto;margin:0 0 12px;border-radius:10px;border:1px solid var(--line)}
#answer table{width:100%;border-collapse:collapse;font-size:13.5px}
#answer th{background:var(--surface2);color:var(--text);text-align:left;padding:7px 10px;border:1px solid var(--line);font-weight:600;white-space:nowrap}
#answer td{padding:6px 10px;border:1px solid var(--line);color:var(--text)}
#answer tr:nth-child(even) td{background:var(--surface)}
#answer ul,#answer ol{margin:0 0 12px 22px;line-height:1.55}#answer li{margin:0 0 5px}
#answer hr{border:0;border-top:1px solid var(--line);margin:14px 0}
#answer blockquote{border-left:3px solid var(--muted);background:var(--surface2);padding:8px 12px;margin:0 0 12px;border-radius:0 10px 10px 0;color:var(--muted)}
#answer a{color:var(--text);text-decoration:underline;text-underline-offset:3px}
.codebox{background:var(--surface);border:1px solid var(--line);border-radius:14px;overflow:hidden;margin-bottom:12px}
.codebar{display:flex;justify-content:space-between;align-items:center;gap:8px;background:var(--surface2);padding:7px 10px;font-size:12px;color:var(--muted)}
.copybtn{display:inline-flex;align-items:center;justify-content:center;gap:6px;background:var(--surface);color:var(--text);border:1px solid var(--line);border-radius:10px;min-height:40px;padding:7px 11px;font-size:12px;font-weight:650}
.copybtn:active,.copybtn.done{background:var(--surface2);color:var(--muted)}
.copyicon{display:block;width:17px;height:17px;flex:0 0 auto}
pre{padding:13px;overflow-x:auto;font:12.5px/1.5 ui-monospace,Menlo,Consolas,monospace;color:var(--text);tab-size:4}
.big{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;margin-top:16px;background:var(--accent);color:var(--accent-text);border:1px solid var(--accent);border-radius:14px;min-height:52px;padding:13px 18px;font-size:15px;font-weight:750}
.big:active{background:var(--muted)}
.answer-source{display:none!important}
@media(max-width:520px){body{padding-left:11px;padding-right:11px}.card{padding:12px;border-radius:14px}#answer h2{font-size:18px}.codebar{align-items:flex-start}.copybtn{min-height:44px}}
@media(min-width:700px){body{padding-left:24px;padding-right:24px}.card{padding:18px}}
/* Keep the full-answer view in the same colourful dark theme. */
body{background-image:radial-gradient(700px 360px at 100% 0%,rgba(167,139,250,.08),transparent 70%)}
.backbtn{color:var(--blue);background:var(--blue-soft);border-color:rgba(96,165,250,.30)}
.logo{color:var(--violet);background:var(--violet-soft);border-color:rgba(167,139,250,.32)}
.copybtn{color:var(--blue);background:var(--blue-soft);border-color:rgba(96,165,250,.30)}
.copybtn:active,.copybtn.done{color:var(--green-text);background:var(--green);border-color:var(--green)}
.big{background:var(--violet);color:var(--violet-text);border-color:var(--violet)}
.big:active{background:var(--violet);color:var(--violet-text)}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}}
</style></head><body><main class="page">
<div class="hdr"><button type="button" class="backbtn" onclick="goBack()" aria-label="__H_nav.back__">__BACK_SVG__<span>__H_nav.back__</span></button><div class="logo">__ARMANI_LOGO__</div><div class="brand">ARMANI AI</div></div>
<div class="card"><div class="lbl">__H_answer.request__</div><div class="txt">__REQUEST__</div></div>
<div class="lbl">__H_answer.answer__</div>
<div id="answer">__ANSWER__</div>
<button class="big copybtn" onclick="copyAll(this)">__COPY_SVG__<span>__H_answer.copy_all__</span></button>
__ANSWER_SOURCE__
</main>
<script>
const I18N=__I18N__;
const tr=(key)=>I18N[key]||key;
__COPY_JS__
function copyAll(btn){
  const source=document.getElementById('answer-source');
  copyText(source?source.value:document.getElementById('answer').innerText,btn);
}
function goBack(){
  try{if(window.Telegram&&Telegram.WebApp&&Telegram.WebApp.close){Telegram.WebApp.close();return}}catch(e){}
  if(window.history.length>1)window.history.back();else window.close();
}
</script></body></html>"""


# ------------------------------------------------- Google OAuth (Drive)

_oauth_states: dict[str, tuple[int, float]] = {}


def _oauth_page(title: str, body: str, ok: bool = True) -> web.Response:
    color = "var(--text)" if ok else "var(--muted)"
    language = i18n.current_language()
    return web.Response(
        text=(
            f"<!doctype html><html lang=\"{language}\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1,viewport-fit=cover\">"
            f"<title>{html.escape(title)}</title><style>"
            ":root{color-scheme:dark;--bg:#0a0a0a;--surface:#151515;--line:#303030;--text:#f4f4f4;--muted:#a3a3a3}"
            "body{background:var(--bg);color:var(--text);font:16px/1.5 -apple-system,'Segoe UI',Roboto,sans-serif;"
            "display:flex;align-items:center;justify-content:center;min-height:100vh;min-height:100dvh;margin:0;padding:24px}"
            ".c{max-width:420px;padding:28px;border:1px solid var(--line);border-radius:16px;text-align:center;background:var(--surface)}"
            f"h1{{color:{color};font-size:20px}}p{{color:var(--muted)}}"
            "@media(prefers-color-scheme:light){:root{color-scheme:light;--bg:#fff;--surface:#f5f5f5;--line:#d2d2d2;--text:#151515;--muted:#606060}}"
            "</style></head><body><div class=\"c\"><h1>"
            + html.escape(title) + "</h1><p>" + body + "</p></div></body></html>"
        ),
        content_type="text/html", headers={"Cache-Control": "no-store"},
    )


async def oauth_start(request: web.Request) -> web.StreamResponse:
    if not config.GOOGLE_READY:
        return _oauth_page(_tr("oauth.not_configured_title"), _tr("oauth.not_configured"), ok=False)
    try:
        uid = int(request.query["uid"])
    except Exception:
        return _oauth_page(_tr("oauth.invalid_title"), _tr("oauth.invalid"), ok=False)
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
        return _oauth_page(_tr("oauth.denied_title"), _tr("oauth.denied"), ok=False)
    if err:
        return _oauth_page(_tr("oauth.cancelled_title"), _tr("oauth.cancelled"), ok=False)
    code = request.query.get("code", "")
    state = request.query.get("state", "")
    uid_ts = _oauth_states.pop(state, None)
    if not code or not uid_ts or time.time() - uid_ts[1] > 600:
        return _oauth_page(_tr("oauth.expired_title"), _tr("oauth.expired"), ok=False)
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
            return _oauth_page(_tr("oauth.failed_title"), _tr("oauth.failed"), ok=False)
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
        return _oauth_page(_tr("oauth.connected_title"), _tr("oauth.connected"))
    except Exception as e:
        return _oauth_page(
            _tr("oauth.invalid_title"),
            f"{html.escape(type(e).__name__)}. {_tr('oauth.error')}",
            ok=False,
        )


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
            f"<!doctype html><html lang=\"{i18n.current_language()}\"><head><meta charset=\"utf-8\">"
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
        return _site_404(_tr("site.invalid_or_missing"))
    index = root / "index.html"
    if not index.is_file():
        return _site_404(_tr("site.no_index"))
    return web.FileResponse(index, headers={"Cache-Control": "no-store"})


async def site_file(request: web.Request) -> web.StreamResponse:
    root, _uid = _site_root(request.match_info["token"])
    if root is None:
        return _site_404(_tr("site.invalid"))
    rel = request.match_info["path"].rstrip("/")
    if not rel:  # "/site/xxx/" — это главная страница
        index = root / "index.html"
        if index.is_file():
            return web.FileResponse(index, headers={"Cache-Control": "no-store"})
        return _site_404(_tr("site.no_index"))
    target = (root / rel).resolve()
    if not str(target).startswith(str(root)) or not target.is_file():
        return _site_404(_tr("site.file_not_found"))
    return web.FileResponse(target, headers={"Cache-Control": "no-store"})


async def app_page(request: web.Request) -> web.Response:
    rid = request.match_info["rid"]
    row = db.get_long_answer(rid)
    if row is None:
        return web.Response(text=_tr("common.not_found"), status=404)
    html_page = _render_i18n(
        PAGE,
        REQUEST=html.escape(row["request"]),
        ANSWER=_answer_html(row["answer"]),
        ANSWER_SOURCE=_answer_source(row["answer"], "answer-source"),
    )
    return web.Response(
        text=html_page, content_type="text/html", headers={"Cache-Control": "no-store"}
    )


async def chat_page(request: web.Request) -> web.Response:
    token = request.match_info["token"]
    chat = db.get_chat_by_token(token)
    if chat is None:
        return web.Response(text=_tr("mini.not_found"), status=404)
    msgs = db.chat_messages(chat["id"], limit=100)
    blocks = [_message_html(m, f"/chat/{token}") for m in msgs]
    body = "".join(blocks) or f"<div class='msg empty-state'><div class='txt'>{_tr('chat.empty')}</div></div>"
    page = _render_i18n(
        SHARE_PAGE, TITLE=html.escape(chat["title"]), BODY=body
    )
    return web.Response(
        text=page, content_type="text/html", headers={"Cache-Control": "no-store"}
    )


# ---------------------------------------------------------------- панель чатов

CHATS_TOKEN_TTL = 7200  # seconds; both token caches share this expiry policy
_CHATS_TOKENS: dict[str, tuple[int, float]] = {}  # token -> (uid, created_ts)


def chats_token_create(uid: int) -> str:
    now = time.time()
    for t in [
        t for t, (_, ts) in _CHATS_TOKENS.items() if now - ts > CHATS_TOKEN_TTL
    ]:
        _CHATS_TOKENS.pop(t, None)
    token = secrets.token_urlsafe(18)
    _CHATS_TOKENS[token] = (uid, now)
    return token


def chats_token_uid(token: str) -> int | None:
    ent = _CHATS_TOKENS.get(token)
    if not ent or time.time() - ent[1] > CHATS_TOKEN_TTL:
        _CHATS_TOKENS.pop(token, None)
        return None
    return ent[0]


def _tabs_html(uid: int, view_id: int) -> str:
    chats = db.list_chats(uid, limit=10)
    tabs = []
    for c in chats:
        t = html.escape(str(c["title"])[:22])
        sel = " sel" if c["id"] == view_id else ""
        tabs.append(f"<button type='button' class='tab{sel}' data-id='{c['id']}' onclick='openChat(this)'>{t}</button>")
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
        tabs.append(f"<button type='button' class='tab{sel}' data-id='{c['id']}' onclick='openChat(this)'>{t}</button>")
    msgs = db.chat_messages(view_id, limit=60)
    blocks = [
        _message_html(m, f"/chats/{token}" if token else "")
        for m in msgs
    ]
    body = "".join(blocks) or f"<div class='msg empty-state'><div class='txt'>{_tr('chat.empty')}</div></div>"
    last_id = max((m.get("id") or 0 for m in msgs), default=0)
    return "".join(tabs), body, int(view_id), int(current), int(last_id)


_UID_TOKENS: dict[int, tuple[str, float]] = {}


def _uid_token(uid: int) -> str:
    """Reuse one panel link per user, but never beyond the panel-token TTL."""
    now = time.time()
    ent = _UID_TOKENS.get(uid)
    if (
        ent
        and now - ent[1] < CHATS_TOKEN_TTL
        and chats_token_uid(ent[0]) == uid
    ):
        return ent[0]
    token = chats_token_create(uid)
    _UID_TOKENS[uid] = (token, now)
    if len(_UID_TOKENS) > 2000:
        for k in [
            k for k, (_, ts) in _UID_TOKENS.items() if now - ts > CHATS_TOKEN_TTL
        ]:
            _UID_TOKENS.pop(k, None)
    return token


INITDATA_TTL = 300  # seconds; the launcher exchanges initData immediately


def _initdata_uid_raw(raw: str | None) -> int | None:
    """Validate Telegram's signature and reject replayed/old initData."""
    if not raw:
        return None
    try:
        import hashlib, hmac, json as _json
        from urllib.parse import parse_qsl

        pairs = dict(parse_qsl(raw))
        h = pairs.pop("hash", "")
        auth_date = int(pairs.get("auth_date", "0"))
        now = time.time()
        if not auth_date or now - auth_date > INITDATA_TTL or auth_date - now > 60:
            return None
        check = chr(10).join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, h):
            return None
        user = _json.loads(pairs.get("user", "{}"))
        return int(user.get("id")) or None
    except Exception:
        return None


def _initdata_uid(request: web.Request) -> int | None:
    return _initdata_uid_raw(request.headers.get("X-Tg-Init"))


LAUNCHER = """<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>ARMANI AI — __H_nav.chats__</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{color-scheme:dark;--bg:#121316;--surface:#1b1d21;--line:#35383e;--text:#f1f1f2;--muted:#a8aab0}
*{box-sizing:border-box;margin:0;padding:0}body{background:var(--bg);color:var(--text);font:15px -apple-system,'Segoe UI',Roboto,Arial,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;min-height:100dvh;padding:calc(24px + env(safe-area-inset-top)) 20px calc(24px + env(safe-area-inset-bottom))}.loader{text-align:center;max-width:360px;width:100%}.logo{width:58px;height:58px;border:1px solid var(--line);border-radius:17px;background:var(--surface);color:var(--text);display:grid;place-items:center;margin:0 auto 18px}.logo svg{width:31px;height:auto}h1{font-size:21px;margin-bottom:8px;letter-spacing:.08em}#st{color:var(--muted);line-height:1.5}.sub{color:var(--muted);font-size:12px;margin-top:14px;opacity:.75}@media(prefers-color-scheme:light){:root{color-scheme:light;--bg:#fff;--surface:#f5f5f5;--line:#d2d2d2;--text:#151515;--muted:#606060}}
</style></head><body><main class="loader">
<div class="logo">__ARMANI_LOGO__</div>
<h1>ARMANI AI</h1><div id="st" role="status" aria-live="polite">__H_mini.opening__</div><div class="sub">__H_mini.subtitle__</div>
</main>
<script>
const I18N=__I18N__;
const tr=(key)=>I18N[key]||key;
try{Telegram.WebApp.ready();Telegram.WebApp.expand()}catch(e){}
(async()=>{
const st=document.getElementById('st');
try{
  const init=window.Telegram&&window.Telegram.WebApp?window.Telegram.WebApp.initData:'';
  if(!init){st.textContent=tr('mini.open_history');return}
  const r=await fetch('/chatsapp/auth',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({init})});
  if(!r.ok){st.textContent=tr('mini.auth_error');return}
  const d=await r.json();
  location.replace('/chats/'+d.token);
}catch(e){st.textContent=tr('mini.network')}
})();
</script></body></html>"""


LANGUAGE_PAGE = """<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>ARMANI AI — __H_language.mini_title__</title>
<style>
:root{color-scheme:dark;--bg:#08090c;--surface:#12141a;--surface2:#191c24;--line:#2b303b;--text:#f5f5f7;--muted:#a7adba;--accent:#a78bfa;--accent-text:#171020;--blue:#60a5fa;--blue-text:#07182c;--green:#34d399;--green-text:#052b1d;--violet:#a78bfa;--violet-text:#1b1030}
*{box-sizing:border-box;margin:0;padding:0}body{background:var(--bg);color:var(--text);font:16px/1.5 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;min-height:100vh;min-height:100dvh;padding:calc(24px + env(safe-area-inset-top)) 18px calc(24px + env(safe-area-inset-bottom));display:flex;align-items:center;justify-content:center}.card{width:min(100%,520px);background:var(--surface);border:1px solid var(--line);border-radius:20px;padding:22px}h1{font-size:23px;margin-bottom:8px}p{color:var(--muted);margin-bottom:18px}.intro{white-space:pre-line;margin-bottom:18px;color:var(--muted);font-size:14px}.langbtn{display:flex;align-items:center;justify-content:flex-start;gap:12px;min-height:56px;margin:9px 0;border-radius:14px;background:var(--surface2);color:var(--text);border:1px solid var(--line);text-decoration:none;font-size:16px;font-weight:700;padding:10px 14px}.langbtn:active{background:var(--accent);color:var(--accent-text)}.langcode{display:grid;place-items:center;width:38px;height:30px;border:1px solid var(--line);border-radius:8px;font-size:11px;letter-spacing:.08em}.note{font-size:13px;margin:16px 0 0}.back{display:inline-flex;align-items:center;gap:7px;color:var(--muted);font-size:13px;margin-top:17px;text-decoration:none}.back svg{width:18px;height:18px}.back:active{color:var(--text)}body{background-image:radial-gradient(650px 360px at 100% 0%,rgba(167,139,250,.09),transparent 70%)}
.card{box-shadow:0 12px 30px rgba(0,0,0,.16);border-color:rgba(167,139,250,.25)}
.langbtn[href$="/ru"]{background:var(--green);color:var(--green-text);border-color:var(--green)}
.langbtn[href$="/en"]{background:var(--blue);color:var(--blue-text);border-color:var(--blue)}
.langbtn[href$="/zh"]{background:var(--violet);color:var(--violet-text);border-color:var(--violet)}
.langcode{border-color:currentColor}
.langbtn:active{filter:brightness(1.06)}
.back{color:var(--blue)}
</style></head><body><main class="card">
<h1>__H_language.mini_title__</h1><p>__H_language.subtitle__</p>
<div class="intro">__INTRO__</div>
<a class="langbtn" href="/chats/__TOKEN__/language/ru"><span class="langcode">RU</span><span>Русский</span></a>
<a class="langbtn" href="/chats/__TOKEN__/language/en"><span class="langcode">EN</span><span>English</span></a>
<a class="langbtn" href="/chats/__TOKEN__/language/zh"><span class="langcode">ZH</span><span>中文</span></a>
<p class="note">__H_language.mini_description__</p>
<a class="back" href="/chats/__TOKEN__">__BACK_SVG__<span>__H_nav.back_chats__</span></a>
</main></body></html>"""


async def chats_language_page(request: web.Request) -> web.Response:
    token = request.match_info["token"]
    uid = chats_token_uid(token)
    if not uid:
        return web.Response(text=_tr("mini.expired"), status=404)
    current = db.get_user_language(uid)
    intro = (
        _tr("language.mini_first", current)
        if i18n.is_supported(current)
        else _tr("language.mini_first", "ru")
    )
    page = _render_i18n(
        LANGUAGE_PAGE, current or "ru", TOKEN=token,
        INTRO=html.escape(intro),
    )
    return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-store"})


async def chats_language_set(request: web.Request) -> web.Response:
    token = request.match_info["token"]
    uid = chats_token_uid(token)
    if not uid:
        return web.Response(text=_tr("mini.expired"), status=404)
    language = request.match_info["language"]
    if not i18n.is_supported(language):
        return web.Response(text=_tr("common.error"), status=400)
    db.set_language(uid, language)
    try:
        from commands import set_user_commands

        bot = _tg()
        if bot is not None:
            await set_user_commands(bot, uid, language)
    except Exception:
        # A command-menu refresh must never block the mini-app language switch.
        pass
    raise web.HTTPFound(f"/chats/{token}")


def _panel_workspace(uid: int):
    from pathlib import Path

    root = Path("/data/workspace") if Path("/data").is_dir() else Path("workspace")
    return root / str(uid)


def _safe_panel_file(uid: int, relative: str):
    """Resolve a workspace file without allowing `..` or symlink escapes."""
    from pathlib import Path

    base = _panel_workspace(uid).resolve()
    candidate = (base / relative).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _panel_files(uid: int) -> list:
    base = _panel_workspace(uid).resolve()
    if not base.is_dir():
        return []
    files = []
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        try:
            relative = path.relative_to(base).as_posix()
        except ValueError:
            continue
        if _safe_panel_file(uid, relative) is not None:
            files.append((relative, path))
    return sorted(files, key=lambda item: item[0])[:50]


async def chats_services(request: web.Request) -> web.Response:
    """Public-safe connection states; credentials never leave the bot database."""
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    settings = db_helpers.list_user_settings(uid)
    definitions = (
        ("github", "GitHub", ("github_pat",)),
        ("gmail", "Gmail", ("gmail_app_password", "gmail_email")),
        ("gdrive", "Google Drive", ()),
    )
    services = []
    for service_id, title, keys in definitions:
        linked = bool(settings.get("gdrive_oauth_refresh")) if service_id == "gdrive" else all(
            settings.get(key) for key in keys
        )
        services.append({"id": service_id, "title": title, "linked": bool(linked)})
    return web.json_response(
        {"services": services}, headers={"Cache-Control": "no-store"}
    )


async def chats_files(request: web.Request) -> web.Response:
    """List only the authenticated user's agent workspace."""
    token = request.match_info["token"]
    uid = chats_token_uid(token)
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    from urllib.parse import quote

    files = [
        {
            "name": relative,
            "size": path.stat().st_size,
            "url": f"/chats/{token}/files/{quote(relative, safe='/')}",
        }
        for relative, path in _panel_files(uid)
    ]
    site_url = ""
    if _safe_panel_file(uid, "index.html") and config.PUBLIC_URL:
        site_url = f"/site/{db_helpers.ensure_site_token(uid)}"
    return web.json_response(
        {"files": files, "site_url": site_url}, headers={"Cache-Control": "no-store"}
    )


def _panel_zip(uid: int) -> bytes | None:
    import io
    import zipfile

    files = _panel_files(uid)
    if not files or sum(path.stat().st_size for _name, path in files) > 45_000_000:
        return None
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path in files:
            archive.write(path, name)
    return buffer.getvalue()


async def chats_files_zip(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    import asyncio

    data = await asyncio.to_thread(_panel_zip, uid)
    if data is None:
        return web.json_response({"error": _tr("files.archive_empty")}, status=404)
    return web.Response(
        body=data,
        content_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="armani-site.zip"'},
    )


async def chats_file(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.Response(text=_tr("mini.expired"), status=404)
    path = _safe_panel_file(uid, request.match_info.get("path", ""))
    if path is None:
        return web.Response(text=_tr("files.not_found"), status=404)
    return web.FileResponse(path, headers={"Cache-Control": "private, no-store"})


async def chats_app(request: web.Request) -> web.Response:
    """Шапка бота: лаунчер берёт initData из Telegram.WebApp и обменивает на токен."""
    language = request.query.get("lang", "ru")
    page = _render_i18n(LAUNCHER, language)
    return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-store"})


async def chats_auth(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    uid = _initdata_uid_raw(data.get("init"))
    if not uid:
        return web.json_response({"error": _tr("mini.auth_error")}, status=401)
    return web.json_response({"token": _uid_token(uid)})


async def chats_memory_get(request: web.Request) -> web.Response:
    """Память доступна только внутри авторизованного мини-апа."""
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    return web.json_response(
        {"memory": db.get_memory(uid)},
        headers={"Cache-Control": "no-store"},
    )


async def chats_memory_save(request: web.Request) -> web.Response:
    """Редактирование долговременной памяти — только через мини-ап."""
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError("expected object")
        value = data.get("memory", "")
        if not isinstance(value, str):
            raise ValueError("memory must be text")
    except (ValueError, TypeError):
        return web.json_response({"error": _tr("common.error")}, status=400)
    value = value.strip()
    if len(value) > 2000:
        return web.json_response({"error": _tr("mini.memory_too_long")}, status=400)
    db.set_memory(uid, value)
    return web.json_response({"ok": True, "memory": value})


async def chats_page(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.Response(text=_tr("mini.expired"), status=404)
    language = db.get_user_language(uid)
    if not i18n.is_supported(language):
        page = _render_i18n(
            LANGUAGE_PAGE, "ru", TOKEN=request.match_info["token"],
            INTRO=html.escape(_tr("language.mini_first", "ru")),
        )
        return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-store"})
    view_id = None
    try:
        qv = int(request.query["chat"])
        chat = db.get_chat(qv)
        if chat and chat["user_id"] == uid:
            view_id = qv
    except Exception:
        view_id = None
    tabs, body, vid, cur, last_id = _chats_body(uid, view_id, token=request.match_info["token"])
    page = _render_i18n(
        CHATS_PAGE, language,
        TABS=tabs, BODY=body, TOKEN=request.match_info["token"],
        VIEW=str(vid), CUR=str(cur), LASTID=str(last_id),
    )
    return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-store"})


async def chats_messages(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    try:
        chat_id = int(request.query["chat_id"])
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": _tr("mini.not_found")}, status=404)
    messages = db.chat_messages(chat_id, limit=60)
    blocks = [
        _message_html(m, f"/chats/{request.match_info['token']}")
        for m in messages
    ]
    body = "".join(blocks) or f"<div class='msg empty-state'><div class='txt'>{_tr('chat.empty')}</div></div>"
    last_id = max((m.get("id") or 0 for m in messages), default=0)
    return web.json_response({"html": body, "title": chat["title"], "last_id": last_id})


async def chats_switch(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": _tr("mini.not_found")}, status=404)
    db.set_current_chat(uid, chat_id)
    return web.json_response({"ok": True, "title": chat["title"]})


CHAT_PAGE = CHATS_PAGE = """<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>ARMANI AI — __H_nav.chats__</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{color-scheme:dark;--bg:#08090c;--surface:rgba(18,20,26,.72);--surface2:rgba(25,28,36,.64);--line:rgba(255,255,255,.14);--text:#f5f5f7;--muted:#a7adba;--accent:#a78bfa;--accent2:#c4b5fd;--accent-text:#171020;--danger:#fb7185;--blue:#60a5fa;--blue-text:#07182c;--blue-soft:rgba(96,165,250,.13);--green:#34d399;--green-text:#052b1d;--green-soft:rgba(52,211,153,.13);--yellow:#fbbf24;--yellow-text:#2a1b02;--yellow-soft:rgba(251,191,36,.13);--orange:#fb923c;--orange-text:#2b1303;--orange-soft:rgba(251,146,60,.13);--violet:#a78bfa;--violet-text:#1b1030;--violet-soft:rgba(167,139,250,.14)}
*{box-sizing:border-box;margin:0;padding:0}
[hidden]{display:none!important}
html,body{height:100%;background:var(--bg)}
body{color:var(--text);font:15px/1.5 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;display:flex;flex-direction:column;height:100vh;height:100dvh;overflow:hidden;position:relative}
button,input,textarea{font:inherit}
button{cursor:pointer;-webkit-tap-highlight-color:transparent}
button:focus-visible,input:focus-visible,textarea:focus-visible,a:focus-visible{outline:2px solid var(--accent2);outline-offset:2px}
button:disabled{opacity:.5;cursor:default}
svg{display:block;width:22px;height:22px;flex:0 0 auto}
#appbar{flex:0 0 auto;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:calc(10px + env(safe-area-inset-top)) 12px 9px;background:var(--bg);border-bottom:1px solid var(--line);z-index:5}
.brand{display:flex;align-items:center;gap:9px;min-width:0}
.logo{width:36px;height:36px;border:1px solid var(--line);border-radius:11px;background:var(--surface);color:var(--text);display:grid;place-items:center;flex:0 0 auto}
.logo svg{width:21px;height:auto}
.brandtext{min-width:0}.brandtext h1{font-size:14px;line-height:1.2;letter-spacing:.05em;white-space:nowrap}.brandtext span{display:block;color:var(--muted);font-size:11px;margin-top:3px;white-space:nowrap}
.nav{display:flex;gap:5px;flex:0 0 auto}.navbtn{min-height:44px;min-width:44px;padding:0 9px;border:1px solid var(--line);border-radius:13px;background:var(--surface);color:var(--muted);display:inline-flex;align-items:center;justify-content:center;gap:6px;font-weight:700;font-size:11px}.navbtn.active{background:var(--accent);color:var(--accent-text);border-color:var(--accent)}.navbtn svg{width:19px;height:19px}
.panelback{display:flex;align-items:center;gap:7px;width:max-content;max-width:100%;min-height:44px;margin:0 auto 12px;padding:8px 12px;border:1px solid var(--line);border-radius:16px;background:var(--surface);color:var(--muted);font-size:13px;font-weight:700}.panelback svg{width:19px;height:19px}.panelback:active{background:var(--surface2);color:var(--text)}
#chatview,#memoryview,#servicesview,#filesview{flex:1;min-height:0;display:flex;flex-direction:column}
.tabs{display:flex;gap:7px;overflow-x:auto;padding:9px 12px 7px;flex:0 0 auto;scrollbar-width:none}.tabs::-webkit-scrollbar{display:none}.tab{flex:0 0 auto;min-height:40px;display:inline-flex;align-items:center;background:var(--surface);border:1px solid var(--line);border-radius:13px;padding:0 14px;color:var(--muted);font-size:13px;font-weight:650;cursor:pointer;white-space:nowrap}.tab.sel{background:var(--surface2);color:var(--text);border-color:var(--muted)}
#switchrow{padding:0 12px 7px;display:none}#switch{width:100%;min-height:44px;background:var(--surface2);color:var(--text);border:1px solid var(--line);border-radius:13px;padding:8px 14px;font-size:13px;font-weight:700}#switch:disabled{color:var(--muted)}
#hint{font-size:12px;color:var(--muted);text-align:center;padding:0 12px 7px}
#chatbar{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:7px;padding:0 12px 9px;flex:0 0 auto}#chatbar button{min-height:54px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;background:var(--surface);border:1px solid var(--line);border-radius:14px;color:var(--text);font-size:10px;font-weight:700;padding:6px 3px;line-height:1.15}#chatbar button svg{width:20px;height:20px;color:var(--text)}#chatbar button.danger{color:var(--muted);border-style:dashed}#chatbar button.danger svg{color:var(--muted)}
#body{flex:1;min-height:0;overflow-y:auto;padding:4px 12px 14px;-webkit-overflow-scrolling:touch;scroll-behavior:smooth;width:min(100%,860px);margin:0 auto}
.msg{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:12px 13px;margin-bottom:9px}.msg.user{background:var(--surface2);margin-left:22px}.msg:not(.user){margin-right:22px}.who{font-size:10px;letter-spacing:.11em;color:var(--muted);text-transform:uppercase;margin-bottom:6px}.txt{white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}.txt p{margin:0 0 10px}.txt p:last-child{margin-bottom:0}.photo{width:100%;max-width:420px;border-radius:14px;display:block;margin:6px 0}.time{font-size:10px;color:var(--muted);margin-top:7px;text-align:right}
.answer-copy{margin-top:9px;min-height:38px}.answer-source{display:none!important}
#sendrow{flex:0 0 auto;display:flex;gap:9px;padding:9px 12px calc(11px + env(safe-area-inset-bottom));background:var(--bg);border-top:1px solid var(--line);z-index:6;width:min(100%,860px);margin:0 auto}#sendinput{flex:1;min-width:0;min-height:58px;background:var(--surface);border:1px solid var(--line);border-radius:15px;color:var(--text);padding:12px 15px;font:16px -apple-system,'Segoe UI',Roboto,Arial,sans-serif;outline:none}#sendinput::placeholder{color:var(--muted)}#sendbtn{flex:0 0 58px;width:58px;height:58px;border:1px solid var(--accent);border-radius:16px;background:var(--accent);color:var(--accent-text);display:grid;place-items:center;padding:0}#sendbtn svg{width:23px;height:23px}
#memoryview,#servicesview,#filesview{overflow-y:auto;padding:16px 12px calc(18px + env(safe-area-inset-bottom));display:block}.memorycard,.panelcard{max-width:680px;margin:0 auto;background:var(--surface);border:1px solid var(--line);border-radius:19px;padding:17px}.memoryhead,.panelhead{display:flex;align-items:flex-start;gap:12px}.memoryicon,.panelicon{width:42px;height:42px;border:1px solid var(--line);border-radius:13px;background:var(--surface2);color:var(--text);display:grid;place-items:center;flex:0 0 auto}.memoryicon svg,.panelicon svg{width:23px;height:23px}.memorycard h2,.panelcard h2{font-size:19px;line-height:1.25;margin-bottom:5px}.memorycard p,.panelcard p{color:var(--muted);font-size:13px;line-height:1.45}.memorylabel{display:block;color:var(--text);font-size:13px;font-weight:700;margin-top:18px;margin-bottom:8px}#memoryinput{width:100%;min-height:190px;resize:vertical;background:var(--bg);border:1px solid var(--line);border-radius:15px;color:var(--text);padding:13px 15px;font:16px/1.5 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;outline:none}#memoryinput::placeholder{color:var(--muted)}.memoryactions{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-top:12px}.memoryactions button,.widebtn{min-height:52px;border-radius:14px;border:1px solid var(--line);background:var(--surface2);color:var(--text);font-weight:700;font-size:13px;display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:10px}.memoryactions button svg,.widebtn svg{width:18px;height:18px}#memorysave{background:var(--accent);color:var(--accent-text);border-color:var(--accent)}#memoryclear{color:var(--muted);border-style:dashed}#memorystatus{min-height:22px;margin-top:10px;font-size:13px;color:var(--muted)}
.servicelist,.filelist{display:grid;gap:9px;margin-top:17px}.serviceitem,.fileitem{display:flex;align-items:center;gap:11px;min-height:62px;padding:10px 11px;background:var(--surface2);border:1px solid var(--line);border-radius:13px;color:var(--text);text-decoration:none}.serviceicon,.fileicon{width:34px;height:34px;border:1px solid var(--line);border-radius:10px;display:grid;place-items:center;flex:0 0 auto}.serviceicon svg,.fileicon svg{width:19px;height:19px}.servicetext,.filemeta{min-width:0;flex:1}.servicetext strong,.filemeta strong{display:block;font-size:14px;line-height:1.3;overflow-wrap:anywhere}.servicetext span,.filemeta span{display:block;color:var(--muted);font-size:12px;margin-top:3px}.status{color:var(--muted);font-size:12px;white-space:nowrap}.fileitem:hover{border-color:var(--muted)}.panelactions{display:grid;gap:9px;margin-top:14px}.empty{padding:20px 8px;text-align:center;color:var(--muted);font-size:14px}.loading{padding:18px 4px;color:var(--muted);font-size:13px}
code{background:var(--surface2);border:1px solid var(--line);border-radius:8px;padding:1px 6px;font:12.5px ui-monospace,Menlo,Consolas,monospace;color:var(--text)}pre{background:var(--bg);border:1px solid var(--line);border-radius:13px;padding:12px;overflow-x:auto;font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;margin:8px 0;tab-size:4}.frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 3px}.frac .fn{border-bottom:1.5px solid var(--text);padding:0 5px}.frac .fd{padding:0 5px}.codebox{background:var(--bg);border:1px solid var(--line);border-radius:13px;margin:8px 0;overflow:hidden}.codebar{display:flex;justify-content:space-between;align-items:center;gap:8px;background:var(--surface2);padding:7px 9px;font-size:12px;color:var(--muted)}.codebar .copybtn{min-height:38px;padding:6px 9px}.copybtn{display:inline-flex;align-items:center;justify-content:center;gap:6px;background:var(--surface);color:var(--text);border:1px solid var(--line);border-radius:10px;cursor:pointer}.copybtn:active,.copybtn.done{background:var(--surface2);color:var(--muted)}.copyicon{width:16px;height:16px}
#modal{position:absolute;inset:0;background:rgba(0,0,0,.45);z-index:20;display:flex;align-items:center;justify-content:center;padding:18px}#modalbox{background:var(--surface2);border:1px solid var(--line);border-radius:19px;padding:19px;width:min(92vw,420px);box-shadow:0 12px 32px rgba(0,0,0,.22)}#modaltitle{font-weight:750;margin-bottom:12px;font-size:17px}#modalinput{width:100%;min-height:50px;background:var(--bg);border:1px solid var(--line);border-radius:13px;color:var(--text);padding:12px 14px;font-size:16px;outline:none}#modalbtns{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-top:13px}#modalbtns button{min-height:48px;background:var(--surface);border:1px solid var(--line);border-radius:13px;color:var(--text);font-size:14px;font-weight:700}#modalbtns #modalok{background:var(--accent);color:var(--accent-text);border-color:var(--accent)}
#toast{position:absolute;left:50%;bottom:92px;transform:translateX(-50%);background:var(--surface2);color:var(--text);padding:11px 16px;border-radius:13px;font-weight:650;font-size:13px;border:1px solid var(--line);display:none;z-index:30;max-width:90vw;text-align:center}
.logo,.navbtn,.tab,#switch,#chatbar button,#sendinput,#sendbtn,.memoryicon,.panelicon,#memoryinput,.memoryactions button,.widebtn,.serviceitem,.fileitem,pre,.codebox,.copybtn,#modalinput,#modalbtns button,#toast{border-radius:16px}.msg,.memorycard,.panelcard,#modalbox{border-radius:20px}
@media(max-width:699px){.brandtext{display:none}.nav{gap:4px}.navbtn{width:40px;min-width:40px;padding:0}.navbtn span{display:none}#appbar{padding-left:10px;padding-right:10px}.tabs,#chatbar,#body,#sendrow{padding-left:10px;padding-right:10px}#memoryview,#servicesview,#filesview{padding-left:10px;padding-right:10px}#chatbar button span{display:none}#chatbar button{min-height:48px}.msg.user{margin-left:14px}.msg:not(.user){margin-right:14px}}
@media(min-width:700px){#appbar{padding-left:20px;padding-right:20px}.tabs,#chatbar,#body,#sendrow{padding-left:20px;padding-right:20px}#memoryview,#servicesview,#filesview{padding-left:20px;padding-right:20px}.navbtn span{display:inline}.navbtn{min-width:52px}.brandtext{display:block}}
/* Colourful dark theme: saturated accents, calm black surfaces. */
html,body{background:var(--bg)}
body{background-image:radial-gradient(900px 420px at 12% -10%,rgba(96,165,250,.10),transparent 65%),radial-gradient(700px 380px at 100% 0%,rgba(167,139,250,.09),transparent 70%),radial-gradient(700px 400px at 50% 115%,rgba(52,211,153,.055),transparent 70%);background-attachment:fixed}
#appbar,#sendrow{background:rgba(8,9,12,.94);backdrop-filter:blur(16px)}
.logo{color:var(--violet);background:var(--violet-soft);border-color:rgba(167,139,250,.35)}
.navbtn{color:var(--nav,var(--muted));background:var(--nav-soft,var(--surface));border-color:var(--nav-line,var(--line));transition:transform .16s ease,background .16s ease,color .16s ease}
#chatsnav{--nav:#fb923c;--nav-text:#2b1303;--nav-soft:rgba(251,146,60,.16);--nav-line:rgba(251,146,60,.48)}
#servicesnav{--nav:#fbbf24;--nav-text:#2a1b02;--nav-soft:rgba(251,191,36,.16);--nav-line:rgba(251,191,36,.48)}
#filesnav{--nav:#f472b6;--nav-text:#2a0718;--nav-soft:rgba(244,114,182,.16);--nav-line:rgba(244,114,182,.48)}
#memorynav{--nav:#fb7185;--nav-text:#2b0710;--nav-soft:rgba(251,113,133,.16);--nav-line:rgba(251,113,133,.48)}
#langurenav{--nav:#facc15;--nav-text:#2a2002;--nav-soft:rgba(250,204,21,.16);--nav-line:rgba(250,204,21,.48)}
.navbtn.active{background:var(--nav);color:var(--nav-text);border-color:var(--nav)}
.navbtn:active,.tab:active,#chatbar button:active,.widebtn:active{transform:translateY(1px)}
.panelback{color:var(--blue);background:var(--blue-soft);border-color:rgba(96,165,250,.30)}
.tab.sel{background:var(--violet-soft);color:#ddd3ff;border-color:rgba(167,139,250,.55)}
#switch{color:var(--blue);background:var(--blue-soft);border-color:rgba(96,165,250,.30)}
#chatbar button{transition:transform .16s ease,filter .16s ease}
#chatbar button:nth-child(1){background:var(--green);color:var(--green-text);border-color:var(--green)}
#chatbar button:nth-child(2){background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow)}
#chatbar button:nth-child(3),#chatbar button.danger{background:var(--orange);color:var(--orange-text);border-color:var(--orange);border-style:solid}
#chatbar button:nth-child(4){background:var(--blue);color:var(--blue-text);border-color:var(--blue)}
#chatbar button svg{color:inherit}
#chatbar button.danger svg{color:var(--orange-text)}
#chatbar button:hover{filter:brightness(1.06)}
.msg{box-shadow:0 5px 16px rgba(0,0,0,.10)}
.msg.user{background:linear-gradient(135deg,rgba(96,165,250,.12),rgba(167,139,250,.06)),var(--surface2);border-color:rgba(96,165,250,.25)}
#sendinput,#memoryinput,#modalinput{background:#0d0f14;border-color:#343a47}
#sendinput:focus,#memoryinput:focus,#modalinput:focus{border-color:var(--violet);box-shadow:0 0 0 3px rgba(167,139,250,.10)}
#sendbtn{background:var(--violet);color:var(--violet-text);border-color:var(--violet)}
#sendbtn:hover{filter:brightness(1.07)}
.memorycard,.panelcard{box-shadow:0 12px 30px rgba(0,0,0,.16)}
#memoryview .memorycard{border-color:rgba(167,139,250,.28)}
#servicesview .panelcard{border-color:rgba(251,146,60,.25)}
#filesview .panelcard{border-color:rgba(52,211,153,.25)}
.memoryicon{color:var(--violet);background:var(--violet-soft);border-color:rgba(167,139,250,.32)}
#servicesview .panelicon{color:var(--orange);background:var(--orange-soft);border-color:rgba(251,146,60,.32)}
#filesview .panelicon{color:var(--green);background:var(--green-soft);border-color:rgba(52,211,153,.32)}
#memorysave{background:var(--green);color:var(--green-text);border-color:var(--green)}
#memoryclear{color:var(--orange);background:var(--orange-soft);border-color:rgba(251,146,60,.38);border-style:dashed}
.widebtn{background:var(--blue);color:var(--blue-text);border-color:var(--blue)}
#downloadall{background:var(--green);color:var(--green-text);border-color:var(--green)}
#opensite{background:var(--violet);color:var(--violet-text);border-color:var(--violet)}
.serviceicon{color:var(--orange);background:var(--orange-soft);border-color:rgba(251,146,60,.28)}
.fileicon{color:var(--green);background:var(--green-soft);border-color:rgba(52,211,153,.28)}
.serviceitem:hover,.fileitem:hover{border-color:rgba(96,165,250,.45)}
.copybtn{color:var(--blue);background:var(--blue-soft);border-color:rgba(96,165,250,.30)}
.copybtn:active,.copybtn.done{color:var(--green-text);background:var(--green);border-color:var(--green)}
#modalbtns #modalok{background:var(--blue);color:var(--blue-text);border-color:var(--blue)}
#toast{background:#1b1d26;border-color:rgba(167,139,250,.35)}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}}
/* Compact translucent mini-app controls: labels stay visible on small screens. */
/* The island is the only header surface: no nested black container. */
#appbar{width:100%;max-width:860px;margin:0 auto;padding:calc(8px + env(safe-area-inset-top)) 10px 7px;background:transparent;border:0;border-radius:0;box-shadow:none;backdrop-filter:none;-webkit-backdrop-filter:none}
#sendrow{background:rgba(8,9,12,.62);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px)}
.brand.dynamic-island{position:relative;width:max-content;max-width:100%;min-height:48px;padding:5px 18px 5px 6px;gap:10px;border:1px solid rgba(196,181,253,.24);border-radius:999px;background:linear-gradient(135deg,rgba(35,31,48,.94),rgba(15,17,24,.90));box-shadow:0 8px 24px rgba(0,0,0,.26),0 0 26px rgba(167,139,250,.075),inset 0 1px 0 rgba(255,255,255,.06);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px)}
.brand.dynamic-island::before{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;background:linear-gradient(180deg,rgba(255,255,255,.035),transparent 58%)}
.dynamic-island .logo{width:36px;height:36px;border:1px solid rgba(167,139,250,.18);border-radius:12px;background:linear-gradient(145deg,rgba(167,139,250,.17),rgba(167,139,250,.055));color:#b9a3fb;box-shadow:inset 0 1px 0 rgba(255,255,255,.055)}
.dynamic-island .logo svg{width:27px;height:27px;filter:drop-shadow(0 0 5px rgba(167,139,250,.16))}
.dynamic-island .brandtext h1{font-size:13px;font-weight:750;letter-spacing:.12em;color:#f3efff}
.dynamic-island .brandtext span{font-size:10px;margin-top:1px;letter-spacing:.02em}
.brandtext{display:block}
.navbtn span{display:inline}
#chatbar button span{display:block}
.navbtn,.tab,#switch,#chatbar button,#sendinput,#sendbtn,.panelback,.memoryactions button,.widebtn,.copybtn,#modalinput,#modalbtns button,#memoryinput{border-radius:14px}
#sendinput,#memoryinput,#modalinput{background:rgba(13,15,20,.72)}
#sendbtn{flex:0 0 auto;width:auto;min-width:58px;height:58px;padding:0 16px;display:inline-flex;align-items:center;justify-content:center;gap:6px;border-radius:999px}
#sendbtn span{display:inline;font-size:12px;font-weight:750}
@media(max-width:699px){
  #appbar{flex-wrap:wrap;gap:8px;margin:0 auto;padding:calc(8px + env(safe-area-inset-top)) 10px 7px;border-radius:0}
  .brand.dynamic-island{width:max-content;max-width:100%;margin:0 auto}
  .dynamic-island .brandtext span{display:none}
  .nav{width:100%;overflow-x:auto;justify-content:flex-start;scrollbar-width:none;padding-bottom:2px}
  .nav::-webkit-scrollbar{display:none}
  .navbtn{width:auto;min-width:44px;padding:0 10px;min-height:40px}
  .navbtn span{display:inline;font-size:10px}
  #chatbar{gap:6px}
  #chatbar button{min-height:54px;padding:6px 2px;font-size:9px;border-radius:999px}
  #chatbar button span{display:block;line-height:1.1}
  #sendrow{gap:7px;padding-left:10px;padding-right:10px}
  #sendinput{min-height:54px;padding:11px 14px;border-radius:999px}
  #sendbtn{min-width:54px;height:54px;padding:0 12px}
  #sendbtn span{font-size:11px}
}
/* Conversation bubbles: requests and ARMANI answers have different identities. */
#body{padding-top:12px;padding-bottom:18px}
#body .msg{
  width:fit-content;max-width:86%;margin:0 0 14px;padding:11px 14px 12px;
  border-radius:22px;box-shadow:0 8px 24px rgba(0,0,0,.16);
}
#body .msg.user{
  max-width:82%;margin-left:auto;margin-right:0;
  background:linear-gradient(135deg,rgba(167,139,250,.30),rgba(96,165,250,.16)),rgba(25,28,36,.86);
  border:1px solid rgba(167,139,250,.52);border-bottom-right-radius:7px;
}
#body .msg.assistant{
  max-width:90%;margin-left:0;margin-right:auto;
  background:linear-gradient(135deg,rgba(52,211,153,.075),rgba(18,20,26,.84));
  border:1px solid rgba(167,139,250,.25);border-bottom-left-radius:7px;
}
#body .msghead{display:flex;align-items:center;gap:7px;min-height:26px;margin-bottom:7px}
#body .msghead .who{margin:0;font-size:10px;font-weight:800;letter-spacing:.09em}
#body .msg.user .msghead{justify-content:flex-end}
#body .msg.user .msghead .who{color:#e9e2ff}
#body .msg.assistant .msghead .who{color:var(--accent2)}
#body .msghead .time{margin:0 0 0 auto;font-size:10px;line-height:1;white-space:nowrap}
#body .msg.user .msghead .time{margin-left:8px;margin-right:0}
#body .msg-avatar{
  width:28px;height:28px;display:grid;place-items:center;flex:0 0 auto;
  background:transparent;color:var(--violet);box-shadow:none;
}
#body .msg-avatar svg{width:100%;height:auto}
#body .msg .txt{min-width:0}
#body .msg.user .txt{color:#fff;font-weight:550}
#body .msg.assistant .txt{color:var(--text);line-height:1.62}
#body .msg.empty-state{
  width:100%;max-width:none;margin:8px auto 14px;padding:18px 14px;text-align:center;
  background:rgba(18,20,26,.32);border:1px dashed rgba(255,255,255,.14);
  border-radius:18px;box-shadow:none;color:var(--muted);
}
#body .msg.empty-state .txt{color:var(--muted)}
@media(max-width:699px){
  #body{padding-left:10px;padding-right:10px}
  #body .msg{max-width:92%;padding:10px 12px 11px;border-radius:20px}
  #body .msg.user{max-width:88%}
  #body .msg.assistant{max-width:94%}
  #body .msghead{gap:6px}
  #body .msg-avatar{width:24px;height:24px}
}
/* Larger touch targets, heavier type and translucent colour controls. */
body{font-weight:600}
button,input,textarea{font-weight:700}
.brandtext h1{font-size:15px;font-weight:800}
.brandtext span{font-size:11px;font-weight:600}
.navbtn{min-height:44px;padding:0 12px;font-size:11px;font-weight:750;border-radius:14px}
.navbtn svg{width:18px;height:18px}
.tab{min-height:38px;padding:0 12px;font-size:12px;font-weight:700;border-radius:12px}
#switch{min-height:40px;padding:8px 12px;font-size:12px;border-radius:12px}
#hint{font-size:12px;font-weight:600}
#chatbar button{min-height:54px;padding:6px 2px;gap:3px;font-size:10px;font-weight:750;border-radius:16px}
#chatbar button svg{width:20px;height:20px;color:inherit}
#chatbar button.danger svg{color:inherit}
#sendinput{min-height:60px;font-weight:600}
#sendbtn{min-width:62px;height:60px;padding:0 16px;font-weight:800}
#sendbtn span{font-size:13px}
.copybtn,.answer-copy{min-height:44px;font-size:12px;font-weight:750}
#body .msghead .who,#body .msghead .time{font-size:11px}
#body .msg.user .txt{font-weight:650}
#body .msg.assistant .txt{font-weight:600}
/* Keep colour, but let the dark surface show through the buttons. */
.navbtn.active{background:var(--nav-soft,rgba(167,139,250,.14));color:var(--nav,var(--accent2));border-color:var(--nav-line,rgba(167,139,250,.35))}
#chatbar button:nth-child(1){background:rgba(34,211,238,.16);color:#22d3ee;border-color:rgba(34,211,238,.48)}
#chatbar button:nth-child(2){background:rgba(167,139,250,.16);color:#a78bfa;border-color:rgba(167,139,250,.48)}
#chatbar button:nth-child(3),#chatbar button.danger{background:rgba(96,165,250,.14);color:#60a5fa;border-color:rgba(96,165,250,.45)}
#chatbar button:nth-child(4){background:rgba(45,212,191,.16);color:#2dd4bf;border-color:rgba(45,212,191,.48)}
#sendbtn{background:rgba(167,139,250,.20);color:#ddd3ff;border-color:rgba(167,139,250,.62)}
.widebtn{background:rgba(96,165,250,.16);color:var(--blue);border-color:rgba(96,165,250,.45)}
#memorysave{background:rgba(52,211,153,.18);color:var(--green);border-color:rgba(52,211,153,.50)}
#downloadall{background:rgba(52,211,153,.18);color:var(--green);border-color:rgba(52,211,153,.50)}
#opensite{background:rgba(167,139,250,.18);color:var(--violet);border-color:rgba(167,139,250,.50)}
#modalbtns #modalok{background:rgba(96,165,250,.18);color:var(--blue);border-color:rgba(96,165,250,.50)}
@media(max-width:699px){
  .navbtn{min-height:44px;padding:0 10px;font-size:11px;border-radius:14px}
  .tab{min-height:38px;padding:0 12px;font-size:12px;border-radius:12px}
  #chatbar button{min-height:54px;padding:6px 2px;font-size:10px;border-radius:16px}
  #sendinput{min-height:60px}
  #sendbtn{min-width:60px;height:60px;padding:0 13px}
  #sendbtn span{font-size:12px}
}
/* Quiet minimal control system: neutral surfaces, color as accent. */
.nav{
  width:auto;max-width:100%;gap:2px;padding:3px;
  background:rgba(18,20,26,.42);border:1px solid rgba(255,255,255,.055);
  border-radius:12px;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;
}
.nav::-webkit-scrollbar{display:none}
.navbtn{
  min-width:0;min-height:38px;padding:0 9px;gap:5px;flex:0 0 auto;
  border:1px solid transparent;border-radius:9px;background:var(--nav-soft,rgba(167,139,250,.10));
  color:var(--nav,var(--muted));font-size:11px;font-weight:700;white-space:nowrap;
}
.navbtn svg{width:17px;height:17px}
.navbtn.active{
  background:var(--nav-soft,rgba(167,139,250,.14));color:var(--nav,var(--accent2));
  border:1px solid var(--nav-line,rgba(167,139,250,.35));box-shadow:inset 0 1px 0 rgba(255,255,255,.06);
}
#chatsnav{--nav-soft:rgba(251,146,60,.10);--nav-line:rgba(251,146,60,.30)}
#servicesnav{--nav-soft:rgba(251,191,36,.09);--nav-line:rgba(251,191,36,.28)}
#filesnav{--nav-soft:rgba(244,114,182,.09);--nav-line:rgba(244,114,182,.28)}
#memorynav{--nav-soft:rgba(251,113,133,.09);--nav-line:rgba(251,113,133,.28)}
#langurenav{--nav-soft:rgba(250,204,21,.09);--nav-line:rgba(250,204,21,.28)}
.tabs{gap:3px;padding:5px 12px 3px}
.tab{
  min-height:32px;padding:0 10px;border:0;border-radius:7px;
  background:transparent;color:var(--muted);font-size:12px;font-weight:600;
}
.tab:hover{background:transparent;color:var(--text)}
.tab.sel{
  background:transparent;color:#e9e2ff;border:0;
  box-shadow:inset 0 -1px 0 rgba(167,139,250,.65);
}
#switch{min-height:38px;padding:7px 12px;border-radius:10px;font-size:12px}
#hint{font-size:11px;padding:0 12px 5px;opacity:.72}
#chatbar{
  grid-template-columns:repeat(4,minmax(0,1fr));gap:2px;margin:0 12px 6px;padding:4px;
  background:rgba(96,165,250,.035);border:1px solid rgba(96,165,250,.10);border-radius:14px;
}
#chatbar button{
  min-height:46px;padding:5px 2px;gap:2px;border:0;border-radius:10px;
  background:transparent;color:var(--text);font-size:10px;font-weight:650;line-height:1.1;
}
#chatbar button svg{width:18px;height:18px}
#chatbar button span{font-size:10px;line-height:1.1}
#chatbar button:nth-child(1){background:rgba(34,211,238,.10);color:#67e8f9;border:0}
#chatbar button:nth-child(2){background:rgba(167,139,250,.10);color:#c4b5fd;border:0}
#chatbar button:nth-child(3),#chatbar button.danger{background:rgba(96,165,250,.09);color:#93c5fd;border:0}
#chatbar button:nth-child(4){background:rgba(45,212,191,.10);color:#5eead4;border:0}
#chatbar button:hover{background:rgba(255,255,255,.035)}
#sendinput{min-height:50px;padding:9px 14px;border-radius:12px;background:rgba(13,15,20,.58);border-color:rgba(255,255,255,.10)}
#sendbtn{min-width:58px;height:50px;padding:0 14px;border-radius:12px;font-size:12px;background:rgba(167,139,250,.18);border-color:rgba(167,139,250,.42)}
#sendbtn svg{width:20px;height:20px}
@media(max-width:699px){
  .nav{width:max-content;max-width:100%;margin:0 auto;padding:3px;gap:1px}
  .navbtn{min-height:38px;padding:0 6px;gap:4px;font-size:10px;border-radius:9px}
  .navbtn svg{width:16px;height:16px}
  .tabs{padding-left:10px;padding-right:10px}
  .tab{min-height:32px;padding:0 9px;font-size:12px}
  #hint{padding-left:10px;padding-right:10px}
  #chatbar{margin-left:10px;margin-right:10px;margin-bottom:6px;padding:4px}
  #chatbar button{min-height:46px;padding:5px 2px;border-radius:10px}
  #chatbar button span{font-size:10px}
  #sendinput{min-height:50px;padding:9px 14px;border-radius:12px}
  #sendbtn{min-width:54px;height:50px;padding:0 12px;border-radius:12px}
  #sendbtn span{font-size:11px}
}
/* Scroll-aware navigation: smooth collapse, permanent Dynamic Island brand. */
#body{overflow-anchor:none}
#appbar{transition:gap .50s cubic-bezier(.4,0,.2,1)}
.nav{max-height:80px;overflow-x:auto;overflow-y:hidden;opacity:1;transform:translateY(0);transition:max-height .50s cubic-bezier(.4,0,.2,1),opacity .34s cubic-bezier(.4,0,.2,1),transform .50s cubic-bezier(.4,0,.2,1),padding-bottom .50s cubic-bezier(.4,0,.2,1)}
#appbar.header-collapsed{gap:0}
#appbar.header-collapsed .nav{max-height:0;opacity:0;transform:translateY(-10px);padding-bottom:0;pointer-events:none}
#appbar.header-collapsed .brand{margin:0 auto}
#chatcontrols{display:grid;grid-template-rows:1fr;flex:0 0 auto;min-height:0;opacity:1;transform:translateY(0);transition:grid-template-rows .55s cubic-bezier(.4,0,.2,1),opacity .36s cubic-bezier(.4,0,.2,1),transform .55s cubic-bezier(.4,0,.2,1)}
.chatcontrols-inner{min-height:0;overflow:hidden}
#appbar.header-collapsed ~ #chatview #chatcontrols{grid-template-rows:0fr;opacity:0;transform:translateY(-12px);pointer-events:none}
</style></head><body>
<div id="appbar">
  <div class="brand dynamic-island"><div class="logo">__ARMANI_LOGO__</div><div class="brandtext"><h1>ARMANI AI</h1><span>__H_mini.private_chats__</span></div></div>
  <nav class="nav" aria-label="__H_mini.sections__">
    <button id="chatsnav" data-section="chats" class="navbtn active" onclick="showSection('chats')" aria-label="__H_nav.chats__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v11H8l-4 3V5z"/><path d="M8 9h8M8 12h5"/></svg><span>__H_nav.chats__</span></button>
    <button id="servicesnav" data-section="services" class="navbtn" onclick="showSection('services')" aria-label="__H_nav.services__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.5 14.5 14.5 9M7 17l-1 1a3.5 3.5 0 0 1-5-5l4-4a3.5 3.5 0 0 1 5 0M17 7l1-1a3.5 3.5 0 0 1 5 5l-4 4a3.5 3.5 0 0 1-5 0" transform="translate(-1 -1) scale(.92)"/></svg><span>__H_nav.services__</span></button>
    <button id="filesnav" data-section="files" class="navbtn" onclick="showSection('files')" aria-label="__H_nav.files__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7h6l2 2h10v11H3z"/><path d="M3 7V5h6l2 2M8 13h8M8 16h5"/></svg><span>__H_nav.files__</span></button>
    <button id="memorynav" data-section="memory" class="navbtn" onclick="showSection('memory')" aria-label="__H_nav.memory__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4a3 3 0 0 0-3 3v1a3 3 0 0 0-1 5.8V16a3 3 0 0 0 3 3h1V4H9zM15 4a3 3 0 0 1 3 3v1a3 3 0 0 1 1 5.8V16a3 3 0 0 1-3 3h-1V4h0z"/><path d="M9 9h6M9 14h6"/></svg><span>__H_nav.memory__</span></button>
    <button id="langurenav" class="navbtn" onclick="openLanguage()" aria-label="__H_language.mini_title__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/></svg><span>__H_nav.language__</span></button>
  </nav>
</div>
<section id="chatview">
  <div id="chatcontrols"><div class="chatcontrols-inner">
  <div class="tabs" id="tabs">__TABS__</div>
  <div id="switchrow"><button id="switch" onclick="makeCurrent()"></button></div>
  <div id="hint">__H_chat.choose__</div>
  <div id="chatbar">
    <button type="button" onclick="newChat()" aria-label="__H_chat.new__" title="__H_chat.new__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg><span>__H_chat.new__</span></button>
    <button type="button" onclick="renStart()" aria-label="__H_chat.edit__" title="__H_chat.edit__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16v4zM13 7l4 4"/></svg><span>__H_chat.edit__</span></button>
    <button type="button" class="danger" onclick="delChat()" aria-label="__H_chat.delete__" title="__H_chat.delete__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5"/></svg><span>__H_chat.delete__</span></button>
    <button type="button" onclick="shareChat()" aria-label="__H_chat.share__" title="__H_chat.share__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="18" cy="5" r="2.5"/><circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="19" r="2.5"/><path d="m8.2 10.8 7.6-4.5M8.2 13.2l7.6 4.5"/></svg><span>__H_chat.share__</span></button>
  </div>
  </div></div>
  <div id="body">__BODY__</div>
  <div id="sendrow"><input id="sendinput" placeholder="__H_chat.message__" maxlength="2000" aria-label="__H_chat.message__"><button id="sendbtn" onclick="sendMsg()" aria-label="__H_chat.send__"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m4 4 17 8-17 8 3-8-3-8zM7 12h14"/></svg><span>__H_chat.send__</span></button></div>
</section>
<section id="memoryview" hidden>
  <button type="button" class="panelback" onclick="showSection('chats')" aria-label="__H_nav.back_chats__">__BACK_SVG__<span>__H_nav.back_chats__</span></button>
  <div class="memorycard">
    <div class="memoryhead"><div class="memoryicon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4a3 3 0 0 0-3 3v1a3 3 0 0 0-1 5.8V16a3 3 0 0 0 3 3h1V4H9zM15 4a3 3 0 0 1 3 3v1a3 3 0 0 1 1 5.8V16a3 3 0 0 1-3 3h-1V4h0z"/><path d="M9 9h6M9 14h6"/></svg></div><div><h2>__H_memory.title__</h2><p>__H_memory.description__</p></div></div>
    <label class="memorylabel" for="memoryinput">__H_memory.label__</label>
    <textarea id="memoryinput" maxlength="2000" placeholder="__H_memory.placeholder__"></textarea>
    <div class="memoryactions"><button id="memorysave" onclick="saveMemory()"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 4h12l2 2v14H5V4zM8 4v6h8V4M8 20v-6h8v6"/></svg>__H_common.save__</button><button id="memoryclear" onclick="clearMemory()"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>__H_common.clear__</button></div>
    <div id="memorystatus" role="status" aria-live="polite"></div>
  </div>
</section>
<section id="servicesview" hidden>
  <button type="button" class="panelback" onclick="showSection('chats')" aria-label="__H_nav.back_chats__">__BACK_SVG__<span>__H_nav.back_chats__</span></button>
  <div class="panelcard">
    <div class="panelhead"><div class="panelicon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.5 14.5 14.5 9M7 17l-1 1a3.5 3.5 0 0 1-5-5l4-4a3.5 3.5 0 0 1 5 0M17 7l1-1a3.5 3.5 0 0 1 5 5l-4 4a3.5 3.5 0 0 1-5 0" transform="translate(-1 -1) scale(.92)"/></svg></div><div><h2>__H_mini.services_title__</h2><p>__H_mini.services_note__</p></div></div>
    <div id="serviceslist" class="servicelist"><div class="loading">__H_common.loading__</div></div>
    <div class="panelactions"><button class="widebtn" onclick="manageServices()"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v11H8l-4 3V5z"/><path d="M8 9h8M8 12h5"/></svg><span>__H_mini.manage_bot__</span></button></div>
  </div>
</section>
<section id="filesview" hidden>
  <button type="button" class="panelback" onclick="showSection('chats')" aria-label="__H_nav.back_chats__">__BACK_SVG__<span>__H_nav.back_chats__</span></button>
  <div class="panelcard">
    <div class="panelhead"><div class="panelicon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7h6l2 2h10v11H3z"/><path d="M3 7V5h6l2 2M8 13h8M8 16h5"/></svg></div><div><h2>__H_mini.files_title__</h2><p>__H_mini.files_note__</p></div></div>
    <div id="fileslist" class="filelist"><div class="loading">__H_common.loading__</div></div>
    <div id="fileactions" class="panelactions" hidden><a class="widebtn" id="downloadall" href="#" download><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 20h16"/></svg><span>__H_mini.download_all__</span></a><a class="widebtn" id="opensite" href="#" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/></svg><span>__H_mini.open_site__</span></a></div>
  </div>
</section>
<div id="modal" style="display:none">
  <div id="modalbox">
    <div id="modaltitle">__H_chat.rename_title__</div>
    <input id="modalinput" maxlength="60" aria-label="__H_chat.rename_title__">
    <div id="modalbtns"><button onclick="modalClose()">__H_common.cancel__</button><button id="modalok" onclick="renSave()">__H_common.save__</button></div>
  </div>
</div>
<div id="toast" role="status" aria-live="polite"></div>
<script>
const I18N=__I18N__;
const tr=(key,vars={})=>{let s=I18N[key]||key;for(const [k,v] of Object.entries(vars))s=s.split('{'+k+'}').join(v);return s};
__COPY_JS__
const TOKEN="__TOKEN__";function openLanguage(){location.href='/chats/'+TOKEN+'/language'}let viewId=__VIEW__,curIdNow=__CUR__,lastId=__LASTID__;
let currentSection='chats',memoryLoaded=false,memorySaving=false;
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
const _scrollBody=document.getElementById('body');
const _appbar=document.getElementById('appbar');
let _lastBodyScroll=_scrollBody?_scrollBody.scrollTop:0;
function _setHeaderCollapsed(collapsed){
  if(_appbar)_appbar.classList.toggle('header-collapsed',collapsed);
}
if(_scrollBody){
  _scrollBody.addEventListener('scroll',()=>{
    const top=_scrollBody.scrollTop;
    const delta=top-_lastBodyScroll;
    _lastBodyScroll=top;
    if(top<=0){_setHeaderCollapsed(false);return}
    if(Math.abs(delta)<8)return;
    if(delta>0&&top>64)_setHeaderCollapsed(true);
    else if(delta<0)_setHeaderCollapsed(false);
  },{passive:true});
}
function toast(t){const el=document.getElementById('toast');el.textContent=t;el.style.display='block';setTimeout(()=>el.style.display='none',1800)}
function showSection(name){
  currentSection=name;
  _setHeaderCollapsed(false);
  for(const section of ['chats','memory','services','files']){
    const view=document.getElementById(section+'view');
    if(view)view.hidden=section!==name;
    const nav=document.getElementById(section+'nav');
    if(nav)nav.classList.toggle('active',section===name);
  }
  if(name==='memory'&&!memoryLoaded)loadMemory();
  if(name==='services')loadServices();
  if(name==='files')loadFiles();
  if(name==='chats')setTimeout(fit,0);
}
function _panelIcon(kind){
  const paths={
    link:'<path d="M9.5 14.5 14.5 9M7 17l-1 1a3.5 3.5 0 0 1-5-5l4-4a3.5 3.5 0 0 1 5 0M17 7l1-1a3.5 3.5 0 0 1 5 5l-4 4a3.5 3.5 0 0 1-5 0"/>',
    file:'<path d="M3 7h6l2 2h10v11H3z"/><path d="M3 7V5h6l2 2M8 13h8M8 16h5"/>'
  };
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[kind]||paths.file}</svg>`;
}
async function loadServices(){
  const box=document.getElementById('serviceslist');if(!box)return;
  box.innerHTML=`<div class="loading">${tr('common.loading')}</div>`;
  try{
    const r=await fetch('/chats/'+TOKEN+'/services',{cache:'no-store'});
    const d=await r.json().catch(()=>({}));
    if(!r.ok)throw new Error(d.error||tr('chat.load_error'));
    box.replaceChildren();
    (d.services||[]).forEach(item=>{
      const row=document.createElement('div');row.className='serviceitem';
      row.innerHTML=`<div class="serviceicon">${_panelIcon('link')}</div><div class="servicetext"><strong></strong><span></span></div><div class="status"></div>`;
      row.querySelector('strong').textContent=item.title;
      row.querySelector('.servicetext span').textContent=tr(item.linked?'services.linked_status':'services.unlinked_status');
      row.querySelector('.status').textContent=item.linked?'✓':'—';
      box.appendChild(row);
    });
    if(!(d.services||[]).length)box.innerHTML=`<div class="empty">${tr('mini.services_note')}</div>`;
  }catch(e){box.innerHTML=`<div class="empty">${tr('chat.load_error')}</div>`}
}
function manageServices(){
  try{
    if(window.Telegram&&Telegram.WebApp&&Telegram.WebApp.sendData){
      Telegram.WebApp.sendData('services');toast(tr('mini.manage_bot'));
    }else toast(tr('mini.services_note'));
  }catch(e){toast(tr('mini.services_note'))}
}
async function loadFiles(){
  const box=document.getElementById('fileslist');if(!box)return;
  box.innerHTML=`<div class="loading">${tr('common.loading')}</div>`;
  document.getElementById('fileactions').hidden=true;
  try{
    const r=await fetch('/chats/'+TOKEN+'/files',{cache:'no-store'});
    const d=await r.json().catch(()=>({}));
    if(!r.ok)throw new Error(d.error||tr('chat.load_error'));
    box.replaceChildren();
    (d.files||[]).forEach(item=>{
      const a=document.createElement('a');a.className='fileitem';a.href=item.url;a.download=item.name;
      a.innerHTML=`<div class="fileicon">${_panelIcon('file')}</div><div class="filemeta"><strong></strong><span></span></div>`;
      a.querySelector('strong').textContent=item.name;
      a.querySelector('span').textContent=tr('mini.file_size',{size:Math.max(1,Math.round(item.size/1024))});
      box.appendChild(a);
    });
    if(!(d.files||[]).length)box.innerHTML=`<div class="empty">${tr('mini.empty_files')}</div>`;
    else{
      document.getElementById('fileactions').hidden=false;
      document.getElementById('downloadall').href='/chats/'+TOKEN+'/files.zip';
      if(d.site_url)document.getElementById('opensite').href=d.site_url;
      else document.getElementById('opensite').hidden=true;
    }
  }catch(e){box.innerHTML=`<div class="empty">${tr('chat.load_error')}</div>`}
}
async function loadMemory(){
  const status=document.getElementById('memorystatus');status.textContent=tr('common.loading');
  try{
    const r=await fetch('/chats/'+TOKEN+'/memory',{cache:'no-store'});
    const d=await r.json().catch(()=>({}));
    if(!r.ok)throw new Error(d.error||tr('chat.load_error'));
    document.getElementById('memoryinput').value=d.memory||'';
    memoryLoaded=true;status.textContent=tr('memory.loaded');
  }catch(e){status.textContent=tr('memory.load_error')}
}
async function writeMemory(value,successText){
  if(memorySaving)return;
  memorySaving=true;
  const save=document.getElementById('memorysave'),clear=document.getElementById('memoryclear'),status=document.getElementById('memorystatus');
  save.disabled=true;clear.disabled=true;status.textContent=tr('memory.saving');
  try{
    const r=await fetch('/chats/'+TOKEN+'/memory',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({memory:value})});
    const d=await r.json().catch(()=>({}));
    if(!r.ok)throw new Error(d.error||tr('memory.save_error'));
    document.getElementById('memoryinput').value=d.memory||'';
    memoryLoaded=true;status.textContent=successText;
  }catch(e){status.textContent=e.message||tr('memory.save_error')}
  finally{memorySaving=false;save.disabled=false;clear.disabled=false}
}
function saveMemory(){writeMemory(document.getElementById('memoryinput').value.trim(),tr('memory.saved'))}
function clearMemory(){
  const value=document.getElementById('memoryinput').value.trim();if(!value){writeMemory('',tr('memory.cleared'));return}
  const done=()=>writeMemory('',tr('memory.cleared'));
  try{if(window.Telegram&&window.Telegram.WebApp)Telegram.WebApp.showConfirm(tr('memory.clear_confirm'),ok=>{if(ok)done()});else if(confirm(tr('memory.clear_confirm')))done()}catch(e){if(confirm(tr('memory.clear_confirm')))done()}
}
async function openChat(el){
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('sel'));
  el.classList.add('sel');viewId=+el.dataset.id;
  const r=await fetch('/chats/'+TOKEN+'/messages?chat_id='+viewId);
  if(!r.ok){toast(tr('chat.load_error'));return}
  const d=await r.json();
  document.getElementById('body').innerHTML=d.html;
  lastId=Math.max(0,+d.last_id||0);
  document.getElementById('body').scrollTop=document.getElementById('body').scrollHeight;
  document.getElementById('switchrow').style.display='block';
  paintSwitch();
}
function paintSwitch(){
  const b=document.getElementById('switch');
  if(viewId===curIdNow){b.textContent=tr('chat.current');b.disabled=true}
  else{b.textContent=tr('chat.make_current');b.disabled=false}
}
async function makeCurrent(){
  if(viewId==null)return;
  const r=await fetch('/chats/'+TOKEN+'/switch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chat_id:viewId})});
  if(!r.ok){toast(tr('common.error'));return}
  const d=await r.json();curIdNow=viewId;toast(tr('mini.bot_now',{title:d.title}));
  paintSwitch();
}
async function sendMsg(){
  if(viewId==null){toast(tr('chat.select_first'));return}
  const inp=document.getElementById('sendinput');
  const text=inp.value.trim();if(!text)return;
  inp.value='';inp.disabled=true;
  const body=document.getElementById('body');
  const now=new Date().toTimeString().slice(0,5);
  body.insertAdjacentHTML('beforeend',`<div class='msg user'><div class='msghead'><span class='who'>${tr('chat.user')}</span><span class='time'>${now}</span></div><div class='txt'></div></div>`);
  body.lastElementChild.querySelector('.txt').textContent=text;
  const wantsImg=/нарисуй|сгенерируй|картинк|draw|generate|image|画|生成|图片/i.test(text);
  const pend=document.createElement('div');pend.className='msg assistant';
  pend.innerHTML=`<div class='msghead'><span class='msg-avatar' aria-hidden='true'>__ARMANI_LOGO__</span><span class='who'>ARMANI AI</span></div><div class='txt'>${wantsImg?tr('chat.drawing'):tr('chat.thinking')}</div>`;
  body.appendChild(pend);body.scrollTop=body.scrollHeight;
  let d;
  try{
    const r=await fetch('/chats/'+TOKEN+'/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chat_id:viewId,text})});
    d=await r.json();
    if(!r.ok||d.error){pend.querySelector('.txt').textContent=d.error||tr('mini.send_failed');}
    else{
      pend.outerHTML=d.answer_html;
      // Sending does not implicitly make the viewed chat current.
      if(d.current!=null)curIdNow=+d.current;
      paintSwitch();
      const sel=document.querySelector('.tab.sel');
      if(sel&&d.title)sel.textContent=d.title;
    }
  }catch(e){pend.querySelector('.txt').textContent=tr('chat.network_error');}
  if(d&&d.ids){lastId=Math.max(lastId,d.ids.assistant||0)}
  inp.disabled=false;inp.focus();
  body.scrollTop=body.scrollHeight;
}
document.getElementById('sendinput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();sendMsg()}});
let renId=null;
function modalOpen(title,val){document.getElementById('modaltitle').textContent=title;const i=document.getElementById('modalinput');i.value=val||'';document.getElementById('modal').style.display='flex';setTimeout(()=>i.focus(),50)}
function modalClose(){document.getElementById('modal').style.display='none'}
document.addEventListener('keydown',e=>{if(e.key==='Escape')modalClose()});
async function post(path,payload){
  const r=await fetch('/chats/'+TOKEN+'/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  const d=await r.json().catch(()=>({}));
  if(!r.ok){toast(d.error||tr('common.error'));return null}
  return d;
}
async function newChat(){
  const d=await post('new',{});
  if(!d)return;
  toast(tr('chat.created',{title:d.title}));
  const tabs=document.getElementById('tabs');
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('sel'));
  const tab=document.createElement('button');tab.type='button';tab.className='tab sel';tab.dataset.id=d.id;tab.textContent=d.title;tab.onclick=()=>openChat(tab);tabs.appendChild(tab);
  viewId=d.id;curIdNow=d.id;
  document.getElementById('body').innerHTML=`<div class='msg empty-state'><div class='txt'>${tr('chat.empty')}</div></div>`;
  paintSwitch();
}
function renStart(){if(viewId==null)return;const sel=document.querySelector('.tab.sel');modalOpen(tr('chat.rename_title'),sel?sel.textContent.replace(/^•\\s*/,''):'');}
async function renSave(){
  const t=document.getElementById('modalinput').value.trim();
  if(!t){modalClose();return}
  const d=await post('rename',{chat_id:viewId,title:t});
  if(d){const sel=document.querySelector('.tab.sel');if(sel)sel.textContent=t;toast(tr('chat.renamed'))}
  modalClose();
}
async function delChat(){
  if(viewId==null)return;
  const ok=window.Telegram&&window.Telegram.WebApp?await new Promise(res=>window.Telegram.WebApp.showConfirm(tr('chat.delete_confirm'),res)):confirm(tr('chat.delete_confirm'));
  if(!ok)return;
  const d=await post('delete',{chat_id:viewId});
  if(!d)return;
  toast(tr('chat.deleted'));
  document.querySelectorAll('.tab').forEach(t=>{if(+t.dataset.id===viewId)t.remove()});
  const first=document.querySelector('.tab');
  if(first){openChat(first)}else{location.reload()}
}
async function shareChat(){
  const d=await post('share',{chat_id:viewId});
  if(!d||!d.link){toast(tr('chat.share_unavailable'));return}
  try{navigator.clipboard.writeText(d.link);toast(tr('chat.share_copied'))}catch(e){toast(d.link)}
}
setInterval(async()=>{
  if(document.visibilityState!=="visible"||viewId==null||currentSection!=='chats')return;
  try{
    const r=await fetch('/chats/'+TOKEN+'/poll?chat_id='+viewId+'&view='+viewId+'&after='+lastId);
    if(!r.ok)return;
    const d=await r.json();
    const tb=document.getElementById('tabs');
    if(tb.innerHTML!==d.tabs)tb.innerHTML=d.tabs;
    if(d.cur!==curIdNow){curIdNow=d.cur;paintSwitch()}
    if(d.messages&&d.messages.length){
      const body=document.getElementById('body');
      const near=body.scrollHeight-body.scrollTop-body.clientHeight<180;
      d.messages.forEach(m=>{body.insertAdjacentHTML('beforeend',m.html);lastId=Math.max(lastId,m.id)});
      if(near)body.scrollTop=body.scrollHeight;
    }
  }catch(e){}
},3000);
paintSwitch();
</script></body></html>"""


SHARE_PAGE = """<!doctype html><html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>__TITLE__</title>
<style>
:root{color-scheme:dark;--bg:#121316;--surface:#1b1d21;--surface2:#25272c;--line:#35383e;--text:#f1f1f2;--muted:#a8aab0;--accent:#e7e7e9;--accent-text:#17181a}
*{box-sizing:border-box;margin:0;padding:0}[hidden]{display:none!important}
body{background:var(--bg);color:var(--text);font:15px/1.55 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;padding:calc(14px + env(safe-area-inset-top)) 14px calc(28px + env(safe-area-inset-bottom))}
#hdr{max-width:760px;margin:0 auto;padding:0 0 14px;font-size:17px;font-weight:800;display:flex;align-items:center;gap:9px;border-bottom:1px solid var(--line)}
#hdr svg{width:23px;height:auto}#bd{max-width:760px;margin:0 auto;padding:16px 0 0}
.msg{background:var(--surface);border:1px solid var(--line);border-radius:15px;padding:13px;margin-bottom:11px}.msg.user{background:var(--surface2)}.who{font-size:10px;letter-spacing:.11em;color:var(--muted);text-transform:uppercase;margin-bottom:6px}.txt{white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}.txt p{margin:0 0 10px}.photo{width:100%;max-width:420px;border-radius:14px;display:block;margin:6px 0}.time{font-size:10px;color:var(--muted);margin-top:7px;text-align:right}
.msghead{display:flex;align-items:center;gap:7px;margin-bottom:6px}.msghead .who{margin-bottom:0}.msghead .time{margin:0 0 0 auto}.msg.user .msghead{justify-content:flex-end}.msg.user .msghead .time{margin-left:8px}.msg-avatar{width:26px;height:26px;display:grid;place-items:center;flex:0 0 auto;background:transparent}.msg-avatar svg{width:100%;height:auto}
code{background:var(--surface2);border:1px solid var(--line);border-radius:8px;padding:1px 6px;font:12.5px ui-monospace,Menlo,Consolas,monospace;color:var(--text)}pre{background:var(--bg);border:1px solid var(--line);border-radius:13px;padding:12px;overflow-x:auto;font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;margin:8px 0;tab-size:4}.frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 3px}.frac .fn{border-bottom:1.5px solid var(--text);padding:0 5px}.frac .fd{padding:0 5px}
.codebox{background:var(--bg);border:1px solid var(--line);border-radius:13px;margin:8px 0;overflow:hidden}.codebar{display:flex;justify-content:space-between;align-items:center;gap:8px;background:var(--surface2);padding:7px 9px;font-size:12px;color:var(--muted)}.copybtn{display:inline-flex;align-items:center;justify-content:center;gap:6px;background:var(--surface);color:var(--text);border:1px solid var(--line);border-radius:10px;cursor:pointer;min-height:38px;padding:6px 9px;font:inherit;font-size:12px}.copybtn:active,.copybtn.done{background:var(--surface2);color:var(--muted)}.copyicon{width:16px;height:16px}.answer-copy{margin-top:9px}.answer-source{display:none!important}
@media(prefers-color-scheme:light){:root{color-scheme:light;--bg:#f5f5f6;--surface:#ffffff;--surface2:#eeeeef;--line:#dcdde1;--text:#222326;--muted:#686b72;--accent:#27292d;--accent-text:#ffffff}}
</style></head><body>
<div id="hdr">__ARMANI_LOGO__<span>__TITLE__</span></div>
<div id="bd">__BODY__</div>
<script>const I18N=__I18N__;const tr=(key)=>I18N[key]||key;__COPY_JS__</script>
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
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    now = time.monotonic()
    if now - _SEND_LAST.get(request.match_info["token"], 0) < 1.5:
        return web.json_response({"error": _tr("mini.too_fast")}, status=429)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
        text = str(data.get("text", "")).strip()
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    if not text:
        return web.json_response({"error": _tr("mini.empty")}, status=400)
    if len(text) > 2000:
        text = text[:2000]
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": _tr("mini.not_found")}, status=404)

    # Только текст самого пользователя: не историю, не ответ модели.
    try:
        memory_mod.remember_explicit(uid, text)
    except Exception:
        # Память не должна ломать чат при ошибке записи.
        pass
    _SEND_LAST[request.match_info["token"]] = now

    # метка чата: если пишем из панели не в тот чат, что открыт у бота —
    # в лентуTelegram сначала идёт строка «🗂 Название чата»
    prev_current = db.get_current_chat(uid)
    chat_title = str(chat["title"])[:40]
    label = "" if int(chat_id) == int(prev_current) else f"🗂 {chat_title}\n\n"
    label_html = "" if not label else f"🗂 <b>{html.escape(chat_title)}</b>\n\n"

    # Продолжаем именно открытый чат, но не меняем текущий чат бота:
    # открытие/просмотр и отправка сообщения — не явная команда переключения.
    # История читается и пишется по тому же chat_id, который проверен выше.
    row = db.ensure_user(uid)
    memory = row["memory"] if "memory" in row.keys() else ""
    history = db.get_history(uid, limit=8, chat_id=chat_id)

    from handlers import (
        _IMAGE_INTENT_RE,
        _SELF_REF_RE,
        _bot_avatar_bytes,
        norm_tier,
        split_llm_answer,
    )
    from providers.qwen import ProviderError, chat as qchat

    tier = norm_tier(row["model"])
    is_image = bool(_IMAGE_INTENT_RE.search(text))
    now_str = time.strftime("%H:%M")
    user_html = _message_html({"role": "user", "content": text, "time": now_str})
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
            img, model = await create_image(full_prompt, ref_image=_ref, tier=tier)
            _gpid = photos.save_photo(uid, img)
            _u1 = db.add_history(uid, "user", text, chat_id=chat_id)
            _a1 = db.add_history(
                uid, "assistant", f"[картинка:{_gpid}] {text}", chat_id=chat_id
            )
            _img_url = f"/chats/{request.match_info['token']}/photo/{_gpid}"
            answer_html = (
                "<div class='msg assistant'><div class='msghead'>"
                f"<span class='msg-avatar' aria-hidden='true'>{ARMANI_LOGO_SVG}</span>"
                "<span class='who'>ARMANI AI</span>"
                f"<span class='time'>{html.escape(model)}</span></div><div class='txt'>"
                f"<img class='photo' src='{_img_url}' alt='{_tr('chat.image_alt')}'>"
                "</div></div>"
            )
            _mirror_photo(uid, img, text, label)
        else:
            answer = await qchat(
                text, mode="text", memory=memory, history=history,
                tier=tier,
            )
            _u2 = db.add_history(uid, "user", text, chat_id=chat_id)
            _a2 = db.add_history(uid, "assistant", answer, chat_id=chat_id)
            answer_html = _message_html(
                {"role": "assistant", "content": answer, "time": now_str},
                f"/chats/{request.match_info['token']}",
            )
            _mirror_text(uid, text, answer, split_llm_answer, label, label_html)
    except ProviderError:
        return web.json_response({"error": _tr("error.provider_busy")}, status=503)
    except Exception:
        return web.json_response({"error": _tr("mini.send_failed")}, status=500)
    try:
        import asyncio as _aio

        import handlers as _h

        _aio.get_running_loop().create_task(
            _h._autoname_chat(uid, text[:120], chat_id=chat_id)
        )
    except Exception:
        pass
    _SEND_LAST[request.match_info["token"]] = time.monotonic()  # окно до конца обработки
    chat = db.get_chat(chat_id)
    return web.json_response({
        "ok": 1,
        "title": str(chat["title"])[:22],
        "current": int(prev_current),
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
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    cid = db.create_chat(uid)
    db.set_current_chat(uid, cid)
    db.set_mode(uid, "text")
    return web.json_response({"ok": 1, "id": cid, "title": db.get_chat(cid)["title"]})


async def chats_rename(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    try:
        data = await request.json()
        chat_id, title = int(data["chat_id"]), str(data["title"]).strip()[:60]
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    if not title:
        return web.json_response({"error": _tr("mini.empty")}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": _tr("mini.not_found")}, status=404)
    db.rename_chat(uid, chat_id, title)
    return web.json_response({"ok": 1, "title": title})


async def chats_delete(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": _tr("mini.not_found")}, status=404)
    chats = db.list_chats(uid)
    if len(chats) <= 1:
        return web.json_response({"error": _tr("mini.last_chat")}, status=400)
    db.delete_chat(uid, chat_id)
    if db.get_current_chat(uid) == chat_id:
        db.set_current_chat(uid, chats[0]["id"])
    return web.json_response({"ok": 1})


async def chats_share(request: web.Request) -> web.Response:
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": _tr("mini.not_found")}, status=404)
    link = f"{config.PUBLIC_URL}/chat/{chat['share_token']}" if config.PUBLIC_URL else ""
    return web.json_response({"ok": 1, "link": link, "title": chat["title"]})


async def chats_poll(request: web.Request) -> web.Response:
    """Живая синхронизация: новые реплики чата (пишешь в боте → появляются в панели)."""
    uid = chats_token_uid(request.match_info["token"])
    if not uid:
        return web.json_response({"error": _tr("mini.expired")}, status=404)
    try:
        chat_id = int(request.query["chat_id"])
        after = int(request.query.get("after", "0"))
        view = int(request.query.get("view", chat_id))
    except Exception:
        return web.json_response({"error": _tr("common.error")}, status=400)
    chat = db.get_chat(chat_id)
    if not chat or chat["user_id"] != uid:
        return web.json_response({"error": _tr("mini.not_found")}, status=404)
    msgs = db.chat_messages_after(chat_id, after)
    out = []
    for m in msgs:
        out.append({
            "id": m["id"], "role": m["role"],
            "html": _message_html(m, f"/chats/{request.match_info['token']}"),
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
    app = web.Application(middlewares=[language_middleware])
    app.router.add_get("/chatsapp", chats_app)
    app.router.add_post("/chatsapp/auth", chats_auth)
    app.router.add_get("/chats/{token}/language", chats_language_page)
    app.router.add_get("/chats/{token}/language/{language}", chats_language_set)
    app.router.add_get("/chats/{token}", chats_page)
    app.router.add_get("/chats/{token}/memory", chats_memory_get)
    app.router.add_post("/chats/{token}/memory", chats_memory_save)
    app.router.add_get("/chats/{token}/services", chats_services)
    app.router.add_get("/chats/{token}/files", chats_files)
    app.router.add_get("/chats/{token}/files.zip", chats_files_zip)
    app.router.add_get("/chats/{token}/files/{path:.*}", chats_file)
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
