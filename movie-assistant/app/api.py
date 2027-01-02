from __future__ import annotations

import logging
import re
from typing import Optional

from aiohttp import web

from .models import SearchRequest
from .search import SearchService

log = logging.getLogger(__name__)


def _valid_query(query: str) -> bool:
    if not isinstance(query, str):
        return False
    q = query.strip()
    if not q or len(q) > 200:
        return False
    if re.search(r"[\x00-\x1f\x7f]", q):
        return False
    return True


def _parse_int(value, name: str, lo: int, hi: int) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except Exception:
        raise ValueError(f"invalid {name}")
    if not (lo <= n <= hi):
        raise ValueError(f"invalid {name}")
    return n


class MovieAssistantAPI:
    def __init__(self, cfg: dict, service: SearchService, telegram, torr):
        self.cfg = cfg
        self.service = service
        self.telegram = telegram
        self.torr = torr
        self.token = str(cfg.get("api", {}).get("token") or "")

    def _authorized(self, request: web.Request) -> bool:
        if not self.token:
            return True
        supplied = request.headers.get("X-API-Token", "")
        if not supplied:
            auth = request.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
        return supplied == self.token

    async def health(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        connected = bool(self.telegram.client is not None and self.telegram.client.is_connected())
        return web.json_response({
            "status": "ok",
            "telegram_connected": connected,
            "telegram_bot": self.telegram.bot_username,
            "webproxies_configured": len(self.telegram.proxies.endpoints),
            "active_proxy": self.telegram.proxies.active.label if self.telegram.proxies.active else None,
            "queue_size": self.service.queue.qsize(),
        })

    async def search(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "invalid payload"}, status=400)
        ctype = str(body.get("type") or "").strip().lower()
        if ctype not in ("movie", "series"):
            return web.json_response({"error": "type must be movie or series"}, status=400)
        query = body.get("query")
        if not _valid_query(query):
            return web.json_response({"error": "invalid query"}, status=400)
        try:
            season = _parse_int(body.get("season"), "season", 1, 100)
            episode = _parse_int(body.get("episode"), "episode", 1, 2000)
            year = _parse_int(body.get("year"), "year", 1888, 2100)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if ctype == "movie":
            season = None
            episode = None
        req = SearchRequest(
            type=ctype,
            query=str(query).strip(),
            season=season,
            episode=episode,
            year=year,
            source_device=str(body.get("source_device") or "")[:120],
        )
        request_id, duplicate = self.service.submit(req)
        log.info("%s search accepted", "Movie" if ctype == "movie" else "Series")
        return web.json_response({"status": "accepted", "request_id": request_id}, status=202)

    async def clarify(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "invalid payload"}, status=400)
        answer = body.get("answer")
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 200 or re.search(r"[\x00-\x1f\x7f]", answer):
            return web.json_response({"error": "invalid answer"}, status=400)
        result = await self.service.handle_clarification(answer.strip())
        status = 202 if result.get("status") == "accepted" else 200
        return web.json_response(result, status=status)

    async def result(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        rid = request.match_info.get("request_id", "")
        res = self.service.get_result(rid)
        if not res:
            return web.json_response({"error": "not found"}, status=404)
        return web.json_response(res)

    async def index(self, request: web.Request) -> web.Response:
        return web.json_response({"service": "movie-assistant", "status": "ok"})

    def build_app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024)
        app.router.add_get("/", self.index)
        app.router.add_get("/health", self.health)
        app.router.add_post("/search", self.search)
        app.router.add_post("/clarify", self.clarify)
        app.router.add_get("/result/{request_id}", self.result)
        return app
