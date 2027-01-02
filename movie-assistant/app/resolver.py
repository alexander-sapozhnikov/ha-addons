from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Optional

import aiohttp

from .models import SearchRequest

log = logging.getLogger(__name__)


@dataclass
class ResolveResult:
    action: str  # search / clarify / reject / fallback
    type: str
    query: str = ""
    year: Optional[int] = None
    season: Optional[int] = None
    episode: Optional[int] = None
    question: str = ""
    source: str = "deepseek"  # deepseek / cache / fallback
    reason: str = ""


def _clean_text(value, limit: int = 300) -> str:
    if value is None:
        return ""
    text = str(value).strip().strip('"').strip("«»").strip()
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _parse_year(value) -> Optional[int]:
    text = _clean_text(value, 20)
    m = re.search(r"\b(18\d{2}|19\d{2}|20\d{2}|2100)\b", text)
    if not m:
        return None
    y = int(m.group(1))
    return y if 1888 <= y <= 2100 else None


def _parse_small_int(value, lo: int, hi: int) -> Optional[int]:
    text = _clean_text(value, 20)
    m = re.search(r"\d+", text)
    if not m:
        return None
    try:
        n = int(m.group(0))
    except Exception:
        return None
    return n if lo <= n <= hi else None


class QueryResolver:
    """Resolve a fuzzy user request into a concrete movie/series title.

    Uses Home Assistant's existing DeepSeek AI Task entity through the Core
    REST API. Never sees or chooses torrents; on failure it returns a
    deterministic fallback result so the regular search can continue.
    """

    def __init__(self, cfg: dict, session: Optional[aiohttp.ClientSession] = None):
        rc = cfg.get("resolver", {})
        self.enabled = bool(rc.get("enabled", True))
        self.entity_id = str(rc.get("entity_id") or "ai_task.deepseek_ai_task")
        self.timeout = float(rc.get("timeout_seconds", 6) or 6)
        self.fail_cooldown = float(rc.get("fail_cooldown", 60) or 60)
        self.cache_ttl = float(rc.get("cache_ttl", 86400) or 86400)
        self.pending_ttl = float(rc.get("pending_ttl", 600) or 600)
        self.api_url = os.environ.get("MOVIE_ASSISTANT_HA_API", "http://supervisor/core/api")
        self.token = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HASSIO_TOKEN") or ""
        self._session = session
        self._own_session = session is None
        self._cache: dict[str, tuple[float, ResolveResult]] = {}
        self._fail_until = 0.0
        self._fail_count = 0
        self._last_error = ""

    async def close(self):
        if self._own_session and self._session and not self._session.closed:
            await self._session.close()

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
            self._own_session = True
        return self._session

    @staticmethod
    def _cache_key(req: SearchRequest) -> str:
        return f"{req.type}|{req.query.strip().lower()}|{req.season}|{req.episode}"

    def _instructions(self, req: SearchRequest, followup: Optional[dict] = None) -> str:
        parts = [
            "Ты помощник по поиску фильмов и сериалов в Home Assistant.",
            "По фразе пользователя определи, что именно он хочет найти.",
            "Верни JSON с полями action, type, query, year, season, episode, question.",
            "action=search — если название определено достаточно уверенно.",
            "action=clarify — если фраза неоднозначна и нужен один короткий уточняющий вопрос на русском.",
            "action=reject — если это вообще не запрос фильма или сериала.",
            "type — movie или series.",
            "query — точное русское название фильма/сериала (или пустая строка).",
            "Если пользователь называет номер части франшизы (например «пятая часть Гарри Поттера»), "
            "обязательно определи точное название этой части и год выпуска.",
            "year — год выпуска четырьмя цифрами, если известен, иначе пустая строка.",
            "season — номер сезона для сериала или пустая строка.",
            "episode — номер серии для сериала или пустая строка.",
            "question — уточняющий вопрос при action=clarify, иначе пустая строка.",
            "Не выбирай торренты, раздачи, сиды, размер, озвучку. Не выдумывай наличие фильма в библиотеке.",
            f"Тип контента из голосовой команды: {req.type}.",
        ]
        if req.season is not None:
            parts.append(f"Пользователь уже указал сезон: {req.season}.")
        if req.episode is not None:
            parts.append(f"Пользователь уже указал серию: {req.episode}.")
        if followup:
            parts.append(f"Предыдущий запрос пользователя: «{followup.get('original', '')}».")
            if followup.get("question"):
                parts.append(f"Ты задал уточняющий вопрос: «{followup['question']}».")
            parts.append(f"Ответ пользователя: «{followup.get('answer', '')}».")
        parts.append(f"Фраза пользователя: «{req.query}».")
        parts.append("Ответ только одним JSON-объектом без markdown.")
        return " ".join(parts)

    @staticmethod
    def _structure() -> dict:
        return {
            "action": {"selector": {"text": {}}, "description": "search, clarify или reject", "required": True},
            "type": {"selector": {"text": {}}, "description": "movie или series", "required": True},
            "query": {"selector": {"text": {}}, "description": "точное название или пустая строка", "required": True},
            "year": {"selector": {"text": {}}, "description": "год выпуска или пустая строка", "required": True},
            "season": {"selector": {"text": {}}, "description": "сезон или пустая строка", "required": True},
            "episode": {"selector": {"text": {}}, "description": "серия или пустая строка", "required": True},
            "question": {"selector": {"text": {}}, "description": "уточняющий вопрос или пустая строка", "required": True},
        }

    async def _call_ai_task(self, instructions: str) -> dict:
        session = self._get_session()
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        payload = {
            "entity_id": self.entity_id,
            "task_name": "movie_query_resolver",
            "instructions": instructions,
            "structure": self._structure(),
        }
        async with session.post(
            self.api_url + "/services/ai_task/generate_data?return_response",
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=self.timeout),
        ) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise RuntimeError(f"ai_task HTTP {resp.status}")
            body = __import__("json").loads(text)
        data = ((body or {}).get("service_response") or {}).get("data")
        if not isinstance(data, dict):
            raise RuntimeError("ai_task returned no data")
        return data

    def _fallback(self, req: SearchRequest, reason: str) -> ResolveResult:
        return ResolveResult(
            action="fallback", type=req.type, query=req.query,
            year=req.year, season=req.season, episode=req.episode,
            source="fallback", reason=reason,
        )

    def _record_failure(self, reason: str):
        self._fail_count += 1
        self._last_error = reason
        self._fail_until = time.monotonic() + self.fail_cooldown
        log.warning("DeepSeek resolver unavailable (%s); fallback to deterministic search", reason)

    def _record_success(self):
        self._fail_count = 0
        self._fail_until = 0.0
        self._last_error = ""

    def _validate(self, req: SearchRequest, data: dict) -> ResolveResult:
        action = _clean_text(data.get("action"), 20).lower()
        if action not in ("search", "clarify", "reject"):
            raise ValueError("invalid action")
        ctype = req.type if req.type in ("movie", "series") else "movie"
        if action == "reject":
            return ResolveResult(
                action="reject", type=ctype, query="", question="Уточните, пожалуйста, какой фильм или сериал вы хотите найти.",
                source="deepseek",
            )
        query = _clean_text(data.get("query"), 200)
        year = _parse_year(data.get("year"))
        season = req.season
        episode = req.episode
        if ctype == "series":
            if season is None:
                season = _parse_small_int(data.get("season"), 1, 100)
            if episode is None:
                episode = _parse_small_int(data.get("episode"), 1, 2000)
        if action == "clarify":
            question = _clean_text(data.get("question"), 300)
            if not question:
                question = "Уточните, пожалуйста, какой именно фильм или сериал вы имеете в виду?"
            return ResolveResult(
                action="clarify", type=ctype, query=query, year=year,
                season=season, episode=episode, question=question, source="deepseek",
            )
        if not query:
            return ResolveResult(
                action="clarify", type=ctype, query="", year=year,
                season=season, episode=episode,
                question="Уточните, пожалуйста, точное название фильма или сериала.",
                source="deepseek",
            )
        return ResolveResult(
            action="search", type=ctype, query=query, year=year,
            season=season, episode=episode, source="deepseek",
        )

    async def resolve(self, req: SearchRequest, followup: Optional[dict] = None) -> ResolveResult:
        if not self.enabled:
            return self._fallback(req, "disabled")
        if not self.token:
            return self._fallback(req, "no_homeassistant_token")
        key = self._cache_key(req)
        now = time.monotonic()
        if not followup and key in self._cache:
            expires, cached = self._cache[key]
            if expires > now:
                return ResolveResult(**{**cached.__dict__, "source": "cache"})
            self._cache.pop(key, None)
        if not followup and now < self._fail_until:
            return self._fallback(req, "circuit_open")
        try:
            data = await asyncio.wait_for(
                self._call_ai_task(self._instructions(req, followup)),
                timeout=self.timeout + 1.0,
            )
            result = self._validate(req, data)
            self._record_success()
            if result.action == "search":
                self._cache[key] = (now + self.cache_ttl, result)
            log.info("Resolver: DeepSeek -> action=%s query=%s year=%s",
                     result.action, result.query or "-", result.year or "-")
            return result
        except asyncio.TimeoutError:
            self._record_failure("timeout")
            return self._fallback(req, "timeout")
        except Exception as exc:
            reason = type(exc).__name__
            if "HTTP" in str(exc):
                reason = str(exc)[:80]
            self._record_failure(reason)
            return self._fallback(req, reason)
