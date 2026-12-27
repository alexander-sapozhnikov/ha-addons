#!/usr/bin/env python3
"""Selective VPN gateway for LAN clients of the AmneziaWG split add-on.

The client feature is independent from the existing host-wide Spotify route
manager.  It has its own DNS front-end and nftables/policy-routing rules and
can fail without removing the working Spotify tunnel.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dns_proxy import DnsProxy, NftSetManager


LOGGER = logging.getLogger("client-gateway")

NFT_FILTER_TABLE = "amneziawg_split"
NFT_NAT_TABLE = "amneziawg_split_nat"
CLIENTS_SET = "vpn_clients4"
EXCLUDE_SET = "vpn_exclude4"
LOCAL_SET = "local4"
DOMAIN_SET = "vpn_domains4"
CLIENT_MARK = "0x100"

POLICY_TABLE = 5200
POLICY_PRIORITY = 5200

DNSMASQ_PORT = 1053
DNS_PROXY_PORT = 5335

IPTABLES_COMMENT_PREFIX = "amneziawg-split"

SPOTIFY_CLIENT_DOMAINS = (
    "spotify.com",
    "spotifycdn.com",
    "scdn.co",
)

# Captive-portal/network-status probes used by Google TV/Tizen devices.  They
# must not be left direct when Google is blocked by the ISP: the TV then
# considers the network unavailable and apps such as YouTube refuse to load.
CLIENT_CONNECTIVITY_DOMAINS = (
    "clients3.google.com",
    "clients4.google.com",
    "connectivitycheck.gstatic.com",
    "connectivitycheck.android.com",
)

YOUTUBE_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "googlevideo.com",
    "ytimg.com",
    "youtubei.googleapis.com",
    "youtube.googleapis.com",
    "youtube-nocookie.com",
    "ggpht.com",
)

PRIVATE_IPV4_NETWORKS = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.0.2.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "224.0.0.0/4",
    "240.0.0.0/4",
)

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)


class SetupError(RuntimeError):
    """A configuration or environment problem that prevents client routing."""


def _short_error(value: str) -> str:
    text = value.strip().replace("\n", " ")
    return text[:300] or "unknown error"


def run_command(
    args: list[str],
    *,
    check: bool = True,
    timeout: int = 20,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            args,
            input=input_text,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as err:
        raise SetupError(f"command {args[0]} failed: {err.__class__.__name__}") from err
    if check and result.returncode != 0:
        raise SetupError(
            f"command {' '.join(args[:3])} failed: {_short_error(result.stderr)}"
        )
    return result


def capture_command(args: list[str], timeout: int = 20) -> tuple[int, str, str]:
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        return result.returncode, result.stdout, result.stderr
    except (OSError, subprocess.SubprocessError) as err:
        return 1, "", err.__class__.__name__


def normalize_domain(value: str) -> str:
    if not isinstance(value, str):
        raise SetupError("domain entries must be strings")
    domain = value.strip().lower().strip(".")
    if domain.startswith("*."):
        domain = domain[2:]
    if not domain or not DOMAIN_RE.fullmatch(domain):
        raise SetupError(f"invalid domain: {value!r}")
    try:
        ipaddress.ip_address(domain)
    except ValueError:
        return domain
    raise SetupError(f"IP addresses are not allowed in extra_domains: {value!r}")


def resolve_ipv4(host: str) -> set[str]:
    try:
        infos = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return set()
    return {info[4][0] for info in infos}


def read_sysctl(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def write_sysctl(path: str, value: str) -> None:
    try:
        Path(path).write_text(value, encoding="utf-8")
    except OSError as err:
        raise SetupError(f"cannot write sysctl {path}") from err


def _json_ipv4(value: str) -> str:
    try:
        address = ipaddress.ip_address(value)
    except ValueError as err:
        raise SetupError(f"invalid IPv4 address: {value!r}") from err
    if address.version != 4:
        raise SetupError(f"IPv6 client addresses are not supported: {value!r}")
    return str(address)


class ClientGateway:
    def __init__(self, args: argparse.Namespace) -> None:
        self.interface = args.interface
        self.options_path = Path(args.options)
        self.metadata_path = Path(args.metadata)
        self.ready_file = Path(args.ready_file) if args.ready_file else None
        self.logger = LOGGER

        self.options = self._load_options()
        self.enabled = bool(self.options.get("client_routing_enabled", False))
        self.mode = str(self.options.get("client_routing_mode") or "domains")
        self.youtube_enabled = bool(self.options.get("youtube_enabled", False))
        self.refresh_interval = int(self.options.get("refresh_interval") or 60)
        self.stale_after = int(self.options.get("stale_after") or 1800)
        self.direct_snat = bool(self.options.get("client_direct_snat", False))
        self.domains: list[str] = []
        self.clients: list[str] = []
        self.lan_dev: str | None = None
        self.lan_ip: str | None = None
        self.endpoint_ips: set[str] = set()
        self.backup_dir: Path | None = None
        self.tmp_dir: Path | None = None

        self._stop_event = threading.Event()
        self._dnsmasq: subprocess.Popen[bytes] | None = None
        self._dns_proxy: DnsProxy | None = None
        self._iptables_inserted: list[tuple[str, list[str]]] = []
        self._policy_rule_added = False
        self._policy_routes_added = False
        self._nft_created = False
        self._sysctl_restore: list[tuple[str, str]] = []
        self._cleaned = False

    def _load_options(self) -> dict[str, Any]:
        try:
            data = json.loads(self.options_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise SetupError("cannot read /data/options.json") from err
        if not isinstance(data, dict):
            raise SetupError("unexpected options format")
        return data

    def _stop(self, *_args: Any) -> None:
        self._stop_event.set()

    def _install_signal_handlers(self) -> None:
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, self._stop)

    def _validate(self) -> None:
        if not self.enabled:
            raise SetupError("client_routing_enabled is false")
        if self.mode not in ("domains", "all"):
            raise SetupError("client_routing_mode must be domains or all")

        raw_clients = self.options.get("vpn_clients") or []
        if not isinstance(raw_clients, list) or not raw_clients:
            raise SetupError("vpn_clients must contain at least one IPv4 address")
        clients: list[str] = []
        for value in raw_clients:
            if not isinstance(value, str):
                raise SetupError("vpn_clients entries must be strings")
            address = _json_ipv4(value.strip())
            if address not in clients:
                clients.append(address)
        self.clients = sorted(clients, key=ipaddress.ip_address)

        extra_hosts = self.options.get("extra_hosts") or []
        if not isinstance(extra_hosts, list):
            raise SetupError("extra_hosts must be a list")
        extra_domains = self.options.get("extra_domains") or []
        if not isinstance(extra_domains, list):
            raise SetupError("extra_domains must be a list")

        domains: set[str] = set()
        if self.mode == "domains":
            domains.update(SPOTIFY_CLIENT_DOMAINS)
            domains.update(CLIENT_CONNECTIVITY_DOMAINS)
            if self.youtube_enabled:
                domains.update(YOUTUBE_DOMAINS)
            for value in extra_domains:
                domains.add(normalize_domain(value))
            for value in extra_hosts:
                try:
                    domains.add(normalize_domain(value))
                except SetupError:
                    # extra_hosts is primarily the pre-existing host-route
                    # option.  An IP literal there is still valid for the host
                    # route manager, but it is not a DNS domain for clients.
                    self.logger.debug("ignoring non-domain extra_hosts entry %r", value)
        elif extra_domains:
            # Validate the option even though all mode does not need the set.
            for value in extra_domains:
                normalize_domain(value)
        self.domains = sorted(domains)

    def _load_endpoint(self) -> None:
        try:
            metadata = json.loads(self.metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise SetupError("cannot read tunnel metadata") from err
        host = str(metadata.get("endpoint_host") or "").strip()
        if not host:
            raise SetupError("tunnel metadata has no endpoint host")
        ips = resolve_ipv4(host)
        if not ips:
            raise SetupError("cannot resolve the VPN endpoint")
        self.endpoint_ips = {
            ip for ip in ips if ipaddress.ip_address(ip).version == 4
        }

    def _detect_lan(self) -> None:
        first = self.clients[0]
        info = self._route_get(first)
        dev = info.get("dev")
        prefsrc = info.get("prefsrc")
        if not dev:
            raise SetupError(f"cannot determine interface for client {first}")
        if info.get("gateway"):
            raise SetupError(
                f"client {first} is not directly connected; "
                "the add-on only supports clients on the HA LAN"
            )
        if not prefsrc:
            prefsrc = self._interface_ip(dev, first)
        if not prefsrc:
            raise SetupError(f"cannot determine the HA address for client {first}")

        try:
            lan_ip = ipaddress.ip_address(prefsrc)
        except ValueError as err:
            raise SetupError("invalid HA LAN address") from err
        if lan_ip.version != 4:
            raise SetupError("IPv4 LAN address is required")
        if str(lan_ip) in self.clients:
            raise SetupError("a vpn_clients entry must not be the HA address itself")

        for client in self.clients[1:]:
            other = self._route_get(client)
            if other.get("dev") != dev or other.get("prefsrc", prefsrc) != prefsrc:
                raise SetupError(
                    "all vpn_clients must be on the same directly connected LAN"
                )
            if other.get("gateway"):
                raise SetupError(f"client {client} is not directly connected")

        self.lan_dev = dev
        self.lan_ip = str(lan_ip)

    def _route_get(self, address: str) -> dict[str, Any]:
        result = run_command(
            ["ip", "-4", "-j", "route", "get", address],
            check=True,
            timeout=10,
        )
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as err:
            raise SetupError("could not parse ip route output") from err
        if isinstance(data, list):
            if not data:
                raise SetupError(f"no route for client {address}")
            data = data[0]
        if not isinstance(data, dict):
            raise SetupError("unexpected ip route output")
        return data

    def _interface_ip(self, dev: str, client: str) -> str | None:
        result = run_command(
            ["ip", "-4", "-j", "addr", "show", "dev", dev],
            check=True,
            timeout=10,
        )
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            return None
        target = ipaddress.ip_address(client)
        for entry in data if isinstance(data, list) else []:
            for addr in entry.get("addr_info", []):
                if addr.get("family") != "inet":
                    continue
                try:
                    iface = ipaddress.ip_interface(
                        f"{addr['local']}/{addr['prefixlen']}"
                    )
                except (KeyError, ValueError):
                    continue
                if target in iface.network:
                    return str(iface.ip)
        return None

    def _check_tools(self) -> None:
        for tool in ("nft", "iptables", "iptables-save", "ip", "dnsmasq", "awg"):
            if not shutil.which(tool):
                raise SetupError(f"required tool unavailable: {tool}")
        if not Path("/proc/sys/net/ipv4/ip_forward").exists():
            raise SetupError("/proc/sys/net/ipv4 is not available")

    def _check_ports(self) -> None:
        for ip, port in (
            (self.lan_ip, DNS_PROXY_PORT),
            ("127.0.0.1", DNSMASQ_PORT),
        ):
            for sock_type in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
                family = socket.AF_INET
                sock = socket.socket(family, sock_type)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind((ip, port))
                except OSError as err:
                    raise SetupError(
                        f"port {port} on {ip} is unavailable"
                    ) from err
                finally:
                    sock.close()

    def _create_backup(self) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = Path("/data/backups")
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = base / f"client-routing-{stamp}"
        suffix = 1
        while target.exists():
            suffix += 1
            target = base / f"client-routing-{stamp}-{suffix}"
        target.mkdir(mode=0o700)
        options_copy = target / "options.json"
        shutil.copyfile(self.options_path, options_copy)
        os.chmod(options_copy, 0o600)

        network_file = target / "network.txt"
        fd = os.open(network_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
                file.write("AmneziaWG Split client-routing backup\n")
                file.write(f"created_utc: {stamp}\n")
                file.write(f"options_copy: {options_copy}\n\n")
                commands = [
                    ("ip -4 addr", ["ip", "-4", "addr", "show"]),
                    ("ip -4 route all", ["ip", "-4", "route", "show", "table", "all"]),
                    ("ip -4 rule", ["ip", "-4", "rule", "show"]),
                    ("ip -6 addr", ["ip", "-6", "addr", "show"]),
                    ("ip -6 route all", ["ip", "-6", "route", "show", "table", "all"]),
                    ("ip -6 rule", ["ip", "-6", "rule", "show"]),
                    ("nft ruleset", ["nft", "list", "ruleset"]),
                    ("iptables-save", ["iptables-save"]),
                ]
                for title, cmd in commands:
                    code, out, err = capture_command(cmd, timeout=20)
                    file.write(f"===== {title} (exit {code}) =====\n")
                    file.write(out)
                    if err:
                        file.write(f"--- stderr ---\n{err}\n")
                    file.write("\n")
                for path in (
                    "/proc/sys/net/ipv4/ip_forward",
                    "/proc/sys/net/ipv4/conf/all/rp_filter",
                    f"/proc/sys/net/ipv4/conf/{self.interface}/rp_filter",
                    f"/proc/sys/net/ipv4/conf/{self.lan_dev}/rp_filter",
                    f"/proc/sys/net/ipv4/conf/{self.lan_dev}/send_redirects",
                ):
                    file.write(f"{path}: {read_sysctl(path)}\n")
        except OSError as err:
            raise SetupError("could not write the network backup") from err
        self.backup_dir = target
        self.logger.info("network backup saved to %s", target)

    def _cleanup_stale_nft(self) -> None:
        for family, table in (("ip", NFT_FILTER_TABLE), ("ip", NFT_NAT_TABLE)):
            run_command(
                ["nft", "delete", "table", family, table],
                check=False,
                timeout=10,
            )

    def _cleanup_stale_policy(self) -> None:
        for _ in range(10):
            code, out, _ = capture_command(["ip", "-4", "rule", "show"])
            if code != 0:
                raise SetupError("cannot inspect IPv4 policy rules")
            prior = [
                line
                for line in out.splitlines()
                if re.match(r"^\s*5200\s*:", line)
            ]
            if not prior:
                break
            for line in prior:
                if "fwmark 0x100/0x100" not in line or "lookup 5200" not in line:
                    raise SetupError(
                        "policy priority 5200 is in use by an unrelated rule"
                    )
            run_command(
                ["ip", "-4", "rule", "del", "priority", str(POLICY_PRIORITY)],
                check=False,
                timeout=10,
            )
        else:
            raise SetupError("could not clear a stale policy rule")

        out = self._policy_table_routes()
        for line in out.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if not (
                stripped.startswith(f"default dev {self.interface}")
                or stripped.startswith("blackhole default")
            ):
                raise SetupError("policy routing table 5200 contains an unrelated route")
        if out.strip():
            run_command(
                ["ip", "-4", "route", "flush", "table", str(POLICY_TABLE)],
                check=False,
                timeout=10,
            )

    def _cleanup_stale_iptables(self) -> None:
        code, out, _ = capture_command(["iptables-save"], timeout=20)
        if code != 0:
            self.logger.warning("could not inspect iptables state")
            return
        for line in out.splitlines():
            if not line.startswith("-A ") or IPTABLES_COMMENT_PREFIX not in line:
                continue
            try:
                args = shlex.split(line)
            except ValueError:
                continue
            if not args or args[0] != "-A":
                continue
            args[0] = "-D"
            result = run_command(["iptables", "-w", "5", *args], check=False)
            if result.returncode != 0:
                self.logger.debug("could not remove stale iptables rule")

    def _ensure_policy_free(self) -> None:
        code, out, _ = capture_command(["ip", "-4", "rule", "show"])
        if code != 0:
            raise SetupError("cannot inspect IPv4 policy rules")
        for line in out.splitlines():
            if re.match(r"^\s*5200\s*:", line):
                raise SetupError("policy priority 5200 is in use")
        out = self._policy_table_routes()
        if out.strip():
            raise SetupError("policy routing table 5200 is not empty")

    @staticmethod
    def _policy_table_routes() -> str:
        code, out, err = capture_command(
            ["ip", "-4", "route", "show", "table", str(POLICY_TABLE)]
        )
        if code != 0:
            if "FIB table does not exist" in err:
                return ""
            raise SetupError("cannot inspect policy routing table")
        return out

    def _apply_sysctls(self) -> None:
        ip_forward = read_sysctl("/proc/sys/net/ipv4/ip_forward")
        if ip_forward is None:
            raise SetupError("cannot read IPv4 forwarding state")
        if ip_forward != "1":
            write_sysctl("/proc/sys/net/ipv4/ip_forward", "1")
            self._sysctl_restore.append(("/proc/sys/net/ipv4/ip_forward", ip_forward))
            self.logger.info("sysctl ip_forward: %s -> 1", ip_forward)

        all_rp = read_sysctl("/proc/sys/net/ipv4/conf/all/rp_filter")
        iface_rp = read_sysctl(
            f"/proc/sys/net/ipv4/conf/{self.interface}/rp_filter"
        )
        self.logger.info(
            "rp_filter initial: all=%s %s=%s",
            all_rp,
            self.interface,
            iface_rp,
        )
        if iface_rp is None:
            self.logger.debug("rp_filter for %s is unavailable", self.interface)
        elif "1" in (all_rp, iface_rp):
            # Strict reverse-path filtering can discard WireGuard return
            # traffic because its source is learned from the tunnel.  Loose
            # filtering (2) on our own interface is enough and leaves the
            # rest of the host alone.
            path = f"/proc/sys/net/ipv4/conf/{self.interface}/rp_filter"
            write_sysctl(path, "2")
            self._sysctl_restore.append((path, iface_rp))
            self.logger.info("sysctl %s: %s -> 2", path, iface_rp)

    def _setup_policy(self) -> None:
        run_command(
            [
                "ip",
                "-4",
                "route",
                "add",
                "blackhole",
                "default",
                "table",
                str(POLICY_TABLE),
                "metric",
                "1000",
            ],
            check=True,
        )
        self._policy_routes_added = True
        run_command(
            [
                "ip",
                "-4",
                "route",
                "add",
                "default",
                "dev",
                self.interface,
                "table",
                str(POLICY_TABLE),
                "metric",
                "0",
            ],
            check=True,
        )
        run_command(
            [
                "ip",
                "-4",
                "rule",
                "add",
                "priority",
                str(POLICY_PRIORITY),
                "fwmark",
                f"{CLIENT_MARK}/0x100",
                "lookup",
                str(POLICY_TABLE),
            ],
            check=True,
        )
        self._policy_rule_added = True

    def _setup_nft(self) -> None:
        clients = "{ " + ", ".join(self.clients) + " }"
        exclude = (
            "{ " + ", ".join(sorted(self.endpoint_ips, key=ipaddress.ip_address)) + " }"
            if self.endpoint_ips
            else ""
        )
        local = "{ " + ", ".join(PRIVATE_IPV4_NETWORKS) + " }"

        exclude_set = (
            f"    set {EXCLUDE_SET} {{ type ipv4_addr; elements = {exclude} }}\n"
            if exclude
            else ""
        )
        exclude_rule = (
            f'        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} '
            f"ip daddr @{EXCLUDE_SET} return\n"
            if exclude
            else ""
        )
        if self.mode == "domains":
            mark_rule = (
                f'        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} '
                f"ip daddr @{DOMAIN_SET} meta mark set {CLIENT_MARK}\n"
            )
        else:
            mark_rule = (
                f'        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} '
                f"ip daddr != @{LOCAL_SET} ip daddr != @{EXCLUDE_SET} "
                f"meta mark set {CLIENT_MARK}\n"
                if exclude
                else f'        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} '
                f"ip daddr != @{LOCAL_SET} meta mark set {CLIENT_MARK}\n"
            )
        snat_rule = (
            f'        oifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} '
            f"ip daddr != @{LOCAL_SET} masquerade\n"
            if self.direct_snat
            else ""
        )

        nft = f"""
table ip {NFT_FILTER_TABLE} {{
    set {CLIENTS_SET} {{ type ipv4_addr; elements = {clients} }}
{exclude_set}    set {LOCAL_SET} {{ type ipv4_addr; flags interval; elements = {local} }}
    set {DOMAIN_SET} {{ type ipv4_addr; flags timeout; }}

    chain prerouting {{
        type filter hook prerouting priority mangle; policy accept;
        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} udp dport 53 return
        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} tcp dport 53 return
        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} udp dport 853 drop
        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} tcp dport 853 drop
{exclude_rule}{mark_rule}    }}

    chain output {{
        type filter hook output priority filter; policy accept;
        oifname "{self.lan_dev}" icmp type 5 drop
    }}
}}

table ip {NFT_NAT_TABLE} {{
    set {CLIENTS_SET} {{ type ipv4_addr; elements = {clients} }}
    set {LOCAL_SET} {{ type ipv4_addr; flags interval; elements = {local} }}

    chain prerouting {{
        type nat hook prerouting priority dstnat; policy accept;
        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} udp dport 53 dnat ip to {self.lan_ip}:{DNS_PROXY_PORT}
        iifname "{self.lan_dev}" ip saddr @{CLIENTS_SET} tcp dport 53 dnat ip to {self.lan_ip}:{DNS_PROXY_PORT}
    }}

    chain postrouting {{
        type nat hook postrouting priority srcnat; policy accept;
        oifname "{self.interface}" ip saddr @{CLIENTS_SET} masquerade
{snat_rule}    }}
}}
"""
        check = run_command(["nft", "-c", "-f", "-"], input_text=nft, check=False)
        if check.returncode != 0:
            raise SetupError(f"nftables rules are invalid: {_short_error(check.stderr)}")
        run_command(["nft", "-f", "-"], input_text=nft, check=True)
        self._nft_created = True

    def _iptables_rules(self) -> list[tuple[str, list[str]]]:
        rules: list[tuple[str, list[str]]] = []
        for client in self.clients:
            rules.append(
                (
                    "FORWARD",
                    [
                        "-i",
                        self.lan_dev,
                        "-s",
                        client,
                        "-m",
                        "comment",
                        "--comment",
                        f"{IPTABLES_COMMENT_PREFIX}:forward-src",
                        "-j",
                        "ACCEPT",
                    ],
                )
            )
            rules.append(
                (
                    "FORWARD",
                    [
                        "-o",
                        self.lan_dev,
                        "-d",
                        client,
                        "-m",
                        "comment",
                        "--comment",
                        f"{IPTABLES_COMMENT_PREFIX}:forward-dst",
                        "-j",
                        "ACCEPT",
                    ],
                )
            )
            for proto in ("udp", "tcp"):
                rules.append(
                    (
                        "INPUT",
                        [
                            "-i",
                            self.lan_dev,
                            "-s",
                            client,
                            "-p",
                            proto,
                            "--dport",
                            str(DNS_PROXY_PORT),
                            "-m",
                            "comment",
                            "--comment",
                            f"{IPTABLES_COMMENT_PREFIX}:dns",
                            "-j",
                            "ACCEPT",
                        ],
                    )
                )
        return rules

    def _setup_iptables(self) -> None:
        for chain, spec in self._iptables_rules():
            exists = run_command(
                ["iptables", "-w", "5", "-C", chain, *spec], check=False
            )
            if exists.returncode == 0:
                continue
            inserted = run_command(
                ["iptables", "-w", "5", "-I", chain, "1", *spec], check=False
            )
            if inserted.returncode != 0:
                raise SetupError(
                    f"could not add iptables {chain} rule: "
                    f"{_short_error(inserted.stderr)}"
                )
            self._iptables_inserted.append((chain, spec))

    def _start_dnsmasq(self) -> None:
        if not self.tmp_dir:
            raise SetupError("temporary directory unavailable")
        config = self.tmp_dir / "dnsmasq.conf"
        lines = [
            f"port={DNSMASQ_PORT}",
            "listen-address=127.0.0.1",
            "bind-interfaces",
            "no-daemon",
            "log-facility=-",
            "resolv-file=/etc/resolv.conf",
            "cache-size=1000",
            "filter-AAAA",
        ]
        if LOGGER.isEnabledFor(logging.DEBUG):
            lines.append("log-queries=extra")
        config.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(config, 0o600)
        test = run_command(
            ["dnsmasq", "--test", f"--conf-file={config}"], check=False
        )
        if test.returncode != 0:
            raise SetupError(f"dnsmasq config invalid: {_short_error(test.stderr)}")
        self._dnsmasq = subprocess.Popen(
            ["dnsmasq", "--no-daemon", f"--conf-file={config}"],
            stdin=subprocess.DEVNULL,
        )
        time.sleep(0.5)
        if self._dnsmasq.poll() is not None:
            code = self._dnsmasq.returncode
            self._dnsmasq = None
            raise SetupError(f"dnsmasq exited during startup (code {code})")

    def _start_dns_proxy(self) -> None:
        manager = (
            NftSetManager(
                NFT_FILTER_TABLE,
                DOMAIN_SET,
                self.logger,
                min_ttl=self.stale_after,
            )
            if self.mode == "domains"
            else None
        )
        self._dns_proxy = DnsProxy(
            listen_ip=self.lan_ip or "",
            listen_port=DNS_PROXY_PORT,
            upstream_host="127.0.0.1",
            upstream_port=DNSMASQ_PORT,
            selected_domains=self.domains if manager else (),
            nft_set=manager,
            logger=self.logger,
        )
        self._dns_proxy.start()
        if manager and self.domains:
            threading.Thread(
                target=self._dns_proxy.prime,
                args=(self.domains,),
                name="dns-prime",
                daemon=True,
            ).start()

    def _write_ready(self) -> None:
        if self.ready_file:
            self.ready_file.write_text("ready\n", encoding="utf-8")
            os.chmod(self.ready_file, 0o600)

    def _handshake_age(self) -> int | None:
        code, out, _ = capture_command(
            ["awg", "show", self.interface, "latest-handshakes"], timeout=10
        )
        if code != 0 or not out.strip():
            return None
        timestamps: list[int] = []
        for line in out.splitlines():
            fields = line.split()
            if fields and fields[-1].isdigit():
                timestamp = int(fields[-1])
                if timestamp > 0:
                    timestamps.append(timestamp)
        if not timestamps:
            return None
        return max(0, int(time.time() - max(timestamps)))

    def _domain_set_count(self) -> int | None:
        code, out, _ = capture_command(
            ["nft", "-j", "list", "set", "ip", NFT_FILTER_TABLE, DOMAIN_SET]
        )
        if code != 0:
            return None
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return None
        for item in data.get("nftables", []):
            entry = item.get("set")
            if entry and entry.get("name") == DOMAIN_SET:
                return len(entry.get("elem", []))
        return None

    def _host_route_count(self) -> int | None:
        code, out, _ = capture_command(["ip", "-4", "-j", "route", "show"])
        if code != 0:
            return None
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, list):
            return None
        return sum(1 for route in data if route.get("dev") == self.interface)

    def _log_status(self) -> None:
        interface_up = run_command(
            ["ip", "link", "show", "dev", self.interface], check=False
        ).returncode == 0
        handshake = self._handshake_age()
        domain_count = self._domain_set_count()
        host_routes = self._host_route_count()
        self.logger.info(
            "client gateway: clients=%d mode=%s vpn_iface=%s handshake_age=%s "
            "domain_routes=%s host_routes=%s",
            len(self.clients),
            self.mode,
            "up" if interface_up else "DOWN",
            f"{handshake}s" if handshake is not None else "none",
            domain_count if domain_count is not None else "n/a",
            host_routes if host_routes is not None else "n/a",
        )
        if not interface_up:
            self.logger.warning(
                "VPN interface %s is missing; selected client traffic is "
                "blackholed while unselected traffic remains direct",
                self.interface,
            )

    def _monitor(self) -> None:
        interval = max(self.refresh_interval, 30)
        self._log_status()
        while not self._stop_event.wait(interval):
            if self._dnsmasq is None or self._dnsmasq.poll() is not None:
                raise SetupError("dnsmasq exited")
            if self._dns_proxy is None or not self._dns_proxy.alive():
                raise SetupError("DNS proxy stopped")
            self._log_status()

    def _cleanup(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True
        self.logger.info("client gateway cleanup started")
        if self._dns_proxy:
            self._dns_proxy.stop()
            self._dns_proxy = None
        if self._dnsmasq and self._dnsmasq.poll() is None:
            self._dnsmasq.terminate()
            try:
                self._dnsmasq.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._dnsmasq.kill()
                self._dnsmasq.wait(timeout=5)
        self._dnsmasq = None

        for chain, spec in reversed(self._iptables_inserted):
            run_command(
                ["iptables", "-w", "5", "-D", chain, *spec],
                check=False,
                timeout=10,
            )
        self._iptables_inserted.clear()

        for family, table in (("ip", NFT_FILTER_TABLE), ("ip", NFT_NAT_TABLE)):
            run_command(
                ["nft", "delete", "table", family, table],
                check=False,
                timeout=10,
            )
        self._nft_created = False

        if self._policy_rule_added:
            run_command(
                ["ip", "-4", "rule", "del", "priority", str(POLICY_PRIORITY)],
                check=False,
                timeout=10,
            )
            self._policy_rule_added = False
        if self._policy_routes_added:
            run_command(
                ["ip", "-4", "route", "flush", "table", str(POLICY_TABLE)],
                check=False,
                timeout=10,
            )
            self._policy_routes_added = False

        for path, original in reversed(self._sysctl_restore):
            try:
                write_sysctl(path, original)
            except SetupError:
                pass
        self._sysctl_restore.clear()

        if self.tmp_dir and self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
        self.tmp_dir = None
        self.logger.info("client gateway cleanup complete")

    def run(self) -> int:
        self._install_signal_handlers()
        try:
            self._validate()
            self._load_endpoint()
            self._detect_lan()
            self._check_tools()
            self._check_ports()
            self._create_backup()
            self._cleanup_stale_nft()
            self._cleanup_stale_policy()
            self._cleanup_stale_iptables()
            self._ensure_policy_free()
            self._apply_sysctls()
            self._setup_policy()
            self._setup_nft()
            self._setup_iptables()
            self._start_dnsmasq()
            self._start_dns_proxy()
            self._write_ready()
            self.logger.info(
                "client gateway ready: clients=%s mode=%s lan=%s/%s "
                "dns=%s:%s domains=%d policy_table=%s mark=%s direct_snat=%s",
                ",".join(self.clients),
                self.mode,
                self.lan_dev,
                self.lan_ip,
                self.lan_ip,
                DNS_PROXY_PORT,
                len(self.domains),
                POLICY_TABLE,
                CLIENT_MARK,
                "on" if self.direct_snat else "off",
            )
            self._monitor()
        except BaseException as err:  # noqa: BLE001 - always clean partial setup
            self.logger.error(
                "client routing setup/run failed: %s",
                _short_error(str(err)),
            )
            self._cleanup()
            return 1
        self._cleanup()
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--interface", default="awgspot0")
    parser.add_argument("--options", default="/data/options.json")
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--ready-file")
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
    try:
        gateway = ClientGateway(args)
    except SetupError as err:
        LOGGER.error("client gateway setup failed: %s", _short_error(str(err)))
        return 1
    try:
        gateway.tmp_dir = Path(
            subprocess.check_output(
                ["mktemp", "-d", "/tmp/amneziawg-client.XXXXXX"],
                text=True,
            ).strip()
        )
        os.chmod(gateway.tmp_dir, 0o700)
    except (OSError, subprocess.SubprocessError) as err:
        LOGGER.error("cannot create temporary directory: %s", err.__class__.__name__)
        return 1
    try:
        return gateway.run()
    finally:
        if gateway.tmp_dir and gateway.tmp_dir.exists():
            shutil.rmtree(gateway.tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
