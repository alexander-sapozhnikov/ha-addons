# AmneziaWG Spotify Split (experimental)

Stage 2 selective-routing add-on for Spotify in Music Assistant. It is the
replacement for the temporary full-tunnel add-on and can run on the same HAOS
host.

## Behavior

- Runs in the HAOS host network namespace and creates its own AmneziaWG
  interface (`awgspot0`) with `Table = off`.
- Leaves the existing IPv4 default route, LAN routes, DNS, iptables and
  policy rules untouched.
- Resolves a fixed list of Spotify API, login, Web API, metadata and artwork
  hostnames, and adds `/32` routes through the VPN for their IPv4 addresses.
- Queries `apresolve.spotify.com` through the VPN for the current Spotify
  access-point list, resolves the returned hostnames and adds their IPv4
  addresses too.
- Refreshes DNS and the access-point list periodically. Old routes stay for a
  grace period and are removed when they have not been seen recently.
- The VPN endpoint is always excluded from the VPN route set.
- IPv6 is not routed; the add-on refuses to start if an IPv6 default route
  exists.
- Is manual-start only (`boot: manual`).

All other destinations continue to use the original direct route. In
particular, HA Core and the add-ons that are not talking to a Spotify
destination keep their normal egress, and remote access through the VPS does
not depend on this tunnel.

## Important: do not run both VPN add-ons

The full-tunnel add-on and this selective add-on use the same AmneziaWG
config and key. **Stop `AmneziaWG Full Test` before starting this add-on.**
This add-on refuses to start if it sees an active AmneziaWG default route.

## Options

```yaml
vpn_config: /config/awg.conf
extra_hosts: []
refresh_interval: 60
stale_after: 1800
log_level: info
```

- `vpn_config` — AmneziaWG config, mounted read-only at `/config/awg.conf`.
- `extra_hosts` — additional hostnames to discover and route through the VPN.
  Use this if a Spotify endpoint is missing from the built-in list.
- `refresh_interval` — seconds between DNS/AP refreshes (15–3600).
- `stale_after` — seconds an unseen route is kept before removal
  (300–86400, at least twice `refresh_interval`).
- `log_level` — `error`, `warning`, `info` or `debug`.

## Limits

This is IP/destination routing, not per-connection SNI inspection. Some
Spotify hosts (notably `accounts.spotify.com`, `open.spotify.com` and
artwork/CDN hosts) are served from shared CDN addresses. Other services
using those same IP addresses would also take the VPN path. The playback
access points and the main Spotify API/login hosts are the precise,
Spotify-specific part of the route set.

The add-on also does not change the host DNS server. Spotify hostnames are
resolved with the normal HAOS resolver; the resulting IPv4 addresses are
routed through the VPN.

## Music Assistant local audio

Music Assistant's **Audio Streaming → Published IP address** must be the LAN
IP of HAOS (for example `192.168.0.116`), not an IP that may be auto-detected
from a VPN interface. That setting is separate from this add-on and is what
the Yandex Station uses to fetch the local Music Assistant stream. Keep it
explicit when the VPN interface is present.

## Stop/recovery

- Stop the add-on to remove its interface and all routes it added. The
  original direct default route was never changed.
- If the route manager or interface dies, the kernel removes routes through
  the interface and the normal direct route remains available.
- If selective routing does not work, stop it and start
  `AmneziaWG Full Test` again; then restart Music Assistant so Spotify can
  reconnect.
- Do not commit `awg.conf` or any private key.
