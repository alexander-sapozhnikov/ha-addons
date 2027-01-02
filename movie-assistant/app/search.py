from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections import OrderedDict
from typing import Any, Optional

import aiohttp

from .models import Release, SearchRequest
from .ranking import clean_query, rank_releases
from .resolver import QueryResolver
from .titles import has_unresolved_ordinal
from .telegram_client import (
    ProxyUnavailableError,
    TelegramAuthError,
    TelegramAuthRequiredError,
    TelegramFloodWaitError,
    TelegramTimeoutError,
    TelegramService,
)
from .torrserver import TorrServerClient, TorrServerError, format_title, infohash_from_magnet

log = logging.getLogger(__name__)

_ORDINALS = {
    1: "Первый", 2: "Второй", 3: "Третий", 4: "Четвёртый", 5: "Пятый",
    6: "Шестой", 7: "Седьмой", 8: "Восьмой", 9: "Девятый", 10: "Десятый",
    11: "Одиннадцатый", 12: "Двенадцатый", 13: "Тринадцатый", 14: "Четырнадцатый",
    15: "Пятнадцатый", 16: "Шестнадцатый", 17: "Семнадцатый", 18: "Восемнадцатый",
    19: "Девятнадцатый", 20: "Двадцатый",
}


_VAGUE_RE = None


def _looks_vague(text: str) -> bool:
    low = (text or "").lower()
    patterns = (
        "в котором", "в которой", "где был", "где была", "про то как", "тот фильм",
        "такой фильм", "из netflix", "нетфликс", "netflix", "грустн", "смешн",
        "с участием", "с тем акт", "с той актрис", "не помню", "какой-то фильм",
        "какой то фильм", "пятая часть", "пятый фильм", "второй фильм",
    )
    return has_unresolved_ordinal(text) or any(x in low for x in patterns)


class SearchService:
    def __init__(self, cfg: dict, telegram: TelegramService, torr: TorrServerClient,
                 resolver: Optional[QueryResolver] = None):
        self.cfg = cfg
        self.telegram = telegram
        self.torr = torr
        self.resolver = resolver or QueryResolver(cfg)
        self._pending: Optional[dict] = None
        self.queue: asyncio.Queue = asyncio.Queue()
        self.active_keys: set[str] = set()
        self.queued_ids: dict[str, str] = {}
        self.results: "OrderedDict[str, dict]" = OrderedDict()
        self._worker_task: Optional[asyncio.Task] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._stopped = False

    async def start(self):
        self._session = aiohttp.ClientSession()
        self._worker_task = asyncio.create_task(self._worker(), name="search-worker")

    async def stop(self):
        self._stopped = True
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except (asyncio.CancelledError, Exception):
                pass
        if self._session and not self._session.closed:
            await self._session.close()
        await self.resolver.close()

    @staticmethod
    def _key(req: SearchRequest) -> str:
        return f"{req.type}|{req.query.lower()}|{req.season}|{req.episode}"

    def get_result(self, request_id: str) -> Optional[dict]:
        return self.results.get(request_id)

    def submit(self, req: SearchRequest) -> tuple[str, bool]:
        req = req.normalized()
        if not req.resolved:
            self._pending = None
        key = self._key(req)
        if key in self.active_keys:
            existing = self.queued_ids.get(key) or ""
            log.info("Search already in progress, ignoring duplicate")
            req.request_id = existing or uuid.uuid4().hex[:16]
            msg = ("Я уже ищу этот фильм." if req.type == "movie" else "Я уже ищу этот сериал.")
            res = self._result(req, "already_searching", message=msg)
            self.results[res["request_id"]] = res
            try:
                asyncio.create_task(self._emit(res))
            except RuntimeError:
                pass
            return existing, True
        request_id = uuid.uuid4().hex[:16]
        req.request_id = request_id
        self.active_keys.add(key)
        self.queued_ids[key] = request_id
        log.info("%s search accepted (id=%s)", "Movie" if req.type == "movie" else "Series", request_id)
        self.queue.put_nowait((key, req))
        return request_id, False

    def _store_pending(self, req: SearchRequest, question: str, result=None):
        ttl = float(self.cfg.get("resolver", {}).get("pending_ttl", 600) or 600)
        self._pending = {
            "req": SearchRequest(type=req.type, query=req.query, season=req.season,
                                 episode=req.episode, year=req.year, source_device=req.source_device),
            "question": question,
            "candidate_query": getattr(result, "query", "") if result is not None else "",
            "candidate_year": getattr(result, "year", None) if result is not None else None,
            "expires": time.monotonic() + ttl,
        }

    @staticmethod
    def _with_hint(question: str) -> str:
        q = (question or "").strip()
        hint = "Если это он, скажите: «да, тот самый». Если нет — «нет, другой фильм»."
        if hint.lower() in q.lower():
            return q
        return (q + " " + hint).strip()

    async def handle_clarification(self, answer: str) -> dict:
        pending = self._pending
        self._pending = None
        if not pending or pending.get("expires", 0) < time.monotonic():
            req = SearchRequest(type="movie", query="", request_id=uuid.uuid4().hex[:16])
            res = self._result(req, "clarify", message="Сейчас нечего уточнять.")
            self.results[res["request_id"]] = res
            await self._emit(res)
            return {"status": "no_pending"}
        req: SearchRequest = pending["req"]
        low = (answer or "").lower()
        deny = any(x in low for x in ("нет", "не тот", "не та", "не это", "другой", "другая", "другое", "неправильно"))
        confirm = any(x in low for x in ("да", "верно", "именно", "тот самый", "та самая", "это он", "это она"))
        if deny and not confirm:
            res = self._result(req, "clarify", message="Хорошо. Назовите точное название фильма или сериала.")
            res["request_id"] = uuid.uuid4().hex[:16]
            self.results[res["request_id"]] = res
            await self._emit(res)
            return {"status": "clarify", "request_id": res["request_id"]}
        follow_answer = "да, тот самый" if confirm else answer
        rr = await self.resolver.resolve(req, followup={
            "original": req.query,
            "question": pending.get("question", ""),
            "answer": follow_answer,
        })
        if rr.action == "search":
            resolved = SearchRequest(
                type=req.type, query=rr.query, year=rr.year or req.year,
                season=rr.season if rr.season is not None else req.season,
                episode=rr.episode if rr.episode is not None else req.episode,
                resolved=True,
            )
            rid, dup = self.submit(resolved)
            return {"status": "accepted", "request_id": rid}
        if rr.action == "clarify":
            q = self._with_hint(rr.question)
            self._store_pending(req, rr.question, rr)
            res = self._result(req, "clarify", message=q)
            res["request_id"] = uuid.uuid4().hex[:16]
            self.results[res["request_id"]] = res
            await self._emit(res)
            return {"status": "clarify", "request_id": res["request_id"]}
        # DeepSeek unavailable during follow-up: use the candidate proposed earlier.
        if pending.get("candidate_query"):
            resolved = SearchRequest(
                type=req.type, query=pending["candidate_query"], year=pending.get("candidate_year") or req.year,
                season=req.season, episode=req.episode, resolved=True,
            )
            rid, dup = self.submit(resolved)
            return {"status": "accepted", "request_id": rid}
        res = self._result(req, "resolver_unavailable",
                           message="Сервис уточнения временно недоступен. Назовите точное название фильма или сериала.")
        res["request_id"] = uuid.uuid4().hex[:16]
        self.results[res["request_id"]] = res
        await self._emit(res)
        return {"status": "clarify", "request_id": res["request_id"]}

    async def _worker(self):
        while not self._stopped:
            try:
                key, req = await self.queue.get()
            except asyncio.CancelledError:
                break
            started = time.monotonic()
            try:
                timeout = float(self.cfg.get("search", {}).get("timeout_seconds", 90) or 90)
                result = await asyncio.wait_for(self._process(req), timeout=max(10.0, timeout))
            except asyncio.TimeoutError:
                log.warning("Search timed out (id=%s)", req.request_id)
                result = self._result(req, "timeout", message="Не удалось завершить поиск. Попробуй позже.")
            except ProxyUnavailableError:
                log.warning("All WEB Proxy endpoints unavailable")
                result = self._result(req, "proxy_unavailable", message="Сервис поиска временно недоступен.")
            except (TelegramAuthRequiredError, TelegramAuthError):
                log.error("Telegram authorization required or invalid")
                result = self._result(req, "auth_required", message="Сервис поиска временно недоступен.")
            except TelegramFloodWaitError as exc:
                log.warning("Telegram FloodWait: %ss", exc.seconds)
                result = self._result(req, "timeout", message="Не удалось завершить поиск. Попробуй позже.")
            except TelegramTimeoutError:
                log.warning("Telegram response timeout (id=%s)", req.request_id)
                result = self._result(req, "timeout", message="Не удалось завершить поиск. Попробуй позже.")
            except Exception as exc:
                log.exception("Search failed: %s", type(exc).__name__)
                result = self._result(req, "error", message="Не удалось завершить поиск. Попробуй позже.")
            finally:
                self.active_keys.discard(key)
                self.queued_ids.pop(key, None)
                self.queue.task_done()
            result["duration_seconds"] = round(time.monotonic() - started, 2)
            self.results[result["request_id"]] = result
            while len(self.results) > 200:
                self.results.popitem(last=False)
            log.info("Search completed in %.1f seconds (id=%s, status=%s)",
                     result["duration_seconds"], result["request_id"], result["status"])
            await self._emit(result)

    def _result(self, req: SearchRequest, status: str, *, message: str,
                release: Optional[Release] = None, title: str = "") -> dict:
        res = {
            "request_id": req.request_id,
            "status": status,
            "type": req.type,
            "title": title or (release.title if release else req.query),
            "year": release.year if release else req.year,
            "quality": (release.resolution if release else "") or "",
            "size_gb": round(release.size_gb, 2) if release else None,
            "seeders": release.seeders if release else None,
            "season": req.season,
            "episode": req.episode,
            "message": message,
            "source_device": req.source_device,
            "media_player": str(self.cfg.get("notifications", {}).get("media_player") or ""),
            "notify_service": str(self.cfg.get("notifications", {}).get("notify_service") or ""),
            "timestamp": int(time.time()),
        }
        return res

    async def _emit(self, result: dict):
        log.info("Result: status=%s message=%s", result["status"], result["message"])
        token = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HASSIO_TOKEN")
        if not token or not self._session or self._session.closed:
            if not token:
                log.warning("SUPERVISOR_TOKEN is not available; HA event was not sent")
            return
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            async with self._session.post(
                "http://supervisor/core/api/events/movie_assistant_result",
                json=result, headers=headers, timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status >= 400:
                    log.warning("HA event failed with HTTP %s", resp.status)
        except Exception as exc:
            log.warning("HA event delivery failed: %s", type(exc).__name__)

    async def _process(self, req: SearchRequest) -> dict:
        started = time.monotonic()
        original_query = req.query
        resolver_source = "skipped"
        if not req.resolved and self.resolver is not None:
            rr = await self.resolver.resolve(req)
            if rr.action in ("clarify", "reject"):
                question = rr.question or "Уточните, пожалуйста, какой именно фильм вы имеете в виду?"
                self._store_pending(req, question, rr)
                log.info("Resolver requested clarification")
                return self._result(req, "clarify", message=self._with_hint(question), title=req.query)
            if rr.action == "search":
                req.query = rr.query
                if rr.year:
                    req.year = rr.year
                if rr.type in ("movie", "series"):
                    req.type = rr.type if req.type not in ("movie", "series") else req.type
                if rr.season is not None and req.season is None:
                    req.season = rr.season
                if rr.episode is not None and req.episode is None:
                    req.episode = rr.episode
                resolver_source = rr.source
                log.info("Resolver applied: query=%s year=%s source=%s",
                         req.query, req.year or "-", rr.source)
            else:
                resolver_source = "fallback"
                log.info("Resolver skipped: %s", rr.reason or "fallback")

        query, year = clean_query(req.query)
        if year and not req.year:
            req.year = year
        req.query = query
        timeout_total = float(self.cfg.get("search", {}).get("timeout_seconds", 90) or 90)

        def remaining() -> float:
            return max(1.0, timeout_total - (time.monotonic() - started))

        # 1. Check duplicates already in TorrServer by title/year/season.
        torr_ok = await self.torr.ping()
        if torr_ok:
            try:
                dup, existing, reason = await self.torr.find_duplicate(req, "")
                if dup:
                    return self._duplicate_result(req, existing, reason)
            except TorrServerError:
                torr_ok = False

        # 2. Telegram bot search.
        def progress(stage: str):
            log.info("%s", stage)

        search = await self.telegram.search_bot(
            req.query,
            int(self.cfg.get("search", {}).get("max_pages", 5) or 5),
            remaining(),
            progress=progress,
        )
        releases: list[Release] = list(search.get("releases") or [])
        if not releases:
            if resolver_source == "fallback" and _looks_vague(original_query):
                return self._result(req, "resolver_unavailable",
                                    message="Сервис уточнения временно недоступен. Назовите точное название фильма или сериала.")
            if search.get("no_results"):
                msg = "К сожалению, такой фильм не нашёл." if req.type == "movie" else "К сожалению, такой сериал не нашёл."
                return self._result(req, "not_found", message=msg)
            return self._result(req, "no_candidates", message="Не нашёл подходящую раздачу.")

        log.info("Parsed %d releases", len(releases))
        ranking = rank_releases(releases, req, self.cfg)
        log.info("Excluded by size: %d", ranking.excluded_counts.get("too_large", 0))
        log.info("Excluded by availability: %d", ranking.excluded_counts.get("no_seeders", 0))
        if log.isEnabledFor(logging.DEBUG):
            for rel in ranking.excluded:
                log.debug("Excluded [%s] %s (%s / %s / %.2f GB / %d seeds): %s",
                          rel.source, rel.title_ru or rel.title_orig, rel.resolution,
                          rel.release_type, rel.size_gb, rel.seeders, rel.excluded_reason)
            for rel in ranking.ranked:
                log.debug("Candidate %.2f %s (%s / %s / %.2f GB / %d seeds) parts=%s",
                          rel.score, rel.title_ru or rel.title_orig, rel.resolution,
                          rel.release_type, rel.size_gb, rel.seeders, rel.score_parts)
            log.debug("Excluded counts: %s", ranking.excluded_counts)

        if not ranking.ranked:
            counts = ranking.excluded_counts
            if resolver_source == "fallback" and _looks_vague(original_query):
                return self._result(req, "resolver_unavailable",
                                    message="Сервис уточнения временно недоступен. Назовите точное название фильма или сериала.")
            if counts.get("too_large", 0) > 0:
                msg = "Нашёл фильм, но все подходящие варианты больше пятидесяти гигабайт."
                return self._result(req, "size_exceeded", message=msg)
            if counts.get("no_seeders", 0) > 0:
                msg = ("Нашёл фильм, но сейчас его никто не раздаёт." if req.type == "movie"
                       else "Нашёл сериал, но сейчас его никто не раздаёт.")
                return self._result(req, "no_seeders", message=msg)
            return self._result(req, "no_candidates", message="Не нашёл подходящую раздачу.")

        log.info("Selected release: %s", ranking.best.resolution or "unknown")
        log.info("Size: %.2f GB", ranking.best.size_gb)
        log.info("Seeders: %d", ranking.best.seeders)

        # 3. Try top candidates: fetch magnet, check infohash duplicates, add to TorrServer.
        max_candidates = min(len(ranking.ranked), 3)
        magnet_timeout = 25.0
        last_error_status = "no_candidates"
        for idx, rel in enumerate(ranking.ranked[:max_candidates]):
            if not rel.magnet_command:
                log.debug("Candidate has no download command, skipping")
                continue
            try:
                magnet = await self.telegram.get_magnet(rel.magnet_command,
                                                         timeout=min(magnet_timeout, remaining()))
            except TelegramTimeoutError:
                log.warning("Magnet link timeout for candidate %d", idx + 1)
                last_error_status = "timeout"
                continue
            except (ProxyUnavailableError, TelegramAuthError, TelegramAuthRequiredError, TelegramFloodWaitError):
                raise
            except Exception as exc:
                log.warning("Magnet retrieval failed: %s", type(exc).__name__)
                last_error_status = "no_candidates"
                continue
            ih = infohash_from_magnet(magnet)
            if not ih:
                log.warning("Received invalid magnet link")
                continue
            log.info("Magnet link received")

            if torr_ok:
                try:
                    dup, existing, reason = await self.torr.find_duplicate(req, magnet)
                    if dup:
                        return self._duplicate_result(req, existing, reason)
                except TorrServerError:
                    torr_ok = False

            title = format_title(req, rel)
            try:
                await self.torr.add_torrent(magnet, title, category=req.type)
                log.info("Torrent successfully added")
                quality = rel.resolution or ""
                if req.type == "movie":
                    if quality == "2160p":
                        msg = "Готово. Фильм добавлен в качестве 4K."
                    elif quality == "1080p":
                        msg = "Готово. Фильм добавлен в качестве Full HD."
                    else:
                        msg = "Готово. Фильм добавлен."
                else:
                    exact_season = (req.season is not None and rel.season_start == req.season
                                    and (rel.season_end or rel.season_start) == req.season)
                    if req.season and exact_season:
                        ordinal = _ORDINALS.get(int(req.season), f"{req.season}-й")
                        msg = f"Готово. {ordinal} сезон добавлен."
                    elif req.episode:
                        msg = "Готово. Серия добавлена."
                    else:
                        msg = "Готово. Сериал добавлен."
                return self._result(req, "success", message=msg,
                                    release=rel, title=title)
            except TorrServerError as exc:
                log.warning("TorrServer add failed: %s", str(exc)[:120])
                last_error_status = "torrserver_unavailable"
                continue

        if last_error_status == "torrserver_unavailable":
            return self._result(req, "torrserver_unavailable",
                                message="Фильм нашёл, но не смог добавить.")
        if last_error_status == "timeout":
            return self._result(req, "timeout",
                                message="Не удалось завершить поиск. Попробуй позже.")
        return self._result(req, "no_candidates", message="Не нашёл подходящую раздачу.")

    def _duplicate_result(self, req: SearchRequest, existing: Optional[dict], reason: str) -> dict:
        title = str((existing or {}).get("title") or req.query)
        if req.type == "movie":
            msg = "Этот фильм уже есть на телевизоре."
        elif req.season is not None:
            msg = "Этот сезон уже добавлен."
        else:
            msg = "Этот сериал уже есть на телевизоре."
        return self._result(req, "duplicate", message=msg, title=title)
