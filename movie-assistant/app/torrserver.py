from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from typing import Any, Optional

import aiohttp

from .models import Release, SearchRequest
from .titles import normalize_text, tokens, parse_title_part

log = logging.getLogger(__name__)


class TorrServerError(Exception):
    pass


def infohash_from_magnet(magnet: str) -> str:
    m = re.search(r"xt=urn:btih:([A-Za-z0-9]+)", magnet or "", re.I)
    if not m:
        return ""
    raw = m.group(1)
    if len(raw) == 40 and re.fullmatch(r"[0-9a-fA-F]{40}", raw):
        return raw.lower()
    if len(raw) == 32:
        try:
            return base64.b32decode(raw.upper()).hex().lower()
        except Exception:
            return ""
    return ""


def _seasons_from_text(text: str) -> set[int]:
    out: set[int] = set()
    low = (text or "").lower()
    if "все сезон" in low:
        out.update(range(1, 100))
    for m in re.finditer(r"(?i)(?:сезон[ыа]?|сезоны)\s*:?\s*(\d{1,2})(?:\s*[-–—]\s*(\d{1,2}))?", text or ""):
        a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else a
        out.update(range(a, b + 1))
    for m in re.finditer(r"(?i)(\d{1,2})(?:\s*[-–—]\s*(\d{1,2}))?\s*сезон", text or ""):
        a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else a
        out.update(range(a, b + 1))
    for m in re.finditer(r"(?i)\bS(\d{1,2})(?:\s*[-–—]\s*S?(\d{1,2}))?\b", text or ""):
        a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else a
        out.update(range(a, b + 1))
    return out


def _year_from_text(text: str) -> Optional[int]:
    m = re.search(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)", text or "")
    return int(m.group(1)) if m else None


def _title_contains(query: str, corpus: str) -> bool:
    q = tokens(query)
    if not q:
        return False
    hay = set(tokens(corpus))
    matched = 0
    for tok in q:
        if tok in hay:
            matched += 1
            continue
        if len(tok) >= 4 and any(len(t) >= 4 and (t.startswith(tok) or tok.startswith(t)) for t in hay):
            matched += 1
    return matched / len(q) >= 0.8


class TorrServerClient:
    def __init__(self, cfg: dict, session: Optional[aiohttp.ClientSession] = None):
        tc = cfg.get("torrserver", {})
        self.url = str(tc.get("url") or "http://172.30.32.1:8090").rstrip("/")
        self.username = str(tc.get("username") or "")
        self.password = str(tc.get("password") or "")
        self._session = session
        self._own_session = session is None
        self._auth = None
        if self.username:
            import base64 as _b64
            token = _b64.b64encode(f"{self.username}:{self.password}".encode()).decode()
            self._auth = f"Basic {token}"

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
            self._own_session = True
        return self._session

    async def close(self):
        if self._own_session and self._session and not self._session.closed:
            await self._session.close()

    async def _post(self, payload: dict, timeout: float = 10.0) -> Any:
        session = await self._get_session()
        headers = {"Content-Type": "application/json"}
        if self._auth:
            headers["Authorization"] = self._auth
        try:
            async with session.post(self.url + "/torrents", json=payload, headers=headers,
                                    timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    raise TorrServerError(f"HTTP {resp.status}: {text[:200]}")
                if not text.strip():
                    return None
                return json.loads(text)
        except TorrServerError:
            raise
        except Exception as exc:
            raise TorrServerError(str(exc)) from exc

    async def ping(self) -> bool:
        try:
            await self._post({"action": "list"}, timeout=5.0)
            return True
        except Exception:
            return False

    async def list_torrents(self) -> list[dict]:
        data = await self._post({"action": "list"}, timeout=15.0)
        if isinstance(data, list):
            return data
        return []

    async def get_torrent(self, infohash: str) -> Optional[dict]:
        try:
            data = await self._post({"action": "get", "hash": infohash}, timeout=10.0)
            return data if isinstance(data, dict) else None
        except TorrServerError:
            return None

    @staticmethod
    def _corpus(t: dict) -> str:
        parts = [str(t.get("title") or ""), str(t.get("name") or "")]
        data = t.get("data")
        if isinstance(data, str) and data:
            try:
                obj = json.loads(data)
                files = obj.get("TorrServer", {}).get("Files", [])
                for f in files:
                    parts.append(str(f.get("path") or ""))
            except Exception:
                parts.append(data[:1000])
        return " ".join(parts)

    async def find_duplicate(self, req: SearchRequest, magnet: str) -> tuple[bool, Optional[dict], str]:
        """Return (is_duplicate, existing_torrent, reason)."""
        ih = infohash_from_magnet(magnet)
        torrents = await self.list_torrents()
        for t in torrents:
            if ih and str(t.get("hash") or "").lower() == ih:
                return True, t, "infohash"
        for t in torrents:
            corpus = self._corpus(t)
            if not _title_contains(req.query, corpus):
                continue
            ex_year = _year_from_text(corpus)
            if req.year and ex_year and req.year != ex_year:
                continue
            if req.type == "movie":
                _, q_part = parse_title_part(req.query)
                _, ex_part = parse_title_part(corpus)
                if q_part is None and ex_part is not None and ex_part > 1:
                    continue
                if q_part is not None:
                    if ex_part is None and q_part != 1:
                        continue
                    if ex_part is not None and ex_part != q_part:
                        continue
            if req.type == "series":
                seasons = _seasons_from_text(corpus)
                if req.season is not None:
                    if req.season in seasons:
                        return True, t, "series_season"
                elif seasons or "сериал" in corpus.lower() or req.season is None:
                    return True, t, "series"
            else:
                return True, t, "movie"
        return False, None, ""

    async def add_torrent(self, magnet: str, title: str, category: str = "") -> dict:
        if not magnet.startswith("magnet:?") or not infohash_from_magnet(magnet):
            raise TorrServerError("invalid magnet link")
        payload = {
            "action": "add",
            "link": magnet,
            "title": title,
            "category": category,
            "save_to_db": True,
        }
        data = await self._post(payload, timeout=20.0)
        if not isinstance(data, dict) or not data.get("hash"):
            raise TorrServerError("unexpected TorrServer response")
        return data


def format_title(req: SearchRequest, release: Release) -> str:
    base = (release.title_ru or release.title_orig or req.query).strip(" -–—/")
    base = re.sub(r"\s*/\s*$", "", base)
    base = re.sub(r"\s+", " ", base)
    year = release.year
    if release.resolution == "2160p":
        q = "4K"
        if release.hdr and release.hdr != "SDR":
            q += " " + release.hdr.replace(" (HDR10)", "")
    elif release.resolution:
        q = release.resolution
    else:
        q = ""
    if req.type == "movie":
        parts = [base]
        if year:
            parts.append(f"({year})")
        if q:
            parts.append(f"[{q}]")
        return " ".join(parts)
    # series
    s = release.season_start
    e = release.season_end or s
    if s is None:
        season_txt = ""
    elif e and e > s:
        season_txt = f"Сезоны {s}–{e}"
    else:
        season_txt = f"Сезон {s}"
    if req.episode is not None:
        season_txt = f"Сезон {req.season or s}, Серия {req.episode}"
        if e and s and e > s:
            season_txt = f"Сезон {req.season or s}, Серия {req.episode}"
    parts = [base]
    if year and not season_txt:
        parts.append(f"({year})")
    if season_txt:
        parts.append("— " + season_txt)
    if q:
        parts.append(f"[{q}]")
    return " ".join(parts)
