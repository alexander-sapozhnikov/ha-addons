#!/usr/bin/env python3
"""Create a restricted, temporary AmneziaWG config for the Stage 1 prototype.

The original VPN config is never modified. The generated config:
  * has Table = off;
  * has no PreUp/PostUp/PreDown/PostDown directives;
  * has no DNS or SaveConfig directives;
  * has AllowedIPs limited to exactly one test address.

Private keys are copied to the temporary file but are never printed or logged.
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
    """A safe, value-free configuration validation error."""


def parse_assignments(raw_line: str) -> tuple[str, str]:
    if "=" not in raw_line:
        raise ConfigError("configuration contains a non-assignment line")
    key, value = raw_line.split("=", 1)
    return key.strip(), value.strip()


def read_config(path: Path) -> tuple[list[str], list[str], list[str]]:
    interface_lines: list[str] = []
    peer_lines: list[str] = []
    addresses: list[str] = []
    current_section: str | None = None
    peer_sections = 0
    interface_sections = 0

    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue

        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            if section == "interface":
                interface_sections += 1
                current_section = "interface"
            elif section == "peer":
                peer_sections += 1
                if peer_sections > 1:
                    raise ConfigError("prototype accepts exactly one [Peer] section")
                current_section = "peer"
            else:
                raise ConfigError(f"unsupported section at line {line_no}")
            continue

        if current_section is None:
            raise ConfigError(f"assignment outside a section at line {line_no}")

        key, value = parse_assignments(line)
        key_lower = key.lower()

        if key_lower in HOOKS:
            raise ConfigError(
                f"hook directive {key!r} is not allowed in the prototype"
            )
        if key_lower == "dns":
            continue

        if current_section == "interface":
            if key_lower == "table" or key_lower == "saveconfig":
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
                        raise ConfigError(
                            f"invalid Address at line {line_no}"
                        ) from err
                    max_prefix = 32 if iface.version == 4 else 128
                    if iface.network.prefixlen != max_prefix:
                        raise ConfigError(
                            f"Address at line {line_no} must be a host route"
                        )
                    addresses.append(str(iface))
                interface_lines.append(raw)
            else:
                interface_lines.append(raw)
        else:
            if key_lower == "allowedips":
                continue
            peer_lines.append(raw)

    if interface_sections != 1:
        raise ConfigError("configuration must contain exactly one [Interface]")
    if peer_sections != 1:
        raise ConfigError("configuration must contain exactly one [Peer]")
    if not addresses:
        raise ConfigError("configuration has no Interface Address")

    joined_interface = "\n".join(line for line in interface_lines)
    joined_peer = "\n".join(line for line in peer_lines)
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
    if not joined_interface or not joined_peer:
        raise ConfigError("empty configuration section")

    return addresses, interface_lines, peer_lines


def write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
        file.write(content)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--metadata-out", required=True)
    parser.add_argument("--test-ip", required=True)
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    metadata_path = Path(args.metadata_out)

    if not input_path.is_file():
        print("VPN config file not found", file=sys.stderr)
        return 1

    try:
        test_ip = ipaddress.ip_address(args.test_ip.strip())
    except ValueError:
        print("test_ip must be a single IPv4 or IPv6 address", file=sys.stderr)
        return 1

    try:
        addresses, interface_lines, peer_lines = read_config(input_path)
    except (OSError, ConfigError) as err:
        print(str(err), file=sys.stderr)
        return 1

    if not any(ipaddress.ip_interface(item).version == test_ip.version for item in addresses):
        print(
            "test_ip address family has no matching Interface Address",
            file=sys.stderr,
        )
        return 1

    prefix = 32 if test_ip.version == 4 else 128
    allowed_ip = f"{test_ip}/{prefix}"

    lines = ["[Interface]", "Table = off", *interface_lines, "[Peer]"]
    lines.extend([f"AllowedIPs = {allowed_ip}", *peer_lines])
    write_private(output_path, "\n".join(lines) + "\n")

    metadata = {
        "test_ip": str(test_ip),
        "test_family": test_ip.version,
        "allowed_ip": allowed_ip,
        "interface_addresses": addresses,
    }
    write_private(metadata_path, json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
