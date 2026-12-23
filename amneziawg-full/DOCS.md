# AmneziaWG Full Test (experimental)

Temporary full IPv4 routing through AmneziaWG for configuring/using Spotify in
Music Assistant. **Do not leave this enabled permanently without reviewing the
Stage 2 routing design.**

## Behavior

- Runs in the HAOS host network namespace.
- Adds `AllowedIPs = 0.0.0.0/0` to a temporary copy of the VPN config.
- Adds a preferred IPv4 default route via the VPN with a **lower metric** than
  the existing host default route. The original default route remains in place
  and becomes active again if the VPN interface disappears.
- Leaves local connected routes (LAN, Docker bridges) untouched.
- Adds direct `/32` routes via the original gateway for the VPN endpoint and
  for explicitly configured `direct_ips` / `direct_hosts`.
- Does **not** change DNS, iptables, or policy rules.
- Aborts before changing routes if an IPv6 default route exists (this test is
  IPv4-only).
- Is manual-start only (`boot: manual`).

## Required settings

The add-on options must include the remote-access VPS so that AutoSSH and the
external Caddy access are not forced into the VPN:

```yaml
vpn_config: /config/awg.conf
direct_ips:
  - 203.0.113.10
direct_hosts:
  - homeassistant.example.com
log_level: info
```

The `direct_hosts` entry is resolved before any routing change. If it cannot be
resolved, the add-on aborts without changing the route.

## Stop/recovery

- Stop the add-on to remove its VPN default route and the direct /32 routes it
  added. The original host default route was never deleted.
- If the add-on or VPN interface dies unexpectedly, the kernel removes routes
  through the interface and the original default route resumes automatically.
- Remote access via the listed VPS does not depend on the VPN being up.

The add-on uses the same `/config/awg.conf` as the other prototypes. The config
contains private keys and must never be committed to the repository.
