#!/usr/bin/env python3
"""Check for address conflicts before the prototype creates its test route.

Only address families and network prefixes are printed. The VPN config values
(keys, endpoints) are not read here.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import subprocess
import sys


def run_json(*args: str):
    return json.loads(
        subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL)
    )


def local_networks() -> tuple[list[str], list[ipaddress._BaseNetwork]]:
    addresses: list[str] = []
    networks: list[ipaddress._BaseNetwork] = []
    data = run_json("ip", "-j", "addr", "show")
    for iface in data:
        for item in iface.get("addr_info", []):
            if item.get("family") not in ("inet", "inet6"):
                continue
            local = item.get("local")
            prefix = item.get("prefixlen")
            if not local or prefix is None:
                continue
            try:
                iface_obj = ipaddress.ip_interface(f"{local}/{prefix}")
            except ValueError:
                continue
            addresses.append(str(iface_obj.ip))
            networks.append(iface_obj.network)
    return addresses, networks


def route_networks() -> list[ipaddress._BaseNetwork]:
    networks: list[ipaddress._BaseNetwork] = []
    for family in ("-4", "-6"):
        try:
            routes = run_json("ip", family, "-j", "route", "show", "table", "main")
        except Exception:
            continue
        for route in routes:
            dst = route.get("dst")
            if not dst or dst == "default":
                continue
            try:
                network = ipaddress.ip_network(dst, strict=False)
            except ValueError:
                continue
            networks.append(network)
    return networks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--metadata", required=True)
    args = parser.parse_args()

    try:
        metadata = json.load(open(args.metadata, encoding="utf-8"))
        vpn_addresses = [
            ipaddress.ip_interface(item)
            for item in metadata.get("interface_addresses", [])
        ]
        test_ip = ipaddress.ip_address(metadata["test_ip"])
    except Exception as err:
        print("cannot read generated metadata", file=sys.stderr)
        return 1

    local_addresses, local_nets = local_networks()
    routes = route_networks()
    all_nets = [*local_nets, *routes]
    conflicts: list[str] = []

    for iface_address in vpn_addresses:
        if str(iface_address.ip) in local_addresses:
            conflicts.append(f"VPN address {iface_address.ip} is already assigned")
        network = iface_address.network
        for existing in all_nets:
            if network.overlaps(existing):
                conflicts.append(
                    f"VPN address {iface_address} overlaps existing network {existing}"
                )
                break

    if str(test_ip) in local_addresses:
        conflicts.append(f"test IP {test_ip} is a local host address")
    for existing in all_nets:
        if test_ip in existing:
            conflicts.append(f"test IP {test_ip} is inside existing network {existing}")
            break

    if conflicts:
        for item in conflicts:
            print(item, file=sys.stderr)
        return 2

    print("Address conflict check: OK")
    print(
        f"Test IP: {test_ip}; "
        f"VPN interface addresses: {len(vpn_addresses)}; "
        f"local/route networks checked: {len(all_nets)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
