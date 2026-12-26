#!/usr/bin/env python3
"""Small DNS front-end that maintains TTL-aware nftables destination sets.

The Alpine dnsmasq build does not provide nftset, and upstream dnsmasq's
nftset/ipset code does not pass per-record TTLs (nor refresh an existing
element's timeout).  This proxy therefore forwards DNS to a loopback dnsmasq
instance, observes the answers for selected domains, and updates an nftables
set with A-record TTLs.  A configurable grace period keeps an address in the
set at least as long as stale_after, because a client can keep using a cached
address for a long-lived connection.  The lookup response is sent only after
the set update has been attempted, so a client's connection uses the new
route.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import socketserver
import subprocess
import threading
from typing import Iterable

import dns.message
import dns.rdatatype


DEFAULT_MIN_SET_TTL_S = 30
DNS_IO_TIMEOUT_S = 5.0


class NftSetManager:
    """Add discovered IPv4 addresses to a timeout-enabled nftables set."""

    def __init__(
        self,
        table: str,
        set_name: str,
        logger: logging.Logger,
        min_ttl: int = DEFAULT_MIN_SET_TTL_S,
    ) -> None:
        self.table = table
        self.set_name = set_name
        self.logger = logger
        self.min_ttl = max(int(min_ttl), DEFAULT_MIN_SET_TTL_S)
        self._lock = threading.Lock()

    def _validate(self, value: str) -> str | None:
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            return None
        if address.version != 4 or not address.is_global:
            return None
        return str(address)

    def add(self, records: dict[str, int]) -> None:
        """Add addresses and refresh timeouts from the current DNS answer."""
        pending: list[tuple[str, int]] = []
        with self._lock:
            for value, ttl in records.items():
                ip = self._validate(value)
                if not ip:
                    continue
                pending.append((ip, max(int(ttl), self.min_ttl)))

            if not pending:
                return

            commands = [
                f"add element ip {self.table} {self.set_name} "
                f"{{ {ip} timeout {ttl}s }}"
                for ip, ttl in pending
            ]
            try:
                result = subprocess.run(
                    ["nft", "-f", "-"],
                    input="\n".join(commands) + "\n",
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
            except (OSError, subprocess.SubprocessError) as err:
                self.logger.warning(
                    "could not update dynamic nft set: %s", err.__class__.__name__
                )
                return

            if result.returncode != 0:
                self.logger.warning(
                    "nft dynamic set update failed: %s",
                    result.stderr.strip().splitlines()[0][:250]
                    if result.stderr.strip()
                    else "unknown error",
                )
                return

            for ip, ttl in pending:
                self.logger.debug(
                    "dynamic route added/refreshed %s (ttl=%ss)", ip, ttl
                )


class _ThreadingUDPServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True
    max_packet_size = 65535

    proxy: "DnsProxy"


class _ThreadingTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    proxy: "DnsProxy"


class _UDPHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        data, sock = self.request
        proxy: DnsProxy = self.server.proxy
        try:
            response = proxy.forward_udp(data)
            if response:
                proxy.observe(data, response)
                sock.sendto(response, self.client_address)
        except Exception as err:  # noqa: BLE001 - never kill the server thread
            proxy.logger.debug(
                "UDP DNS request failed: %s", err.__class__.__name__
            )


class _TCPHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock: socket.socket = self.request
        proxy: DnsProxy = self.server.proxy
        sock.settimeout(30)
        try:
            while True:
                head = self._read_exact(sock, 2)
                if not head:
                    return
                size = int.from_bytes(head, "big")
                if size == 0:
                    return
                data = self._read_exact(sock, size)
                if not data:
                    return
                response = proxy.forward_tcp(data)
                if not response:
                    return
                proxy.observe(data, response)
                sock.sendall(len(response).to_bytes(2, "big") + response)
        except (OSError, ValueError):
            return
        except Exception as err:  # noqa: BLE001 - never kill the server thread
            proxy.logger.debug(
                "TCP DNS request failed: %s", err.__class__.__name__
            )

    @staticmethod
    def _read_exact(sock: socket.socket, size: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < size:
            chunk = sock.recv(size - len(chunks))
            if not chunk:
                return b""
            chunks.extend(chunk)
        return bytes(chunks)


class DnsProxy:
    """Forward DNS to loopback dnsmasq and update the destination set."""

    def __init__(
        self,
        listen_ip: str,
        listen_port: int,
        upstream_host: str,
        upstream_port: int,
        selected_domains: Iterable[str],
        nft_set: NftSetManager | None,
        logger: logging.Logger,
    ) -> None:
        self.listen_ip = listen_ip
        self.listen_port = listen_port
        self.upstream_host = upstream_host
        self.upstream_port = upstream_port
        self.domains = tuple(sorted({d.strip(".").lower() for d in selected_domains}))
        self.nft_set = nft_set
        self.logger = logger
        self._servers: list[socketserver.BaseServer] = []
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        udp = _ThreadingUDPServer((self.listen_ip, self.listen_port), _UDPHandler)
        udp.proxy = self
        tcp: _ThreadingTCPServer | None = None
        try:
            tcp = _ThreadingTCPServer(
                (self.listen_ip, self.listen_port), _TCPHandler
            )
            tcp.proxy = self
        except Exception:
            udp.server_close()
            raise

        self._servers = [udp, tcp]
        for server, name in ((udp, "dns-udp"), (tcp, "dns-tcp")):
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.2},
                name=name,
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        for server in self._servers:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        for thread in self._threads:
            thread.join(timeout=2)
        self._servers = []
        self._threads = []

    def alive(self) -> bool:
        return bool(self._threads) and all(t.is_alive() for t in self._threads)

    def prime(self, names: Iterable[str]) -> None:
        """Populate the dynamic set for selected names at startup.

        Clients can keep an A record cached across a client-gateway restart.
        Resolving the selected apex names once keeps their routes present even
        while the client only issues AAAA queries or reuses its DNS cache.
        """
        if not self.nft_set:
            return
        for name in sorted({n.strip(".").lower() for n in names}):
            try:
                query = dns.message.make_query(name, "A", use_edns=False)
                wire = query.to_wire()
                response = self.forward_udp(wire)
                if response:
                    self.observe(wire, response)
            except Exception as err:  # noqa: BLE001 - warm-up is best effort
                self.logger.debug(
                    "DNS prime failed for %s: %s", name, err.__class__.__name__
                )

    def _forward_udp(self, data: bytes) -> bytes | None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(DNS_IO_TIMEOUT_S)
            sock.sendto(data, (self.upstream_host, self.upstream_port))
            response, _ = sock.recvfrom(65535)
            return response

    def _forward_tcp(self, data: bytes) -> bytes | None:
        with socket.create_connection(
            (self.upstream_host, self.upstream_port), timeout=DNS_IO_TIMEOUT_S
        ) as sock:
            sock.settimeout(DNS_IO_TIMEOUT_S)
            sock.sendall(len(data).to_bytes(2, "big") + data)
            head = _recv_exact_tcp(sock, 2)
            if not head:
                return None
            size = int.from_bytes(head, "big")
            return _recv_exact_tcp(sock, size)

    def forward_udp(self, data: bytes) -> bytes | None:
        try:
            return self._forward_udp(data)
        except OSError:
            return None

    def forward_tcp(self, data: bytes) -> bytes | None:
        try:
            return self._forward_tcp(data)
        except OSError:
            return None

    def _matches(self, qname: str) -> bool:
        name = qname.rstrip(".").lower()
        return any(name == d or name.endswith("." + d) for d in self.domains)

    def observe(self, query: bytes, response: bytes) -> None:
        """Update the nft set from an A answer for a selected domain."""
        if not self.domains or not self.nft_set:
            return
        try:
            query_message = dns.message.from_wire(query)
            response_message = dns.message.from_wire(response)
        except Exception:
            return
        if not query_message.question:
            return
        qname = query_message.question[0].name.to_text()
        if not self._matches(qname):
            return

        records: dict[str, int] = {}
        for rrset in response_message.answer:
            if rrset.rdtype != dns.rdatatype.A:
                continue
            for rdata in rrset:
                ip = str(rdata.address)
                records[ip] = max(records.get(ip, 0), int(rrset.ttl))
        if records:
            self.logger.debug(
                "selected DNS answer %s -> %d address(es)",
                qname.rstrip("."),
                len(records),
            )
            self.nft_set.add(records)


def _recv_exact_tcp(sock: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(size - len(chunks))
        if not chunk:
            return b""
        chunks.extend(chunk)
    return bytes(chunks)
