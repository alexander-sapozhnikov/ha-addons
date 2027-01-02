from __future__ import annotations

import asyncio
import logging
import signal
import sys

from aiohttp import web

from .api import MovieAssistantAPI
from .config import load_config, mask_proxy
from .search import SearchService
from .resolver import QueryResolver
from .telegram_client import (
    ProxyUnavailableError,
    TelegramAuthError,
    TelegramAuthRequiredError,
    TelegramFloodWaitError,
    TelegramService,
)
from .torrserver import TorrServerClient

log = logging.getLogger("movie_assistant")


def configure_logging(cfg: dict):
    level_name = str(cfg.get("logging", {}).get("level", "info")).upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("telethon").setLevel(logging.ERROR)
    logging.getLogger("telethon.network.mtprotosender").setLevel(logging.ERROR)
    logging.getLogger("telethon_webproxy").setLevel(logging.ERROR)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


async def connection_keeper(telegram: TelegramService, stop_event: asyncio.Event):
    backoff = 5.0
    while not stop_event.is_set():
        try:
            client_ok = telegram.client is not None and telegram.client.is_connected()
            if not client_ok:
                await telegram.connect()
                backoff = 5.0
            else:
                # keepalive check without stealing the operation lock
                await asyncio.sleep(10)
                continue
        except TelegramAuthRequiredError:
            log.error("Telegram session is not authorized. Run the one-time auth CLI and restart the add-on.")
            await asyncio.sleep(60)
            continue
        except TelegramAuthError:
            log.error("Telegram authorization error. Fix credentials/session and restart the add-on.")
            await asyncio.sleep(60)
            continue
        except TelegramFloodWaitError as exc:
            wait = max(5, exc.seconds)
            log.warning("Telegram FloodWait: waiting %ss", wait)
            await asyncio.sleep(min(wait, 300))
            continue
        except ProxyUnavailableError:
            log.warning("All WEB Proxy endpoints are unavailable; retrying in %.0fs", backoff)
        except Exception as exc:
            log.warning("Telegram connection error (%s); retrying in %.0fs", type(exc).__name__, backoff)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=backoff)
            break
        except asyncio.TimeoutError:
            pass
        backoff = min(60.0, backoff * 1.5)


async def run():
    cfg = load_config()
    configure_logging(cfg)

    log.info("Movie Assistant starting")
    tg_cfg = cfg.get("telegram", {})
    if not tg_cfg.get("api_id") or not tg_cfg.get("api_hash"):
        log.warning("Telegram api_id/api_hash are not configured yet")
    if not tg_cfg.get("phone"):
        log.warning("Telegram phone is not configured yet")
    urls = cfg.get("proxy", {}).get("webproxy_urls") or []
    if urls:
        for i, u in enumerate(urls):
            log.info("Configured proxy #%d: %s", i + 1, mask_proxy(str(u)))
    else:
        log.warning("No WEB Proxy endpoints configured")

    telegram = TelegramService(cfg)
    torr = TorrServerClient(cfg)
    resolver = QueryResolver(cfg)
    service = SearchService(cfg, telegram, torr, resolver)
    api = MovieAssistantAPI(cfg, service, telegram, torr)
    app = api.build_app()

    stop_event = asyncio.Event()

    def _signal_handler():
        log.info("Shutdown signal received")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _signal_handler)
        except NotImplementedError:
            pass

    await service.start()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    host = str(cfg.get("api", {}).get("host") or "127.0.0.1")
    port = int(cfg.get("api", {}).get("port") or 8787)
    site = web.TCPSite(runner, host, port)
    await site.start()
    log.info("Local API listening on %s:%d", host, port)

    keeper = asyncio.create_task(connection_keeper(telegram, stop_event), name="telegram-keeper")

    await stop_event.wait()
    keeper.cancel()
    try:
        await keeper
    except (asyncio.CancelledError, Exception):
        pass
    await runner.cleanup()
    await service.stop()
    await resolver.close()
    await telegram.disconnect()
    await torr.close()
    log.info("Movie Assistant stopped")


def main():
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
