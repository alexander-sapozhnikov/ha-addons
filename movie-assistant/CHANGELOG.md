# Changelog

## 0.2.1

- Result events include the configured voice media player (`media_player` / `notify_service`) so TTS does not depend on a resettable input_text helper after HA restart.

## 0.2.0

- Added DeepSeek query resolver via Home Assistant `ai_task.deepseek_ai_task`:
  resolves fuzzy titles, franchise ordinal requests and years before searching.
- Clarification flow: asks one follow-up question, supports yes/no confirmation and pending state with TTL.
- Automatic fallback to deterministic search when DeepSeek is unavailable, times out or opens circuit breaker.
- Added deterministic franchise/part parsing: no silent sequel selection without an explicit part.
- Year and part aware ranking and TorrServer duplicate checks.
- Local API accepts optional `year`; new `/clarify` endpoint.

## 0.1.7

- Detect randomized no-results bot replies (any "Вы искали" reply without result blocks/counter).

## 0.1.6

- Recognise the bot's no-results phrase; handle FloodWait during message polling with waiting.
- Never log proxy hostnames or library bootstrap tokens.

## 0.1.5

- Prefer exact title matches over partial titles (e.g. «Начало» vs «Бэтмен: Начало»).

## 0.1.4

- Prefer exact requested season over multi-season box sets; report complete-series additions accurately.

## 0.1.3

- Prefer releases with a known resolution; avoid unknown-resolution rips when 720p/1080p/4K candidates exist.
- Recalibrated availability/size scoring for the updated 50 GB movie limit while keeping stability-first examples.

## 0.1.2

- Support the live compact @RutrackerOrgSearchBot result format (year bracket, stats line, `/s_` pagination).
- Fix pagination, FloodWait retry and magnet retrieval flow.
- Suppress verbose `telethon_webproxy` log lines containing bootstrap tokens.

## 0.1.1

- Initial Movie Assistant add-on.
- Telegram search bot integration via Telethon + telethon-webproxy (`websocket`).
- Two WEB Proxy endpoints with sticky automatic failover and backoff.
- Persistent Telegram user session and one-time CLI authorization.
- Movie limit 50 GB inclusive; series/season/episode unlimited.
- Deterministic parser, Russian audio/quality/size filters and availability-first ranking.
- Series season/episode matching and complete-season preference.
- TorrServer duplicate checks and adding with formatted titles.
- Local HTTP API, serialized search queue, Home Assistant result events and voice intents.
- Automated pytest suite (parser, size limits, ranking, series, proxy failover, duplicates).
