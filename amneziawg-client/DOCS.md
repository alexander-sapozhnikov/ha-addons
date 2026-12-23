# AmneziaWG Client (Stage 1 prototype)

This is an **experimental Stage 1 prototype** for Home Assistant OS. It is
intended to prove one narrow thing: that a host-network add-on can bring up an
AmneziaWG 3.1 interface and route **one test IP** through it without changing
the HAOS default route or system DNS.

It is **not** the final selective-routing add-on. Domain routing, automatic
reconnects and Home Assistant monitoring entities are intentionally left for
Stage 2.

## What the stage 1 prototype does

- Runs on the HAOS host network (`host_network: true`).
- Requests only `NET_ADMIN` and `/dev/net/tun`.
- Starts the userspace AmneziaWG client from the pinned upstream image
  `devopsigor/amneziawg:v3.1.20261221-1`.
- Reads the VPN config read-only from `/config/awg.conf`.
- Uses `Table = off`, removes pre/post hook directives, strips DNS, and limits
  `AllowedIPs` to exactly the configured single test address.
- Adds exactly one route in the main table: `<test_ip>/32` (or `/128`) via the
  prototype interface.
- Does not change the HAOS default route, DNS, firewall rules or existing
  interfaces.
- On stop, error, interface loss or repeated loss of the test target, removes
  its route and interface.

The add-on is `boot: manual` on purpose. It does not start after a reboot.

## Prerequisites

- Home Assistant OS on amd64.
- A native AmneziaWG 3.1 `.conf` (or equivalent text config) with exactly one
  `[Interface]` and one `[Peer]`.
- The config must have an `Address` matching the test-IP address family.
- The test IP must not be a local address or overlap an existing local/route
  network.
- The test IP should answer HTTPS on port 443. Optionally set `probe_host` so
  the test request uses a proper TLS hostname, for example:
  `test_ip = 8.47.69.7`, `probe_host = example.com`.

## Install

1. Add the repository:
   `https://github.com/alexander-sapozhnikov/ha-addons`
   (Settings → Apps / Add-ons → App store → Repositories).
2. Reload the store and install **AmneziaWG Client**.
3. Do not start it yet.
4. Copy the VPN config to the HA configuration directory **on HAOS**:

   ```sh
   install -d -m 700 /config
   install -m 600 /path/to/awg.conf /config/awg.conf
   ```

   The config contains private keys. It must **never** be committed to Git,
   copied into the add-on source folder, or pasted into logs.
5. Set add-on options in the UI, for example:

   ```yaml
   vpn_config: /config/awg.conf
   test_ip: 8.47.69.7
   probe_host: example.com
   interface: awgtest0
   log_level: info
   ```

6. Start the add-on manually and inspect its log.

## Options

| Option | Meaning |
|---|---|
| `vpn_config` | Read-only path to the native AmneziaWG config. |
| `test_ip` | A single IPv4 or IPv6 address. Only this address is routed into the tunnel. |
| `probe_host` | Optional hostname used with `curl --resolve` to test the configured IP with the correct SNI/Host header. |
| `interface` | Unique interface name (1–15 characters). Default `awgtest0`. |
| `log_level` | `error`, `warning`, `info` or `debug`. |

## Required evidence from a test run

- `awg-quick up` succeeds and the interface exists.
- A route lookup for the test IP uses the prototype interface.
- The test IP answers over HTTPS through the tunnel.
- The AmneziaWG handshake is confirmed.
- The IPv4/IPv6 default routes remain unchanged.
- Stopping the add-on removes the interface and the test route.
- A second start does not leave duplicate routes.

The add-on writes before/after network snapshots under `/data/runs/` inside
the add-on. They are for diagnosing the prototype and are not committed to the
repository.

## Safety boundaries

- No default route is added by the script; `awg-quick` is explicitly given
  `Table = off`.
- PreUp/PostUp/PreDown/PostDown directives are rejected, not executed.
- No system DNS change is made; `DNS` is removed from the temporary config.
- No kill switch is installed.
- No kernel module is installed or loaded.
- No firewall rule is intentionally changed.
- The config path is read-only from inside the add-on.

This is still an experimental add-on. Stop it after the Stage 1 checks. Do not
enable it on boot until Stage 2 has been designed and tested.
