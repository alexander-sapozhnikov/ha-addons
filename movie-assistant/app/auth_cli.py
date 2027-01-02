from __future__ import annotations

import asyncio
import getpass
import logging
import os
import sys

from .config import load_config, mask_proxy
from .telegram_client import (
    ProxyUnavailableError,
    TelegramAuthError,
    TelegramAuthRequiredError,
    TelegramFloodWaitError,
    TelegramService,
)


def _code_provider() -> str:
    code = os.environ.get("TG_CODE")
    if code:
        return code.strip()
    return input("Telegram confirmation code: ").strip()


def _password_provider() -> str:
    pwd = os.environ.get("TG_PASSWORD")
    if pwd:
        return pwd
    return getpass.getpass("Telegram 2FA password: ")


async def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("telethon").setLevel(logging.ERROR)
    logging.getLogger("telethon.network.mtprotosender").setLevel(logging.ERROR)
    logging.getLogger("telethon_webproxy").setLevel(logging.ERROR)
    cfg = load_config(os.environ.get("MOVIE_ASSISTANT_CONFIG"))
    tg = cfg.get("telegram", {})
    if not tg.get("api_id") or not tg.get("api_hash") or not tg.get("phone"):
        print("api_id, api_hash and phone must be configured first.")
        sys.exit(2)
    urls = cfg.get("proxy", {}).get("webproxy_urls") or []
    if not urls:
        print("No WEB Proxy endpoints configured.")
        sys.exit(2)
    for i, u in enumerate(urls):
        print(f"Proxy #{i+1}: {mask_proxy(str(u))}")
    service = TelegramService(cfg)
    try:
        await service.authorize(_code_provider, _password_provider)
    except TelegramAuthRequiredError:
        print("Authorization required but could not complete.")
        sys.exit(1)
    except TelegramAuthError as exc:
        print(f"Telegram authorization error: {type(exc).__name__}")
        sys.exit(1)
    except TelegramFloodWaitError as exc:
        print(f"Telegram FloodWait: wait {exc.seconds} seconds and retry.")
        sys.exit(1)
    except ProxyUnavailableError:
        print("All WEB Proxy endpoints are unavailable.")
        sys.exit(1)
    finally:
        await service.disconnect()
    print("Telegram session saved.")


def main():
    asyncio.run(run())


if __name__ == "__main__":
    main()
