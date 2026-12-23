#!/usr/bin/env python3
"""Resolve endpoint and explicitly protected IPv4 exceptions.

Prints one unique IPv4 address per line. The VPN endpoint is always included;
direct_ips/direct_hosts from add-on options are then added.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import sys


def resolve_host(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)
    return [info[4][0] for info in infos]


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: resolve_exceptions.py <options.json> <metadata.json>", file=sys.stderr)
        return 1
    options = json.load(open(sys.argv[1], encoding="utf-8"))
    metadata = json.load(open(sys.argv[2], encoding="utf-8"))
    result: set[str] = set()

    def add_ip(value: str) -> None:
        address = ipaddress.ip_address(value.strip())
        if address.version != 4:
            raise ValueError(f"not IPv4: {value}")
        result.add(str(address))

    try:
        for value in options.get("direct_ips", []) or []:
            add_ip(value)
        for host in options.get("direct_hosts", []) or []:
            resolved = resolve_host(host)
            if not resolved:
                raise ValueError(f"no IPv4 records for {host}")
            for value in resolved:
                add_ip(value)
        endpoint_host = metadata["endpoint_host"]
        endpoint_ips = resolve_host(endpoint_host)
        if not endpoint_ips:
            raise ValueError("VPN endpoint has no IPv4 records")
        for value in endpoint_ips:
            add_ip(value)
    except Exception as err:
        print(f"exception resolution failed: {err}", file=sys.stderr)
        return 1

    for value in sorted(result, key=lambda x: ipaddress.ip_address(x)):
        print(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
