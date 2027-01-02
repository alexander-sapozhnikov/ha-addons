# Movie Assistant

Home Assistant add-on that searches movies and series through an existing Telegram
search bot (`@RutrackerOrgSearchBot` by default), ranks releases deterministically
and adds the best one to the local TorrServer for DLNA playback on the TV.

## Features

- Two content modes: `movie` and `series`.
- Movie size limit: **50 GB inclusive** (configurable). Series/season/episode size is
  **unlimited** by default (`series.max_size_gb: 0`).
- Stability first: 1080p with good availability is preferred over 4K with 1 seed;
  with comparable availability a good 4K HDR release wins.
- Deterministic parser and ranking; no LLM is used for selecting/sorting releases.
- Optional DeepSeek query resolver (through HA `ai_task.deepseek_ai_task`) turns fuzzy
  phrases and franchise ordinals into an exact title/year; falls back to deterministic
  search when DeepSeek is unavailable.
- Clarification dialogue with pending state and yes/no voice confirmation.
- Telegram Web Proxy only (no direct connection, no MTProto/SOCKS5/VPN fallback).
  Two proxies with automatic failover and sticky selection.
- One persistent Telethon user session; no re-authorization after restart/update.
- Duplicate protection using TorrServer library (infohash, title/year/season).
- Local HTTP API (`127.0.0.1:8787`) with a serialized in-memory search queue.
- Results are delivered to Home Assistant as the `movie_assistant_result` event.
- Secrets (api hash, proxy secrets, TorrServer password) are never written to logs.

## Installation

The add-on lives in this repository folder. After adding/updating the repository in
Home Assistant, install **Movie Assistant** from the add-on store.

Configure the add-on options in the Home Assistant UI. Real proxy links must be put
into `proxy.webproxy_urls`; they are stored by Supervisor in the add-on's persistent
`options.json` and are not part of this repository.

Example options:

Home Assistant add-on options are flat keys (nested YAML objects are not accepted by
Supervisor). The add-on accepts these keys in `options.json`:

```yaml
telegram_api_id: 123456
telegram_api_hash: "..."
telegram_phone: "+7..."
telegram_bot_username: "RutrackerOrgSearchBot"
telegram_session_path: "/config/telegram"
telegram_connection_mode: "websocket"
proxy_webproxy_urls:
  - "https://t.me/webproxy?server=...&secret=..."
  - "https://t.me/webproxy?server=...&secret=..."
proxy_connection_timeout: 10
proxy_retries_per_proxy: 2
proxy_automatic_failover: true
torrserver_url: "http://172.30.32.1:8090"
torrserver_username: ""
torrserver_password: ""
movies_max_size_gb: 50
series_max_size_gb: 0
```

### WEB Proxy transport

Only `websocket` mode is supported by the tested WEB Proxy servers;
WebSocket Lanes and HTTPS returned HTTP 404. The add-on uses `websocket` by default.
No direct connection to Telegram is attempted if both proxies are unavailable.

## One-time Telegram authorization

Telegram requires an interactive code (and 2FA password if enabled). The session is
stored once in the mapped add-on config directory (`/config/telegram.session` inside
the add-on, persistent across updates). Get `api_id` and `api_hash` at
<https://my.telegram.org> → API development tools.

Run the CLI once inside the add-on environment (for example via the Advanced SSH &
Web Terminal add-on with `docker exec` into the running `addon_25b73e2a_movie_assistant`
container, or with a local Python 3.12 environment using the same `options.json`):

```sh
python3 -m app.auth_cli
```

The CLI asks for the Telegram code and 2FA password without echoing or logging them.
After successful authorization restart the add-on; no further authorization is needed.

## Home Assistant integration

- `custom_sentences/ru/movies.yaml` — local Russian voice intents (including
  confirmation phrases for DeepSeek clarification).
- `intent_script_movies.yaml` — immediate "Хорошо, ищу фильм/сериал" reply and call to
  the add-on API through `rest_command.movie_assistant_search`.
- Automation `Movie Assistant: result` listens to `movie_assistant_result`, creates a
  persistent notification and speaks the result through `tts.tiny_vanya` on the
  media player stored in the `input_text.movie_assistant_speaker` helper
  (for example `media_player.55_oled`).

Voice commands include:

- «Найди фильм …», «Найди мне фильм …», «Включи фильм …», «Добавь фильм …»
- «Найди сериал …», «Добавь сериал …», «Включи сериал …»
- «Найди второй сезон сериала …», «Найди сериал … второй сезон»
- «Найди третью серию первого сезона сериала …»

## Local API

`POST http://127.0.0.1:8787/search` (optional `year` field)

```json
{"type": "movie", "query": "Гарри Поттер и Кубок огня"}
{"type": "series", "query": "Игра престолов", "season": 2, "episode": null}
```

Response: `202 {"status": "accepted", "request_id": "..."}`.
`POST /clarify` with `{"answer": "..."}` continues a pending clarification.
`GET /result/<request_id>` returns the stored result; `GET /health` reports
connection state. If `api.token` is set, send `X-API-Token` or `Bearer`.

The API is bound to `127.0.0.1` by default and must not be published to the internet.

## Tests

```sh
python3 -m pytest -q
```

The suite covers parsing (including the live compact bot format and randomized
no-results replies), the 50 GB movie limit, unlimited series sizes, all ranking
examples from the specification, series season/episode matching, proxy failover and
TorrServer duplicate checks.

## Recovery

If the Telegram session is revoked or invalid, run `python3 -m app.auth_cli` again
with the same add-on options. `telegram.session` can be deleted to force a fresh
login. Existing TorrServer library is never modified or deleted by the add-on.
