# REGRESSIONS.md — binding regression contract

Аудит проведён 17.12.2026. Этот файл описывает текущее поведение, а не сборник
старых инструкций. Исторические инциденты сохранены только как индекс; при
противоречии с решением о фиксированных маршрутах приоритет имеет контракт ниже.

**Deployment gate:** `python3 tests_regressions.py` must pass before every
`railway up`. A red test, a compilation error or a secret in a tracked diff
blocks deployment. Push to GitHub only with valid authentication; never report
a push as successful without it.

## 1. Fixed routes and provider failures

| Tier | Provider | Model | Base URL |
|---|---|---|---|
| Flash | CheapToken | `deepseek-v4.1-flash-1214` | `https://cheaptoken.ru/v1` |
| Neon | cheapdev | `qwen4-max` | `https://cheapdev.ru/v1` |
| Carbon | CheapToken | `grok-4.7` | `https://cheaptoken.ru/v1` |
| Agent (orchestrator only) | CheapToken | `gpt-6.1-terra` | `https://cheaptoken.ru/v1` |
| Images (Flash/Neon/Carbon + Agent `draw_image`) | Cloudflare Workers AI | `FLUX.2` | `CF_WORKER_URL` |

- Carbon uses `grok-4.7` with `reasoning_effort="xhigh"` and at most eight
  previous messages in text, streaming, vision and image-direction requests.
  `xhigh` increases reasoning depth and may increase token usage.
  Text routes and history behavior are unchanged; photo reader routing is specified in section 2.
- The agent orchestrator uses only its dedicated CheapToken/Terra route, with an
  independent eight-message history cap. It never selects Flash, Neon, Carbon,
  Grok or Claude and has no fallback to another model or provider. Tool-free
  finalization stays on that same Terra route.
- `provider_chain(tier)` returns exactly one configured text/vision route or an
  empty list. Image generation has a separate explicit Cloudflare FLUX.2 primary
  route for all caller tiers and Agent; Alibaba and Pollinations are image-only
  fallback, not a hidden text-provider fallback. A missing key/model/base never
  silently selects a different text provider or model.
- `healthy_chain` may retry the **same** fixed route after a cooldown. It must
  never turn a failure into a hidden provider/model failover.
- Empty output, malformed output, blind vision output and transport failures
  are errors, not successful answers. Do not restore the old text/vision
  cascades from lessons 10–12, 15, 25 or 27. The explicitly retained legacy
  image-only fallback is described in section 1.
- Existing hard-task escalation for ordinary text/chat is a deliberate
  **pre-request tier selection**, not an error fallback. Once Carbon is selected,
  only its fixed route is used. Agent mode is separate and always uses its Terra
  route. Do not change either behavior into a provider cascade.
- Admin `/addkey` tests the exact fixed model before saving through the direct
  `_test_admin_key` POST. `/addapi` performs a separate explicit admin POST for
  an archive provider; archive entries are display data only and are not active
  Armani routes. Neither diagnostic is invoked by `/keys`, and `/apis` never
  exposes keys. `/setmodel` does not change provider or model mapping.

### Key/model usage accounting

- `/keys` remains **admin-only**. Non-admin users receive an explicit
  administrator-only message; report-generation errors produce an honest error
  instead of a silent no-op.
- The report has two LLM-key groups: **CheapToken** for Flash, Carbon and the
  Terra agent, and **CheapDev** for Neon. Keys are masked; every fixed model,
  including `gpt-6.1-terra`, is listed even when its key is missing or no usage
  has arrived yet. A missing key is shown as `—`, not hidden.
- SQLite table `model_usage` stores only `key_id`, `model`, `tokens`, `requests`
  and `usage_reports`; raw API keys are never written. Aggregation is by provider
  key id and model, so Terra usage is grouped with CheapToken rather than shown
  as a third key.
- Ordinary responses, non-SSE stream responses, SSE usage chunks and agent
  main/final/forced-final responses use the same recorder. An interrupted
  HTTP-200 SSE stream is recorded once in `finally`; a missing usage chunk is
  marked, never estimated. Agent retries and finalization count each successful
  HTTP response once, without counting failed attempts twice.
- If usage is absent, the request is marked as missing usage; per-model tokens
  are never invented. The report explicitly says that historical values before
  this accounting version are unknown and shows only new ledger records.
- Reported tokens are `usage.total_tokens`, not a guaranteed provider balance
  deduction. Model multipliers can make the balance charge different; exact
  provider balances must be checked in the provider cabinet. The legacy direct
  CheapToken image helper records `billing` in the per-key/per-model ledger if
  invoked explicitly; image units are not mixed into the legacy global
  text-token estimate. The active Cloudflare cascade does not call that helper.
- Cloudflare FLUX.2 is the primary image model for Flash, Neon, Carbon and Agent
  `draw_image`, restored after the Nano Banana 3 consumption complaint. Alibaba
  and Pollinations remain image-only fallback. Read-only key inspection found
  `nano-banana-pro`, `nano-banana-3` and `gpt-image-2.6-sunburst`; the cheapest
  available alternative was only about 6.5–6.56× cheaper by the public catalog,
  not tens of times cheaper, so no alternative was selected and no paid probe
  was run.

## 2. Media architecture and limits

- Flash photos: **one direct DeepSeek V4.1 Flash 1214 vision request** reads the
  image, analyzes it and answers without Qwen or a second text-only executor.
  The request includes `image_url`, `reasoning_effort="low"` and
  `max_tokens=1024`; ordinary Flash text payloads remain unchanged. “Solve this”
  uses the same direct route, with no ОГЭ/ЕГЭ or контрольная performance
  guarantee inferred from a probe.
- Neon photos: **one Qwen vision request** reads the image and answers directly;
  there is no Carbon reader or second text-executor stage.
- Carbon mode keeps direct Carbon vision and Carbon OCR transcription followed
  by a Carbon text solver for “solve this” tasks; it is not a provider fallback.
- Reader and executor have separate system prompts where a two-stage pipeline
  is explicitly used (video/legacy routes). Do not restore the removed Flash
  Qwen-reader pipeline.
- Video remains **Carbon vision reader → selected-tier text executor**: at most
  50 MB and 300 seconds; up to four chronological JPEG frames; optional mono
  16 kHz WAV audio. `imageio-ffmpeg` is the supported ffmpeg source; system
  `ffmpeg`/`ffprobe` are not required.
- Audio transcription is a separate Groq STT path. Do not retry the known
  CheapDev `/audio/transcriptions` 404 or the rejected DeepSeek image payloads.
- Photo storage remains on disk. Bad, foreign or expired photo routes return
  404; data URIs are not used for persistent history photos.

## 3. Telegram and mini-app answer contract

- Telegram math uses inline Unicode fractions; web math may use stacked
  `span.frac`. Code and inline code are protected before the math pipeline.
- Markdown links become real links in Telegram. Raw Markdown, decorative
  separators and chaotic nested lists are not part of the answer contract.
- Every Telegram part must remain at or below `HTML_LIMIT` (3900, below the
  4096 API limit). Long unbroken prose, long code lines and HTML entities must
  be split without breaking tags/entities. A truncation notice must fit in the
  final part instead of overflowing it.
- Short answers use one paragraph. Multi-step answers use the localized order
  **Task → Solution → Result**. Code answers show a solution block and a
  verification stage only when verification was actually run. Agent answers
  start with **Completed → Result**; **Sources** is present only for real
  sources. The same format rule is injected for RU/EN/ZH chat, media executor
  and agent prompts.
- The share page and non-mini-app panels use flat dark surfaces, clear sections,
  consistent spacing and large touch targets. Aurora, magnetic dodge and chaotic
  decorative animation are forbidden.
- The authenticated mini-app chat may use **static translucent surfaces,
  compact rounded controls and a compact translucent Dynamic Island** with the
  ARMANI AI logo and name. Button and navigation labels must remain visible on
  mobile. This explicitly supersedes the earlier blanket glass-blur prohibition
  only for this static mini-app treatment; it does not permit aurora, initDodge,
  magnetic or chaotic animated UI.
- Panel inputs remain at least 16 px; `visualViewport`/`viewportStableHeight`
  and flex layout are required. The send row is not fixed. The answer-page copy
  button is in normal flow, not an overlay.
- Polling uses `lastId`, runs only while visible, and resets the cursor when a
  chat is opened. User messages are plain escaped text in every render path;
  only assistant messages receive Markdown rendering.
- Panel tokens and the per-user token cache share one TTL. Expired tokens are
  removed and a fresh token is issued. Telegram `initData` requires both a valid
  HMAC and a fresh `auth_date` (five minutes for the immediate launcher exchange).

## 3A. Optional GitHub offer, `/help` and mini-app controls

- Selecting **Agent** with no saved `github_pat` shows a non-blocking **Link
  GitHub** offer. The FSM remains in `Wait.prompt` with `mode=agent`, so the next
  ordinary message is an Agent task even if the user ignores the offer. Normal
  Agent messages never re-offer the link; a new explicit Agent selection does.
- The offer opens the existing PAT instructions and a button for the known
  GitHub token-creation URL. A successful verification from this flow closes the
  token input, restores `Wait.prompt`/`mode=agent`, and never exposes the PAT in
  the answer. `/cancel` from this flow also restores Agent. `/services` retains
  its original menu-return behavior.
- `/help` is a base command in RU/EN/ZH and opens the localized user guide for
  chat, Agent, optional GitHub, mini-app and commands. It does not create a chat.
- Mini-app mobile CSS must not hide brand, navigation or chat-action labels.
  The send button has a visible label. Navigation is a single compact segmented
  row with subtle warm translucent fills, centered at content width on mobile
  without an empty trailing gap; chat tabs are text tabs with a subtle
  active underline rather than large framed buttons; chat actions form one compact
  dock with restrained cool translucent fills rather than large solid cards. The
  send input and button use the same restrained rounded treatment. The brand uses one compact
  Dynamic Island surface without a nested outer header container, with a subtle
  gradient border and soft shadow. The mark is only a serif **A** between vertical
  side bars — no triangle or separate AI caption — while the ARMANI AI label stays
  in the Dynamic Island. Controls keep comfortable touch targets and heavier type,
  and colored buttons use translucent fills rather than solid saturated fills. The upper navigation uses a warm palette; the lower chat-action
  bar uses a distinct cool palette. Scrolling down smoothly collapses the
  navigation, chat tabs, hint and chat-action bar with height, opacity and
  transform transitions (0.50–0.55 s with gentle easing) while the ARMANI Dynamic
  Island brand and message input stay visible; scrolling up smoothly restores the controls.
  Chat requests are right-aligned violet bubbles, while ARMANI answers are
  left-aligned with an avatar and a distinct surface, including optimistic
  messages while sending.

## 4. Memory, access and administration

- Memory is editable only in the authenticated mini-app. Automatic memory keeps
  only explicit facts about the user, and a newly saved fact is available in the
  current answer, not one turn later.
- Private access, profile capture and admin `/users` behavior remain covered by
  regressions. Admin command descriptions stay Russian; normal users retain
  their selected RU/EN/ZH menu.
- Never commit `.env`, credentials, key screenshots or secret values. Exposed
  credentials require review and rotation if active; do not print them during
  diagnostics.

## 5. Historical incident index (not old routing instructions)

| Lesson | Current invariant / disposition |
|---|---|
| 1–5 | Inline Unicode fractions, bare-LaTeX conversion, code protection and no invented poetry remain regression-tested. |
| 6–9 | Search/image intents, multiline image requests, self-identity prompts and handler ordering remain covered. |
| 10–12 | Old multi-provider vision cascades are superseded. Current code detects blind/empty vision answers, shares timeout budget, retries only the fixed route and detects MIME by signature. |
| 13 | Real streaming and mid-stream failure handling remain covered; no fake typing animation. |
| 14 | Carbon-mode “solve photo” remains Carbon OCR → Carbon solver; Flash/Neon photo routes are defined in section 2. |
| 15 | Hard-task escalation may select Carbon before the request, but old text/vision paid-provider cascades and free failover are deleted; the explicit image-only fallback is separate. |
| 16 | Arrow, nested-brace fraction and stream-preview sanitizer cases remain covered. |
| 17–19 | Photo edit routing, verbatim text in img2img prompts and iterative edit context remain covered. |
| 20 | Markdown links and deterministic direct-search URL rules remain covered; never invent product URLs. |
| 21 | Background removal/upscaling tools and their intent gates remain covered. |
| 22 | Current date and recency rules prevent confident hallucination about new versions; no maximum-version claims. |
| 23 | Album buffering, ordered multi-photo composition and selected-photo references remain covered. |
| 24 | `/new` clears pending photo context; questions are not consumed as edit instructions; OS recency escalation uses fixed Carbon. |
| 25 | The old Flash/Neon/Carbon text/vision cascades are explicitly superseded by lesson 33 and the table above; the image-only legacy fallback remains intentional. |
| 26 | Wide model buttons and the manual Carbon password flow remain; do not restore old model multipliers or cascades. |
| 27 | Removed `qwen3.8-*` IDs stay out of active requests; old provider/model lists are historical only. |
| 28 | Memory UI and automatic-memory restrictions remain as described above. |
| 29 | Flat panel redesign remains; the share page keeps the no-aurora/no-glass rule. The later static mini-app Dynamic Island/translucency request is covered separately and does not restore animated UI. |
| 30 | Admin user listing, profile storage and access controls remain covered. |
| 31 | Russian fallback, per-user localization and case-insensitive commands remain covered. |
| 32 | Auto-memory is available to the current turn through a row reread. |
| 33 | Fixed user tiers, direct per-tier photo vision (Flash no longer uses Qwen), the dedicated Terra agent and tool-free agent finalization are the binding architecture. |

## 6. New audit fixes and their regressions

- `panel_token_lifecycle` — one TTL, expiry and cached-token renewal.
- `initdata_signature_and_expiry` — HMAC plus `auth_date` replay protection.
- `dead_panel_callback_removed` — `chatstab` and its translations are gone.
- `answer_split_limits` — long prose/code/entities and truncation stay bounded.
- `panel_messages_plain_and_cursor` — plain user text and per-chat poll cursor.
- `share_page_ok` — share rendering has no aurora/glass UI or raw placeholders.
- `flash_photo_direct_vision`, `flash_vision_payload_controls` and
  `media_reader_routing` — Flash receives `image_url` and answers directly on
  DeepSeek; Neon and Carbon routes remain explicit.
- `cheaptoken_image_request_schema` preserves the legacy direct-helper schema
  hermetically, while `image_primary_tiers_and_fallback` verifies that the
  active cascade uses Cloudflare for all tiers/Agent, never calls CheapToken,
  preserves photo references and does not turn an edit into text-to-image.
- `chat_empty_answer_is_error`, `vision_blind_is_error`,
  `vision_two_pass` — no hidden fallback; retry only the same fixed route.
- `answer_format_contract_all_languages` — one disciplined format contract in
  RU/EN/ZH for chat, media executor and agent.
- `agent_terra_tool_cycle` — a Terra tool call executes locally and the same
  route returns the final answer.
- `agent_retry_uses_same_fixed_route` and
  `agent_malformed_response_forced_final` — agent retry/finalization stays on
  the dedicated Terra route, finalization has no tools, and usage is recorded
  once per successful response.
- `provider_transport_errors_are_wrapped` — invalid JSON and stream network
  failures become honest `ProviderError` instances.
- `agent_github_offer_flow` — optional offer is per explicit Agent selection,
  normal Agent messages do not repeat it, and the PAT flow can resume Agent.
- `github_token_restores_agent` — verified PAT closes token input and restores
  Agent without leaking the token; `help_command_guide` covers `/help` RU/EN/ZH.
- `miniapp_translucent_pill_ui` — visible labels, translucent surfaces, pill
  controls and the compact Dynamic Island remain in the rendered mobile page.
- `model_usage_storage`, `api_usage_by_key_and_model`,
  `keys_report_by_key_and_model`, `keys_report_missing_key_and_history`,
  `keys_admin_feedback`, `stream_usage_recording` and
  `stream_interrupted_usage_recorded_once` — per-key/model usage, Terra
  grouping, masked keys, missing-key/history labeling, admin feedback and
  exactly-once SSE usage accounting stay covered.

## 7. Verification status

The hermetic regression suite contains **113 tests** and is the deployment gate.
Earlier live probes confirmed canonical CheapDev text/vision, CheapToken text,
Carbon media reader and synthetic media preprocessing. The Carbon/Grok route,
xhigh reasoning setting and eight-message history cap are covered synthetically.
The earlier one-off fixed-route compatibility check was run with `low`, with
retries disabled: text returned `CARBON_GROK_TEXT_OK` (232 reported total
tokens), and a generated photo returned `PHOTO OK 42` (569 reported total
tokens). Those results do not verify live `xhigh` behavior.

The earlier CheapToken `nano-banana-3` probe returned HTTP 200, an image payload
and `billing.images=1.33`; the key's read-only `/api/me` history recorded
`c=1,330,000`, `rate=1.33`. That was billing evidence, not visual-quality or
full-Telegram verification. Read-only catalog inspection subsequently found only
`nano-banana-pro`, `nano-banana-3` and `gpt-image-2.6-sunburst` enabled for the
key; the cheapest available alternative was about 6.5–6.56× cheaper by the public
catalog, not tens of times cheaper. The active generator was therefore restored
to Cloudflare FLUX.2, and no new paid image/vision probe was performed. The
direct Flash photo route remains covered by hermetic tests; full real-Telegram
photo E2E and live edit-endpoint behavior still require an authorized check. A
subsequent direct Flash `_vision_pool` probe with a synthetic digit image returned
`7` and reported `total_tokens=2157`; this validates the payload, not the complete
Telegram pipeline.

The dedicated Terra agent route is CheapToken / `gpt-6.1-terra`. After the
CheapDev env key returned HTTP 403, a controlled live smoke test using the env
CheapToken key sent exactly one request. The test transport blocked any second
network request. The result was HTTP 200, answer `OK`, with 1044 reported total
tokens. This verifies the agent entry point and a basic response on Terra, not
a full tool-calling or real Telegram E2E. Real Telegram media, streaming, video,
audio, and live multi-step agent retry/finalization remain unverified; do not
claim they passed. GitHub pushes require valid authentication; deployment
health must be checked separately.

After commit `852fe7f` and deployment `0c80e690-0049-449d-81f6-24c6312f8196`,
a guarded synthetic Neon/Qwen photo smoke was run through `railway run` with the
production environment key. It used a generated JPEG, not the user's photo, and
did not write to the production database. The transport allowed exactly one
request and would block a second; `BLOCKED_ATTEMPTS=0`. The result was HTTP 200,
model `qwen4-max`, answer `Красный`, with 1812 reported total tokens. This
verifies basic Neon/Qwen vision only. The historical Flash Qwen-reader →
DeepSeek-executor pipeline has been superseded by direct Flash vision; OCR
accuracy, automatic retries, and real Telegram photo E2E remain unverified;
no additional paid retry was made.

The `/keys` per-key/model ledger, the non-conflicting `masked` placeholder,
missing-key display, historical-unknown labeling and interrupted-SSE accounting
are covered by hermetic tests so far; no live paid test was run for this feature.
Streaming usage is recorded when the provider returns it, and missing usage is
explicitly marked rather than estimated per model. The actual Telegram `/keys`
response and production ledger rows still require an admin-only Telegram check;
no production database contents were read during the read-only audit.
