from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import time
from typing import Callable, Optional

from .parser import extract_magnet, parse_next_page_command, parse_offset_info, parse_search_message
from .proxy import ProxyEndpoint, ProxyManager

log = logging.getLogger(__name__)

try:
    from telethon import TelegramClient
    from telethon import errors as tg_errors
    from telethon_webproxy import ConnectionWebProxy
    from telethon.tl.functions.messages import GetBotCallbackAnswerRequest
except Exception as exc:  # pragma: no cover - import errors are reported at runtime
    TelegramClient = None
    tg_errors = None
    ConnectionWebProxy = None
    GetBotCallbackAnswerRequest = None
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


class ProxyUnavailableError(Exception):
    pass


class TelegramAuthRequiredError(Exception):
    pass


class TelegramAuthError(Exception):
    pass


class TelegramTimeoutError(Exception):
    pass


class TelegramBotError(Exception):
    pass


class TelegramFloodWaitError(Exception):
    def __init__(self, seconds: int):
        super().__init__(f"FloodWait {seconds}s")
        self.seconds = seconds


_NO_RESULTS_RE = re.compile(
    r"(?i)(ничего не найден|ничего не наш|не найдено|нет результатов|"
    r"ничего не обнаружен|no results|nothing found|не удалось найти|поиск не дал|"
    r"размагничен|неспособн[а-я]* притягивать|не нашлось|нет раздач)"
)


def _is_auth_error(exc: Exception) -> bool:
    name = type(exc).__name__
    return any(k in name for k in ("Unauthorized", "AuthKey", "SessionRevoked",
                                   "UserDeactivated", "PhoneCode", "PasswordHashInvalid",
                                   "AuthKeyUnregistered", "AuthKeyInvalid"))


def _is_flood(exc: Exception) -> bool:
    return type(exc).__name__ == "FloodWaitError" or hasattr(exc, "seconds") and "Flood" in type(exc).__name__


def is_no_results_message(text: str) -> bool:
    text = text or ""
    if _NO_RESULTS_RE.search(text):
        return True
    # The bot prefixes every reply with "Вы искали ..." and randomises the
    # humorous no-results line. If there are neither result blocks nor a
    # result counter/offset, it is a no-results reply.
    if "Вы искали" in text and not parse_search_message(text):
        if not re.search(r"(?i)Результатов\s*:|offset\s+\d+", text):
            return True
        m = re.search(r"(?i)Результатов\s*:\s*~?(\d+)", text)
        if m and int(m.group(1)) == 0:
            return True
    return False


def _session_base(path: str) -> str:
    path = path or "/config/telegram"
    if path.endswith(".session"):
        path = path[:-len(".session")]
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    return path


def _safe_entity_messages(msgs) -> list:
    if msgs is None:
        return []
    if isinstance(msgs, list):
        return msgs
    return [msgs]


class TelegramService:
    """Single Telethon session using only Telegram WEB Proxy transports."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        tg = cfg.get("telegram", {})
        self.api_id = int(tg.get("api_id") or 0)
        self.api_hash = str(tg.get("api_hash") or "")
        self.phone = str(tg.get("phone") or "")
        self.bot_username = str(tg.get("bot_username") or "").lstrip("@")
        self.session_base = _session_base(str(tg.get("session_path") or "/config/telegram"))
        self.search_template = str(tg.get("search_template") or "{query}")
        self.mode = str(tg.get("connection_mode") or "websocket-lanes")
        proxy_cfg = cfg.get("proxy", {})
        self.connection_timeout = float(proxy_cfg.get("connection_timeout", 10))
        self.retries_per_proxy = int(proxy_cfg.get("retries_per_proxy", 2))
        self.proxies = ProxyManager(cfg)
        self.client = None
        self.bot_id: Optional[int] = None
        self._connect_lock = asyncio.Lock()
        self._op_lock = asyncio.Lock()
        self._last_bot_message_id = 0
        self._closed = False

    @property
    def import_error(self):
        return _IMPORT_ERROR

    def _build_client(self, endpoint: ProxyEndpoint):
        if _IMPORT_ERROR is not None:
            raise RuntimeError(f"Telegram dependencies unavailable: {_IMPORT_ERROR}")
        proxy = (endpoint.host, endpoint.secret, {"mode": self.mode})
        return TelegramClient(
            self.session_base,
            self.api_id,
            self.api_hash,
            connection=ConnectionWebProxy,
            proxy=proxy,
            timeout=self.connection_timeout,
            connection_retries=0,
            retry_delay=1,
            auto_reconnect=False,
            flood_sleep_threshold=0,
            request_retries=1,
            use_ipv6=False,
        )

    async def _disconnect_current(self):
        client = self.client
        self.client = None
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except Exception:
                pass

    async def connect(self) -> bool:
        async with self._connect_lock:
            if self.client is not None and self.client.is_connected():
                return True
            if not self.proxies.has_endpoints:
                raise ProxyUnavailableError("no WEB Proxy configured")
            last_error: Optional[Exception] = None
            candidates = self.proxies.candidates()
            for endpoint in candidates:
                attempts = max(1, self.retries_per_proxy + 1)
                for attempt in range(attempts):
                    if self._closed:
                        return False
                    client = None
                    try:
                        client = self._build_client(endpoint)
                        await asyncio.wait_for(client.connect(), timeout=self.connection_timeout + 5)
                        authorized = await asyncio.wait_for(client.is_user_authorized(), timeout=self.connection_timeout)
                        if not authorized:
                            await self._safe_disconnect(client)
                            raise TelegramAuthRequiredError("Telegram session is not authorized")
                        bot = await asyncio.wait_for(
                            client.get_entity(self.bot_username), timeout=self.connection_timeout
                        )
                        if not bool(getattr(bot, "bot", False)):
                            await self._safe_disconnect(client)
                            raise TelegramAuthError("Configured Telegram account is not a bot")
                        bot_id = int(getattr(bot, "id", 0) or 0)
                        if bot_id <= 0:
                            await self._safe_disconnect(client)
                            raise TelegramAuthError("Invalid bot numeric id")
                        if getattr(bot, "username", None) and bot.username.lower() != self.bot_username.lower():
                            await self._safe_disconnect(client)
                            raise TelegramAuthError("Bot username mismatch")
                        self.client = client
                        self.bot_id = bot_id
                        self.proxies.mark_success(endpoint)
                        try:
                            msgs = await asyncio.wait_for(
                                client.get_messages(bot_id, limit=1), timeout=self.connection_timeout
                            )
                            self._last_bot_message_id = max(
                                [m.id for m in _safe_entity_messages(msgs)] or [0]
                            )
                        except Exception:
                            self._last_bot_message_id = 0
                        log.info("%s connected", endpoint.label)
                        log.info("Telegram connection established")
                        return True
                    except TelegramAuthRequiredError:
                        raise
                    except Exception as exc:
                        last_error = exc
                        if client is not None:
                            await self._safe_disconnect(client)
                        if _is_flood(exc):
                            seconds = int(getattr(exc, "seconds", 1) or 1)
                            log.warning("Telegram FloodWait: %ss", seconds)
                            raise TelegramFloodWaitError(seconds)
                        if _is_auth_error(exc):
                            # Switching proxy cannot fix authorization problems.
                            raise TelegramAuthError(str(exc))
                        log.warning("%s connection attempt %d failed", endpoint.label, attempt + 1)
                        if attempt + 1 < attempts:
                            await asyncio.sleep(min(3.0, 0.8 * (attempt + 1)))
                self.proxies.mark_failure(endpoint)
                log.warning("%s failed; trying next proxy", endpoint.label)
            if isinstance(last_error, TelegramAuthRequiredError):
                raise last_error
            raise ProxyUnavailableError("all WEB Proxy endpoints are unavailable")

    async def _safe_disconnect(self, client):
        try:
            await asyncio.wait_for(client.disconnect(), timeout=5)
        except Exception:
            pass

    async def ensure_connected(self):
        if self._closed:
            raise ProxyUnavailableError("client closed")
        if self.client is not None and self.client.is_connected():
            return
        await self.connect()

    async def disconnect(self):
        async with self._connect_lock:
            self._closed = True
            await self._disconnect_current()

    async def reconnect(self):
        async with self._connect_lock:
            await self._disconnect_current()
        # connect() takes the same lock, so call it after releasing.
        return await self.connect()

    async def _handle_telegram_exception(self, exc: Exception):
        if _is_flood(exc):
            seconds = int(getattr(exc, "seconds", 1) or 1)
            log.warning("Telegram FloodWait: %ss", seconds)
            raise TelegramFloodWaitError(seconds)
        if _is_auth_error(exc):
            raise TelegramAuthError(str(exc))

    async def _messages_latest(self, limit: int = 100) -> list:
        client = self.client
        msgs = await asyncio.wait_for(
            client.get_messages(self.bot_id, limit=limit),
            timeout=15.0,
        )
        return _safe_entity_messages(msgs)

    async def _next_bot_message(self, timeout: float, predicate: Callable[[object], bool],
                                after_id: Optional[int] = None):
        deadline = time.monotonic() + timeout
        min_id = self._last_bot_message_id if after_id is None else after_id
        while time.monotonic() < deadline:
            try:
                msgs = await self._messages_latest()
            except Exception as exc:
                if _is_flood(exc) or isinstance(exc, TelegramFloodWaitError):
                    seconds = int(getattr(exc, "seconds", 1) or 1)
                    remaining = deadline - time.monotonic()
                    if seconds + 1 >= remaining:
                        raise TelegramFloodWaitError(seconds)
                    log.warning("Telegram FloodWait while polling: waiting %ss", seconds + 1)
                    await asyncio.sleep(seconds + 1)
                    continue
                await self._handle_telegram_exception(exc)
                raise
            fresh = []
            for m in msgs:
                mid = int(getattr(m, "id", 0) or 0)
                if getattr(m, "out", False):
                    continue
                if mid <= min_id:
                    continue
                # Sender check: in the private bot chat only the bot can reply.
                sender = getattr(m, "sender_id", None)
                if sender is None:
                    from_id = getattr(m, "from_id", None)
                    sender = getattr(from_id, "user_id", None) if from_id is not None else None
                if sender is not None and int(sender) != int(self.bot_id):
                    continue
                fresh.append(m)
            fresh.sort(key=lambda m: int(getattr(m, "id", 0) or 0))
            for m in fresh:
                self._last_bot_message_id = max(self._last_bot_message_id, int(m.id))
                if predicate(m):
                    return m
            await asyncio.sleep(1.0)
        raise TelegramTimeoutError("Telegram bot response timeout")

    async def _send_message(self, text: str):
        client = self.client
        return await asyncio.wait_for(
            client.send_message(self.bot_id, text),
            timeout=15.0,
        )

    async def _send_with_flood(self, text: str, deadline: float):
        while True:
            try:
                return await self._send_message(text)
            except Exception as exc:
                if _is_flood(exc):
                    seconds = int(getattr(exc, "seconds", 1) or 1)
                    remaining = deadline - time.monotonic()
                    if seconds + 1 >= remaining:
                        raise TelegramFloodWaitError(seconds)
                    log.warning("Telegram FloodWait: waiting %ss", seconds + 1)
                    await asyncio.sleep(seconds + 1)
                    continue
                if _is_auth_error(exc):
                    await self._handle_telegram_exception(exc)
                if isinstance(exc, (asyncio.TimeoutError,)):
                    raise TelegramTimeoutError("Telegram send timeout")
                raise

    async def _with_reconnect(self, operation, retries: int = 1):
        last_exc = None
        for attempt in range(retries + 1):
            try:
                await self.ensure_connected()
                return await operation()
            except (TelegramAuthError, TelegramAuthRequiredError, TelegramFloodWaitError, TelegramTimeoutError):
                raise
            except ProxyUnavailableError:
                raise
            except Exception as exc:
                last_exc = exc
                if _is_flood(exc):
                    await self._handle_telegram_exception(exc)
                if _is_auth_error(exc):
                    await self._handle_telegram_exception(exc)
                log.warning("Telegram operation failed (%s); reconnecting", type(exc).__name__)
                if attempt < retries:
                    try:
                        await self.reconnect()
                    except Exception:
                        raise
                else:
                    raise
        if last_exc:
            raise last_exc

    def _build_search_text(self, query: str) -> str:
        try:
            return self.search_template.format(query=query)
        except Exception:
            return query

    async def search_bot(self, query: str, max_pages: int, timeout: float, progress=None) -> dict:
        """Send a search query to the verified bot and parse up to max_pages pages."""
        async with self._op_lock:
            return await self._with_reconnect(
                lambda: self._search_bot_inner(query, max_pages, timeout, progress),
                retries=int(self.cfg.get("search", {}).get("max_retries", 2)),
            )

    async def _search_bot_inner(self, query: str, max_pages: int, timeout: float, progress=None) -> dict:
        deadline = time.monotonic() + timeout
        wait_started = time.monotonic()
        after_id = self._last_bot_message_id
        sent = await self._send_with_flood(self._build_search_text(query), deadline)

        def initial_predicate(m):
            text = getattr(m, "message", None) or getattr(m, "text", None) or ""
            if parse_search_message(text):
                return True
            if is_no_results_message(text):
                return True
            return False

        msg = await self._next_bot_message(max(1.0, min(30.0, deadline - time.monotonic())),
                                           initial_predicate, after_id=after_id)
        self._last_bot_message_id = max(self._last_bot_message_id, int(msg.id))
        text = getattr(msg, "message", None) or ""
        releases = list(parse_search_message(text))
        info = parse_offset_info(text)
        total = info.get("total", 0)
        offset = info.get("offset", 0)
        if progress:
            progress("Search page received")
        pages = 1
        seen_keys = {(r.index, r.source, r.magnet_command, r.title_ru) for r in releases}
        used_page_texts = {text}

        while pages < max_pages and time.monotonic() < deadline:
            next_cmd = parse_next_page_command(text)
            next_button = None
            if not next_cmd:
                fresh = await self._refresh_message(msg)
                next_button = self._find_next_button(fresh)
            if not next_cmd and next_button is None:
                break
            if next_cmd:
                after_page_id = self._last_bot_message_id
                try:
                    await self._send_with_flood(next_cmd, deadline)
                except TelegramFloodWaitError:
                    raise
                except Exception as exc:
                    if _is_auth_error(exc):
                        await self._handle_telegram_exception(exc)
                    log.debug("Next-page command failed: %s", type(exc).__name__)
                    break
                try:
                    changed = await self._next_bot_message(
                        max(2.0, min(25.0, deadline - time.monotonic())),
                        lambda m: bool(parse_search_message(getattr(m, "message", "") or "")) or
                        is_no_results_message(getattr(m, "message", "") or ""),
                        after_id=after_page_id,
                    )
                except TelegramTimeoutError:
                    break
                finally:
                    pass
            else:
                fresh = await self._refresh_message(msg)
                old_text = getattr(fresh, "message", None) or ""
                try:
                    peer = await self.client.get_input_entity(self.bot_id)
                    await asyncio.wait_for(
                        self.client(GetBotCallbackAnswerRequest(
                            peer=peer, msg_id=fresh.id, data=next_button.data
                        )),
                        timeout=20.0,
                    )
                except Exception as exc:
                    await self._handle_telegram_exception(exc)
                    log.debug("Next-page callback failed: %s", type(exc).__name__)
                    break
                changed = await self._wait_page_change(fresh.id, old_text,
                                                       max(2.0, min(25.0, deadline - time.monotonic())))
            if changed is None:
                break
            msg = changed
            pages += 1
            new_text = getattr(msg, "message", None) or ""
            if new_text in used_page_texts:
                break
            used_page_texts.add(new_text)
            page_releases = parse_search_message(new_text)
            added = 0
            for r in page_releases:
                key = (r.index, r.source, r.magnet_command, r.title_ru)
                if key not in seen_keys:
                    seen_keys.add(key)
                    releases.append(r)
                    added += 1
            page_info = parse_offset_info(new_text)
            if page_info:
                offset = page_info.get("offset", offset)
                total = page_info.get("total", total)
            text = new_text
            if progress:
                progress("Search page received")
            if added == 0:
                break
            if total and offset + len(page_releases) >= total:
                break
        if not releases and not is_no_results_message(text):
            # Some bots send a short "searching" message first and results later.
            try:
                msg2 = await self._next_bot_message(
                    max(1.0, min(10.0, deadline - time.monotonic())),
                    lambda m: bool(parse_search_message(getattr(m, "message", "") or "")) or
                    is_no_results_message(getattr(m, "message", "") or ""),
                    after_id=self._last_bot_message_id,
                )
                text = getattr(msg2, "message", "") or ""
                releases = list(parse_search_message(text))
                msg = msg2
            except TelegramTimeoutError:
                pass
        return {
            "releases": releases,
            "total": total,
            "pages": pages,
            "no_results": is_no_results_message(text) and not releases,
            "header_text": text[:200],
        }

    async def _refresh_message(self, msg):
        try:
            fresh = await asyncio.wait_for(
                self.client.get_messages(self.bot_id, ids=msg.id), timeout=10.0
            )
            if isinstance(fresh, list):
                fresh = fresh[0] if fresh else msg
            return fresh or msg
        except Exception:
            return msg

    def _find_next_button(self, msg):
        buttons = getattr(msg, "buttons", None) or []
        flat = []
        for row in buttons:
            if isinstance(row, (list, tuple)):
                flat.extend(row)
            else:
                flat.append(row)
        next_re = re.compile(r"(?i)(след|далее|вперёд|вперед|next|›|»|→|➡|показать ещё|показать еще|>|стр\.?\s*\d+)")
        prev_re = re.compile(r"(?i)(назад|пред|prev|‹|«|←|⬅|<)")
        candidates = []
        for b in flat:
            text = str(getattr(b, "text", "") or "")
            data = getattr(b, "data", None)
            if prev_re.search(text):
                continue
            if next_re.search(text) and data:
                candidates.append(b)
        if candidates:
            return candidates[0]
        # Numeric page buttons: pick the smallest page > current if discoverable
        for b in flat:
            text = str(getattr(b, "text", "") or "").strip()
            data = getattr(b, "data", None)
            if data and re.fullmatch(r"\d{1,3}", text):
                candidates.append((int(text), b))
        if candidates:
            candidates.sort(key=lambda x: x[0])
            return candidates[0][1]
        return None

    async def _wait_page_change(self, msg_id: int, old_text: str, timeout: float):
        deadline = time.monotonic() + timeout
        start_last = self._last_bot_message_id
        while time.monotonic() < deadline:
            try:
                fresh = await asyncio.wait_for(
                    self.client.get_messages(self.bot_id, ids=msg_id), timeout=10.0
                )
                if isinstance(fresh, list):
                    fresh = fresh[0] if fresh else None
                new_text = getattr(fresh, "message", "") or ""
                if fresh is not None and new_text and new_text != old_text:
                    self._last_bot_message_id = max(self._last_bot_message_id, int(fresh.id))
                    return fresh
                msgs = await self._messages_latest()
            except Exception as exc:
                if _is_flood(exc) or isinstance(exc, TelegramFloodWaitError):
                    seconds = int(getattr(exc, "seconds", 1) or 1)
                    if seconds + 1 >= deadline - time.monotonic():
                        raise TelegramFloodWaitError(seconds)
                    await asyncio.sleep(seconds + 1)
                    continue
                await self._handle_telegram_exception(exc)
                raise
            newer = [m for m in msgs if not getattr(m, "out", False)
                     and int(getattr(m, "id", 0) or 0) > start_last
                     and parse_search_message(getattr(m, "message", "") or "")]
            if newer:
                newer.sort(key=lambda m: int(getattr(m, "id", 0) or 0))
                m = newer[-1]
                self._last_bot_message_id = max(self._last_bot_message_id, int(m.id))
                return m
            await asyncio.sleep(0.4)
        return None

    async def get_magnet(self, command: str, timeout: float = 30.0) -> str:
        if not re.fullmatch(r"/m_[A-Za-z0-9_-]{3,128}", command or ""):
            raise TelegramBotError("Refusing unexpected bot command")
        async with self._op_lock:
            return await self._with_reconnect(
                lambda: self._get_magnet_inner(command, timeout),
                retries=int(self.cfg.get("search", {}).get("max_retries", 2)),
            )

    @staticmethod
    def _collect_magnet(msg) -> str:
        text = getattr(msg, "message", None) or ""
        magnet = extract_magnet(text)
        if magnet:
            return magnet
        # URLs in text entities
        entities = getattr(msg, "entities", None) or []
        for e in entities:
            url = getattr(e, "url", None)
            if url and "magnet:?" in url:
                return extract_magnet(url)
        # Inline keyboard URL buttons
        markup = getattr(msg, "reply_markup", None)
        rows = getattr(markup, "rows", None) or []
        for row in rows:
            for btn in getattr(row, "buttons", None) or []:
                url = getattr(btn, "url", None)
                if url and "magnet:?" in url:
                    return extract_magnet(url)
        return ""

    async def _get_magnet_inner(self, command: str, timeout: float) -> str:
        deadline = time.monotonic() + timeout
        after_id = self._last_bot_message_id
        sent = await self._send_with_flood(command, deadline)
        self._last_bot_message_id = max(self._last_bot_message_id, int(getattr(sent, "id", 0) or 0))
        while time.monotonic() < deadline:
            try:
                msgs = await self._messages_latest()
            except Exception as exc:
                if _is_flood(exc) or isinstance(exc, TelegramFloodWaitError):
                    seconds = int(getattr(exc, "seconds", 1) or 1)
                    remaining = deadline - time.monotonic()
                    if seconds + 1 >= remaining:
                        raise TelegramFloodWaitError(seconds)
                    log.warning("Telegram FloodWait while waiting for magnet: waiting %ss", seconds + 1)
                    await asyncio.sleep(seconds + 1)
                    continue
                await self._handle_telegram_exception(exc)
                raise
            fresh = [m for m in msgs if int(getattr(m, "id", 0) or 0) > after_id
                     and not getattr(m, "out", False)]
            fresh.sort(key=lambda m: int(getattr(m, "id", 0) or 0))
            for m in fresh:
                self._last_bot_message_id = max(self._last_bot_message_id, int(m.id))
                magnet = self._collect_magnet(m)
                if magnet:
                    return magnet
            await asyncio.sleep(1.0)
        raise TelegramTimeoutError("Magnet link was not received")

    async def authorize(self, code_provider: Callable[[], str],
                        password_provider: Callable[[], str], timeout: float = 120.0) -> None:
        """One-time interactive authorization via a WEB Proxy."""
        if not self.proxies.has_endpoints:
            raise ProxyUnavailableError("no WEB Proxy configured")
        last_exc = None
        for endpoint in self.proxies.candidates():
            client = None
            try:
                client = self._build_client(endpoint)
                await asyncio.wait_for(client.connect(), timeout=self.connection_timeout + 5)
                if not await client.is_user_authorized():
                    await asyncio.wait_for(client.send_code_request(self.phone), timeout=30)
                    signed_in = False
                    for _ in range(3):
                        code = code_provider()
                        try:
                            await asyncio.wait_for(client.sign_in(self.phone, code=code), timeout=30)
                            signed_in = True
                            break
                        except Exception as exc:
                            if type(exc).__name__ == "SessionPasswordNeededError":
                                password = password_provider()
                                await asyncio.wait_for(client.sign_in(password=password), timeout=30)
                                signed_in = True
                                break
                            if type(exc).__name__ in ("PhoneCodeInvalidError", "PhoneCodeExpiredError"):
                                log.warning("Telegram confirmation code was not accepted")
                                continue
                            raise
                    if not signed_in:
                        raise TelegramAuthError("Telegram confirmation code was not accepted")
                if await client.is_user_authorized():
                    me = await asyncio.wait_for(client.get_me(), timeout=15)
                    log.info("Telegram authorized as id=%s", getattr(me, "id", "?"))
                    self.proxies.mark_success(endpoint)
                    await client.disconnect()
                    return
                raise TelegramAuthError("Authorization did not complete")
            except Exception as exc:
                last_exc = exc
                if client is not None:
                    await self._safe_disconnect(client)
                if _is_flood(exc):
                    raise TelegramFloodWaitError(int(getattr(exc, "seconds", 1) or 1))
                if _is_auth_error(exc):
                    raise TelegramAuthError(str(exc))
                log.warning("%s authorization attempt failed", endpoint.label)
        raise ProxyUnavailableError("all WEB Proxy endpoints are unavailable") from last_exc
