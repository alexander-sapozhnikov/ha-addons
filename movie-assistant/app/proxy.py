from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

from .config import parse_webproxy_url

log = logging.getLogger(__name__)


@dataclass
class ProxyEndpoint:
    index: int
    host: str
    secret: str

    @property
    def label(self) -> str:
        return f"WEB Proxy #{self.index + 1}"


class ProxyManager:
    """Ordered WEB Proxy pool with sticky selection and failure backoff.

    The active proxy is kept as long as it works. Another proxy is selected
    only after the active one fails. Secrets and full URLs are never logged.
    """

    def __init__(self, cfg: dict):
        self.retries_per_proxy = int(cfg.get("proxy", {}).get("retries_per_proxy", 2))
        self.automatic_failover = bool(cfg.get("proxy", {}).get("automatic_failover", True))
        urls = cfg.get("proxy", {}).get("webproxy_urls") or []
        endpoints: list[ProxyEndpoint] = []
        for raw in urls:
            parsed = parse_webproxy_url(str(raw))
            if parsed:
                endpoints.append(ProxyEndpoint(len(endpoints), parsed[0], parsed[1]))
            else:
                log.warning("Ignoring invalid WEB Proxy entry #%d", len(endpoints) + 1)
        self.endpoints = endpoints
        self.current = 0 if endpoints else -1
        self.failures: dict[int, int] = {e.index: 0 for e in endpoints}
        self.cooldown_until: dict[int, float] = {e.index: 0.0 for e in endpoints}

    @property
    def has_endpoints(self) -> bool:
        return bool(self.endpoints)

    @property
    def active(self) -> Optional[ProxyEndpoint]:
        if 0 <= self.current < len(self.endpoints):
            return self.endpoints[self.current]
        return None

    def candidates(self) -> list[ProxyEndpoint]:
        if not self.endpoints:
            return []
        if not self.automatic_failover:
            return [self.endpoints[0]]
        now = time.monotonic()
        cur = self.current if 0 <= self.current < len(self.endpoints) else 0
        order = [self.endpoints[cur]] + [e for e in self.endpoints if e.index != cur]
        # Healthy proxies first, then those whose cooldown expired, then the rest.
        def key(e: ProxyEndpoint):
            if e.index == cur:
                return (0, 0)
            if self.cooldown_until.get(e.index, 0.0) <= now:
                return (1, self.failures.get(e.index, 0))
            return (2, self.cooldown_until.get(e.index, 0.0))
        order = [self.endpoints[cur]] + sorted(
            [e for e in self.endpoints if e.index != cur], key=lambda e: key(e)
        )
        return order

    def mark_success(self, endpoint: ProxyEndpoint):
        self.current = endpoint.index
        self.failures[endpoint.index] = 0
        self.cooldown_until[endpoint.index] = 0.0

    def mark_failure(self, endpoint: ProxyEndpoint):
        count = self.failures.get(endpoint.index, 0) + 1
        self.failures[endpoint.index] = count
        # Increasing backoff: 5, 10, 20, 40, 60 seconds.
        delay = min(60.0, 5.0 * (2 ** (count - 1)))
        self.cooldown_until[endpoint.index] = time.monotonic() + delay

    def next_retry_delay(self) -> float:
        now = time.monotonic()
        delays = [max(0.0, self.cooldown_until.get(e.index, 0.0) - now) for e in self.endpoints]
        return min(delays) if delays else 5.0
