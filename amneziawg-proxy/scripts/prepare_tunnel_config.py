#!/usr/bin/env python3
"""Create a temporary full-tunnel IPv4 config for the isolated proxy add-on.

Private keys are copied to the temporary file but are never printed.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
from pathlib import Path


HOOKS = {"preup", "postup", "predown", "postdown"}
STRIP_INTERFACE = {"dns", "table", "saveconfig"}


class ConfigError(Exception):
    pass


def parse_assignments(raw_line: str) -> tuple[str, str]:
    if "=" not in raw_line:
        raise ConfigError("configuration contains a non-assignment line")
    key, value = raw_line.split("=", 1)
    return key.strip(), value.strip()


def write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
        file.write(content)


def read_config(path: Path):
    interface_lines: list[str] = []
    peer_lines: list[str] = []
    addresses: list[str] = []
    dns_servers: list[str] = []
    endpoint = ""
    section = None
    interface_count = 0
    peer_count = 0

    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1].strip().lower()
            if name == "interface":
                interface_count += 1
                section = "interface"
            elif name == "peer":
                peer_count += 1
                if peer_count > 1:
                    raise ConfigError("proxy add-on accepts exactly one [Peer]")
                section = "peer"
            else:
                raise ConfigError(f"unsupported section at line {line_no}")
            continue
        if section is None:
            raise ConfigError(f"assignment outside section at line {line_no}")
        key, value = parse_assignments(line)
        key_lower = key.lower()
        if key_lower in HOOKS:
            raise ConfigError(f"hook directive {key!r} is not allowed")
        if key_lower == "dns":
            for item in value.split(","):
                item = item.strip()
                if item:
                    dns_servers.append(item)
            continue
        if section == "interface":
            if key_lower in STRIP_INTERFACE:
                continue
            if key_lower == "address":
                if not value:
                    raise ConfigError(f"empty Address at line {line_no}")
                for item in value.split(","):
                    item = item.strip()
                    if not item:
                        raise ConfigError(f"empty Address item at line {line_no}")
                    try:
                        iface = ipaddress.ip_interface(item)
                    except ValueError as err:
                        raise ConfigError(f"invalid Address at line {line_no}") from err
                    if iface.version != 4:
                        raise ConfigError("proxy add-on currently supports IPv4 Address only")
                    if iface.network.prefixlen != 32:
                        raise ConfigError(f"Address at line {line_no} must be /32")
                    addresses.append(str(iface))
                interface_lines.append(raw)
            else:
                interface_lines.append(raw)
        else:
            if key_lower == "allowedips":
                continue
            if key_lower == "endpoint":
                endpoint = value
            peer_lines.append(raw)

    if interface_count != 1:
        raise ConfigError("configuration must contain exactly one [Interface]")
    if peer_count != 1:
        raise ConfigError("configuration must contain exactly one [Peer]")
    if not addresses:
        raise ConfigError("configuration has no IPv4 Interface Address")
    if not endpoint:
        raise ConfigError("configuration has no Peer Endpoint")
    for required in ("PrivateKey", "Address"):
        if not any(
            line.split("=", 1)[0].strip().lower() == required.lower()
            for line in interface_lines
            if "=" in line
        ):
            raise ConfigError(f"missing Interface {required}")
    for required in ("PublicKey", "Endpoint"):
        if not any(
            line.split("=", 1)[0].strip().lower() == required.lower()
            for line in peer_lines
            if "=" in line
        ):
            raise ConfigError(f"missing Peer {required}")
    return addresses, dns_servers, endpoint, interface_lines, peer_lines


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--metadata-out", required=True)
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    metadata_path = Path(args.metadata_out)
    if not input_path.is_file():
        print("VPN config file not found", file=sys.stderr)
        return 1
    try:
        addresses, dns_servers, endpoint, interface_lines, peer_lines = read_config(input_path)
    except (OSError, ConfigError) as err:
        print(str(err), file=sys.stderr)
        return 1

    lines = ["[Interface]", "Table = off", *interface_lines, "[Peer]"]
    lines.extend(["AllowedIPs = 0.0.0.0/0", *peer_lines])
    write_private(output_path, "\n".join(lines) + "\n")

    endpoint_host = endpoint
    endpoint_port = "51820"
    if endpoint.startswith("["):
        # IPv6 endpoint bracket notation; not used by this IPv4 test.
        endpoint_host = endpoint
    elif endpoint.count(":") == 1:
        endpoint_host, endpoint_port = endpoint.rsplit(":", 1)

    metadata = {
        "addresses": addresses,
        "dns_servers": dns_servers,
        "endpoint": endpoint,
        "endpoint_host": endpoint_host,
        "endpoint_port": endpoint_port,
    }
    write_private(metadata_path, json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
