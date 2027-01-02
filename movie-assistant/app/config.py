from __future__ import annotations

import copy
import json
import os
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

DEFAULTS: dict[str, Any] = {
    "telegram": {
        "api_id": 0,
        "api_hash": "",
        "phone": "",
        "bot_username": "RutrackerOrgSearchBot",
        "session_path": "/config/telegram",
        "search_template": "{query}",
        "connection_mode": "websocket",
    },
    "proxy": {
        "webproxy_urls": [],
        "connection_timeout": 10,
        "retries_per_proxy": 2,
        "automatic_failover": True,
        "auth_timeout": 10,
    },
    "torrserver": {
        "url": "http://172.30.32.1:8090",
        "username": "",
        "password": "",
    },
    "search": {
        "max_pages": 5,
        "min_seeders": 1,
        "preferred_seeders": 30,
        "timeout_seconds": 90,
        "max_retries": 2,
    },
    "movies": {"max_size_gb": 50},
    "series": {"max_size_gb": 0, "prefer_complete_season": True},
    "quality": {
        "preferred_resolution": "2160p",
        "fallback_resolution": "1080p",
        "minimum_resolution": "720p",
        "prefer_hdr": True,
        "prefer_hdr10_plus": True,
        "prefer_dubbing": True,
        "require_russian_audio": True,
        "prioritize_availability": True,
    },
    "ranking": {
        "availability_weight": 50,
        "video_quality_weight": 25,
        "audio_quality_weight": 15,
        "compatibility_weight": 10,
    },
    "resolver": {
        "enabled": True,
        "entity_id": "ai_task.deepseek_ai_task",
        "timeout_seconds": 6,
        "fail_cooldown": 60,
        "cache_ttl": 86400,
        "pending_ttl": 600,
    },
    "api": {"host": "127.0.0.1", "port": 8787, "token": ""},
    "notifications": {"media_player": "", "notify_service": ""},
    "logging": {"level": "info"},
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def normalize_options(raw: dict) -> dict:
    """Accept both Supervisor flat options and nested test configs."""
    if not isinstance(raw, dict):
        return {}
    if any(isinstance(v, dict) for v in raw.values()):
        return raw
    known = {"telegram", "proxy", "torrserver", "search", "movies", "series",
             "quality", "ranking", "resolver", "api", "notifications", "logging"}
    out: dict = {}
    for key, value in raw.items():
        if "_" not in key:
            continue
        section, sub = key.split("_", 1)
        if section not in known:
            continue
        out.setdefault(section, {})[sub] = value
    return out


def load_config(path: str | None = None) -> dict:
    candidates = []
    if path:
        candidates.append(path)
    if os.environ.get("MOVIE_ASSISTANT_CONFIG"):
        candidates.append(os.environ["MOVIE_ASSISTANT_CONFIG"])
    candidates.extend(["/data/options.json", "/config/options.json"])
    loaded: dict = {}
    for p in candidates:
        if p and os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    loaded = normalize_options(json.load(f))
                break
            except Exception:
                continue
    return deep_merge(DEFAULTS, loaded)


def parse_webproxy_url(value: str) -> tuple[str, str] | None:
    """Parse a t.me/webproxy link, tg://proxy link or 'host:secret' pair.

    Returns (host, secret_hex) or None. Never logs the raw value.
    """
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.startswith(("http://", "https://", "tg://")):
        try:
            u = urlparse(raw)
            q = parse_qs(u.query)
            host = (q.get("server") or [""])[0].strip()
            secret = (q.get("secret") or [""])[0].strip()
            if host and secret and re.fullmatch(r"[0-9a-fA-F]{16,64}", secret):
                if not secret.lower().startswith("dd"):
                    secret = "dd" + secret
                return host, secret
        except Exception:
            return None
        return None
    # host:secret
    if ":" in raw:
        host, secret = raw.split(":", 1)
        host, secret = host.strip(), secret.strip()
        if host and re.fullmatch(r"[0-9a-fA-F]{16,64}", secret):
            if not secret.lower().startswith("dd"):
                secret = "dd" + secret
            return host, secret
    return None


def mask_proxy(value: str) -> str:
    parsed = parse_webproxy_url(value)
    if parsed:
        return "WEB Proxy (configured, secret=***)"
    return "WEB Proxy (invalid)"
