#!/usr/bin/env python3
"""Maintain selective IPv4 routes for Spotify through AmneziaWG.

The VPN interface is deliberately created with ``Table = off`` and the host's
default route is left untouched.  This process discovers Spotify API/control
hosts and Spotify access-point IPs, then installs only host routes (/32) to
those destinations through the VPN interface.  Everything else keeps using
the original direct default route.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any


# Playback, authentication, metadata, API and artwork endpoints used by the
# Music Assistant Spotify provider and its Soloist/librespot playback engine.
# Spotify access points are discovered dynamically from apresolve.spotify.com.
DEFAULT_HOSTS = (
    "accounts.spotify.com",
    "api.spotify.com",
    "api-partner.spotify.com",
    "ap.spotify.com",
    "apresolve.spotify.com",
    "clienttoken.spotify.com",
    "dealer.spotify.com",
    "gae2-spclient.spotify.com",
    "gue1-spclient.spotify.com",
    "gew1-spclient.spotify.com",
    "guc3-spclient.spotify.com",
    "login5.spotify.com",
    "open.spotify.com",
    "spclient.wg.spotify.com",
    "i.scdn.co",
    "misc.scdn.co",
    "mosaic.scdn.co",
    "image-cdn-ak.spotifycdn.com",
    "image-cdn-fa.spotifycdn.com",
)

APRESOLVE_URL = "https://apresolve.spotify.com/?type=accesspoint"
AP_INITIAL_TIMEOUT_S = 60
AP_INITIAL_RETRY_S = 3
CURL_TIMEOUT_S = 20

LOGGER = logging.getLogger("spotify-split")


def _ipv4_global(value: str) -> str | None:
    """Return a canonical public IPv4 address, or None."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if address.version != 4 or not address.is_global:
        return None
    return str(address)


def _resolve_ipv4(host: str) -> set[str]:
    """Resolve a hostname to its IPv4 addresses."""
    try:
        infos = socket.getaddrinfo(
            host, 443, socket.AF_INET, socket.SOCK_STREAM
        )
    except OSError:
        return set()
    return {info[4][0] for info in infos}


def _format_error(err: BaseException) -> str:
    """Keep an error message short enough for a useful log line."""
    text = str(err).replace("\n", " ").strip()
    return text[:300] or err.__class__.__name__


class RouteManager:
    """Discover Spotify destinations and maintain their VPN routes."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.interface = args.interface
        self.refresh_interval = args.refresh_interval
        self.stale_after = args.stale_after
        self.ready_file = Path(args.ready_file) if args.ready_file else None
        self._stop_event = threading.Event()
        self._logger = LOGGER

        options = json.loads(Path(args.options).read_text(encoding="utf-8"))
        extra_hosts = options.get("extra_hosts") or []
        configured_hosts = []
        for value in extra_hosts:
            if not isinstance(value, str):
                continue
            host = value.strip()
            if host and host not in configured_hosts:
                configured_hosts.append(host)
        self.hosts = list(DEFAULT_HOSTS)
        for host in configured_hosts:
            if host not in self.hosts:
                self.hosts.append(host)

        self.endpoint_ips = self._endpoint_ips(args.metadata)
        self.host_ips: dict[str, set[str]] = {}
        self.ap_ips: set[str] = set()
        self.routes: dict[str, float] = {}
        self._last_ap_hosts: set[str] = set()

    @staticmethod
    def _endpoint_ips(metadata_path: str) -> set[str]:
        """Return VPN endpoint addresses, which must never enter the VPN."""
        metadata = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
        endpoint_host = str(metadata.get("endpoint_host") or "").strip()
        if not endpoint_host:
            return set()
        return set(_resolve_ipv4(endpoint_host))

    def _stop(self, *_args: Any) -> None:
        self._stop_event.set()

    def _install_signal_handlers(self) -> None:
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, self._stop)

    def _run_ip(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["ip", "-4", *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def _interface_exists(self) -> bool:
        result = self._run_ip("link", "show", "dev", self.interface)
        return result.returncode == 0

    def _default_uses_interface(self) -> bool:
        result = self._run_ip("route", "show", "default")
        if result.returncode != 0:
            return False
        return any(
            line.split() and "dev" in line.split()
            and line.split()[line.split().index("dev") + 1 :][:1] == [self.interface]
            for line in result.stdout.splitlines()
        )

    def _route_uses_interface(self, ip: str) -> bool:
        result = self._run_ip("route", "get", ip)
        return result.returncode == 0 and f"dev {self.interface}" in result.stdout

    def _assert_safe_state(self) -> None:
        if not self._interface_exists():
            raise RuntimeError(f"VPN interface {self.interface} is missing")
        if self._default_uses_interface():
            raise RuntimeError(
                f"default route unexpectedly uses {self.interface}; "
                "selective routing must never replace the host default route"
            )

    def _resolve_base_hosts(self) -> set[str]:
        """Resolve configured hosts, retaining previous addresses on failure."""
        observed: set[str] = set()
        unresolved: list[str] = []
        for host in self.hosts:
            ips = _resolve_ipv4(host)
            if ips:
                self.host_ips[host] = ips
                observed.update(ips)
            else:
                unresolved.append(host)
                observed.update(self.host_ips.get(host, set()))
        if unresolved:
            self._logger.debug("still unresolved: %s", ", ".join(unresolved))
        return observed

    def _assert_api_route(self) -> None:
        """Make sure the AP discovery request will leave through the VPN."""
        for host in ("api.spotify.com", "apresolve.spotify.com"):
            ips = sorted(self.host_ips.get(host, set()))
            if not ips:
                raise RuntimeError(f"no IPv4 addresses resolved for {host}")
            for ip in ips:
                if not self._route_uses_interface(ip):
                    raise RuntimeError(
                        f"{host} address {ip} is not routed through "
                        f"{self.interface}"
                    )

    def _fetch_ap_hosts(self) -> set[str]:
        """Fetch the current Spotify access-point host list through the VPN."""
        result = subprocess.run(
            [
                "curl",
                "-4",
                "-fsS",
                "--max-time",
                str(CURL_TIMEOUT_S),
                APRESOLVE_URL,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=CURL_TIMEOUT_S + 5,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"apresolve request failed: {_format_error(RuntimeError(result.stderr))}"
            )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as err:
            raise RuntimeError("apresolve returned invalid JSON") from err

        entries = payload.get("accesspoint")
        if not isinstance(entries, list) or not entries:
            raise RuntimeError("apresolve returned no access points")

        hosts: set[str] = set()
        for entry in entries:
            if not isinstance(entry, str):
                continue
            host = entry.rsplit(":", 1)[0] if ":" in entry else entry
            host = host.strip()
            if host:
                hosts.add(host)
        if not hosts:
            raise RuntimeError("apresolve returned no access-point hostnames")
        return hosts

    def _fetch_ap_ips(self) -> tuple[set[str], set[str]]:
        hosts = self._fetch_ap_hosts()
        ips: set[str] = set()
        for host in hosts:
            ips.update(_resolve_ipv4(host))
        return ips, hosts

    def _remote_ips(self, ips: set[str]) -> set[str]:
        result: set[str] = set()
        for value in ips:
            ip = _ipv4_global(value)
            if ip and ip not in self.endpoint_ips:
                result.add(ip)
        return result

    def _add_route(self, ip: str) -> bool:
        result = self._run_ip("route", "replace", f"{ip}/32", "dev", self.interface)
        if result.returncode != 0:
            self._logger.warning(
                "could not add route %s/32 via %s: %s",
                ip,
                self.interface,
                _format_error(RuntimeError(result.stderr)),
            )
            return False
        self._logger.debug("route via %s: %s/32", self.interface, ip)
        return True

    def _delete_route(self, ip: str) -> None:
        result = self._run_ip("route", "del", f"{ip}/32", "dev", self.interface)
        if result.returncode != 0:
            self._logger.debug(
                "route %s/32 was already absent from %s", ip, self.interface
            )

    def _apply_routes(self, observed: set[str], now: float) -> tuple[int, int]:
        """Add/refresh routes and remove stale ones; return (added, removed)."""
        observed = self._remote_ips(observed)
        added = 0
        for ip in sorted(observed):
            if ip in self.routes:
                self.routes[ip] = now
                continue
            if self._add_route(ip):
                self.routes[ip] = now
                added += 1

        removed = 0
        for ip, last_seen in list(self.routes.items()):
            if ip in observed:
                continue
            if now - last_seen < self.stale_after:
                continue
            self._delete_route(ip)
            del self.routes[ip]
            removed += 1
        return added, removed

    def _initial_ap_discovery(self) -> None:
        """Wait for a usable AP list, retrying connection setup."""
        deadline = time.monotonic() + AP_INITIAL_TIMEOUT_S
        last_error: BaseException | None = None
        while not self._stop_event.is_set():
            try:
                ips, hosts = self._fetch_ap_ips()
                if ips:
                    self.ap_ips = ips
                    self._last_ap_hosts = hosts
                    self._logger.info(
                        "Spotify AP discovery: %d IPv4 address(es) from %d host(s)",
                        len(ips),
                        len(hosts),
                    )
                    self._logger.debug(
                        "AP hosts discovered: %s", ", ".join(sorted(hosts))
                    )
                    return
                last_error = RuntimeError("AP list resolved to no IPv4 addresses")
            except BaseException as err:  # noqa: BLE001 - keep retrying transient errors
                last_error = err

            if time.monotonic() >= deadline or self._stop_event.is_set():
                break
            self._logger.warning(
                "AP discovery retry: %s",
                _format_error(last_error or RuntimeError("unknown error")),
            )
            self._stop_event.wait(AP_INITIAL_RETRY_S)
        raise RuntimeError(
            "unable to discover Spotify APs"
            + (f": {_format_error(last_error)}" if last_error else "")
        )

    def _refresh(self, *, initial: bool) -> None:
        self._assert_safe_state()
        now = time.monotonic()
        observed = self._resolve_base_hosts()
        added, removed = self._apply_routes(observed, now)

        # The API/AP-discovery addresses must already route through the VPN
        # before we ask Spotify for a region-specific access-point list.
        self._assert_api_route()

        if initial:
            self._initial_ap_discovery()
            observed |= self.ap_ips
        else:
            try:
                ips, hosts = self._fetch_ap_ips()
                if ips:
                    self.ap_ips = ips
                    self._last_ap_hosts = hosts
                    observed |= ips
                    self._logger.debug(
                        "AP refresh: %d IP(s) from %d host(s)",
                        len(ips),
                        len(hosts),
                    )
                else:
                    self._logger.warning("AP refresh returned no IPv4 addresses")
                    observed |= self.ap_ips
            except BaseException as err:  # noqa: BLE001 - keep existing routes on failure
                self._logger.warning(
                    "AP refresh failed; keeping previous AP routes: %s",
                    _format_error(err),
                )
                observed |= self.ap_ips

        if initial:
            observed |= self.ap_ips

        now = time.monotonic()
        added_more, removed_more = self._apply_routes(observed, now)
        added += added_more
        removed += removed_more

        if initial:
            self._logger.info(
                "selective routes ready: %d destination IP(s) via %s",
                len(self.routes),
                self.interface,
            )
            for host in ("api.spotify.com", "apresolve.spotify.com"):
                for ip in sorted(self.host_ips.get(host, set()))[:1]:
                    self._logger.info(
                        "route check: %s (%s) uses %s",
                        host,
                        ip,
                        "VPN" if self._route_uses_interface(ip) else "DIRECT",
                    )
            sample_ap = sorted(self._remote_ips(self.ap_ips))[:1]
            if sample_ap:
                self._logger.info(
                    "route check: Spotify AP %s uses %s",
                    sample_ap[0],
                    "VPN" if self._route_uses_interface(sample_ap[0]) else "DIRECT",
                )
        elif added or removed:
            self._logger.info(
                "route update: +%d / -%d; %d destination IP(s) active",
                added,
                removed,
                len(self.routes),
            )

    def _write_ready(self) -> None:
        if self.ready_file:
            self.ready_file.write_text("ready\n", encoding="utf-8")

    def _cleanup(self) -> None:
        for ip in sorted(self.routes):
            self._delete_route(ip)
        self.routes.clear()

    def run(self) -> int:
        self._install_signal_handlers()
        try:
            self._refresh(initial=True)
            self._write_ready()
            while not self._stop_event.is_set():
                if self._stop_event.wait(self.refresh_interval):
                    break
                try:
                    self._refresh(initial=False)
                except BaseException as err:  # noqa: BLE001 - keep service alive for retry
                    self._logger.error("route refresh failed: %s", _format_error(err))
                    if not self._interface_exists():
                        break
        except BaseException as err:  # noqa: BLE001 - report fatal startup state
            self._logger.error("route manager stopped: %s", _format_error(err))
            return 1
        finally:
            self._cleanup()
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--interface", required=True)
    parser.add_argument("--options", required=True)
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--ready-file")
    parser.add_argument("--refresh-interval", type=int, required=True)
    parser.add_argument("--stale-after", type=int, required=True)
    parser.add_argument(
        "--log-level",
        choices=("debug", "info", "warning", "error"),
        default="info",
    )
    args = parser.parse_args()

    logging.Formatter.converter = time.gmtime
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
        stream=sys.stdout,
    )
    return RouteManager(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
