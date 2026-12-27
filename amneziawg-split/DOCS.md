# AmneziaWG Split — Spotify + selected LAN clients (experimental)

Version 0.3.0 adds an optional, default-off **LAN client gateway**. It is
independent of the existing host Spotify route manager, so a problem with the
client gateway does not remove the working Spotify routes.

Two layers can be active at the same time:

1. **Host layer** — the existing Spotify-only routing on the HAOS host.
2. **LAN client layer** — selected LAN IPv4 clients (for example a TV) use
   HAOS as their IPv4 gateway and DNS server. Only their selected traffic uses
   the AmneziaWG tunnel; their other internet and LAN traffic stays direct.

The original IPv4 default route is never replaced. The add-on creates its own
interface (`awgspot0`) with `Table = off`, and its own policy routing table
`5200`.

## Defaults and safety

All new client-routing features are **off by default**:

```yaml
client_routing_enabled: false
client_direct_snat: false
vpn_clients: []
client_routing_mode: domains
youtube_enabled: false
extra_domains: []
```

An upgrade therefore leaves the currently working Spotify-only setup unchanged.
The existing `extra_hosts` option is still used by the Spotify host route
manager and is also added to the client domain list when client routing is on.

Do not run `AmneziaWG Full Test` and this add-on at the same time. They use the
same VPN key. Stop the full-tunnel add-on before starting this one; this add-on
refuses to start if it detects an AmneziaWG default route.

## Options

```yaml
config_source: file
vpn_config: /config/awg.conf
vpn_config_inline: ""
extra_hosts: []
client_routing_enabled: false
client_direct_snat: false
vpn_clients: []
client_routing_mode: domains
youtube_enabled: false
extra_domains: []
refresh_interval: 60
stale_after: 1800
log_level: info
```

### VPN configuration source

- `config_source: file`
  - `vpn_config` is the path to the AmneziaWG configuration, normally
    `/config/awg.conf`.
- `config_source: inline`
  - The full AmneziaWG configuration (including the private key and peer
    parameters) is read from `vpn_config_inline` and materialized into a
    private (mode 600) temporary file before validation.
  - The temporary file is removed when the add-on stops. The config is never
    logged and must never be committed to Git.
  - The file is validated by the same script as file mode. Hooks, multiple
    peers, DNS/Table directives and unsupported interfaces are still rejected
    or stripped according to the existing rules.

**Home Assistant UI limitation:** option fields of schema type `str` are shown
as a single-line text field. The inline config therefore works as follows:

- Through the Supervisor API, a YAML/JSON multiline string, or a direct
  `options.json`, paste the real multiline config.
- In the normal Home Assistant options form, paste a single line with literal
  `\n` escapes. If the value contains no real newline, the add-on converts
  literal `\n` sequences to line breaks before validation.
- Keep private keys out of screenshots, logs and repository history.

**Changing the VPN config requires saving the options and restarting the
add-on.** The tunnel is not hot-reloaded.

### Client gateway options

- `vpn_clients` — list of IPv4 addresses of LAN clients. All must be directly
  connected on the same LAN interface. Example:
  ```yaml
  vpn_clients: [192.168.0.111]
  ```
- `client_routing_mode`:
  - `domains` — only DNS-resolved IPv4 addresses of the selected domains use
    the VPN.
  - `all` — all public IPv4 traffic from the selected clients uses the VPN.
    LAN/private/reserved destinations, DNS to HA and the VPN endpoint remain
    direct.
- `youtube_enabled` — in `domains` mode, add the built-in YouTube profile:
  `youtube.com`, `youtu.be`, `googlevideo.com`, `ytimg.com`,
  `youtubei.googleapis.com`, `youtube.googleapis.com`,
  `youtube-nocookie.com`, `ggpht.com`.
- `client_direct_snat` — optional, default off. When enabled, direct IPv4
  internet traffic from the selected clients is SNATed to the HA LAN address
  (`oifname` is the LAN interface, destination not in the private/reserved
  set). Replies then return through HA, making the direct path symmetric.
  Local destinations, VPN-marked traffic and host Spotify routes are not
  affected. It adds a return hop and may be faster or slower; use it as a
  diagnostic or for this specific reverse-path case.
- `extra_domains` — additional domains/suffixes for client routing in
  `domains` mode. Matching is suffix-based (`example.com` also matches
  `www.example.com`).
- `extra_hosts` — existing host-route option. In `domains` mode its valid
  domain names are also added to the client domain list.
- `refresh_interval` — refresh/status interval (15–3600 seconds).
- `stale_after` — grace period for unseen host routes **and** the minimum time a
  client dynamic A-record stays in the nft set. The effective client timeout
  is `max(DNS TTL, stale_after)`. This keeps short-TTL CDN addresses from
  disappearing under an already established client connection.
- `log_level` — `error`, `warning`, `info`, `debug`. Use `debug` to see DNS
  queries in the add-on log.

In `domains` mode the client list also always includes the broad Spotify
domains `spotify.com`, `spotifycdn.com`, `scdn.co` and the narrow Google
connectivity-check endpoints `clients3.google.com`, `clients4.google.com`,
`connectivitycheck.gstatic.com` and `connectivitycheck.android.com`. The
latter are not YouTube content and do not route all Google traffic; without
them a TV whose ISP blocks Google connectivity probes can falsely conclude
that the network is unavailable. The optional YouTube profile adds the
YouTube domains listed above.

No static YouTube IP addresses are configured. YouTube addresses come only
from DNS answers and are inserted into a timeout-enabled nftables set.

## What the client gateway sets up

Before any network change, the client gateway writes a backup under
`/data/backups/client-routing-<UTC>/`:

- `options.json` (the complete add-on options, containing any inline VPN key —
  directory mode 700, file mode 600);
- `network.txt` with IPv4/IPv6 addresses, routes, policy rules, nftables and
  iptables state, and the relevant sysctl values.

The backup path is logged; its contents are never logged.

The gateway then:

- Validates the client list, the on-link LAN interface and the HA LAN address.
- Enables IPv4 forwarding if it is not already enabled.
- Sets the `awgspot0` `rp_filter` to loose (2) only if strict reverse-path
  filtering would otherwise be effective; it leaves `all.rp_filter` alone and
  never disables IPv6.
- Adds policy routing table `5200`:
  - `default dev awgspot0` with metric 0;
  - `blackhole default` with metric 1000;
  - rule `priority 5200 fwmark 0x100/0x100 lookup 5200`.
- Adds nftables tables `amneziawg_split` and `amneziawg_split_nat`:
  - marks selected client packets with `0x100`;
  - redirects plain client DNS (port 53) to the gateway DNS proxy;
  - drops port 853 (DoT/DoQ) from selected clients;
  - masquerades selected client traffic only when it leaves `awgspot0`;
  - optionally (with `client_direct_snat`) masquerades direct client internet
    traffic to the HA LAN address, excluding local/private/reserved
    destinations;
  - drops ICMP redirects on the LAN interface so clients keep HA as gateway.
- Adds narrowly scoped iptables ACCEPT rules for the selected clients
  (`INPUT` for DNS on port 5335 and `FORWARD` in both directions) to override a
  possible Docker/HAOS `FORWARD DROP` policy. It never flushes or deletes
  system rules.
- Starts a loopback-only dnsmasq (cache/upstream/AAAA filter) and a DNS proxy
  bound to the HA LAN IP.
- Removes only its own rules/tables on stop. It does not touch existing system
  policy rules, routes or DNS.

If the client setup fails, the add-on logs the reason, removes its partial
client state, and keeps the host Spotify-only routing running.

## DNS behavior

The Alpine dnsmasq build in the image is compiled without nftset support, and
the upstream nftset/ipset support does not pass per-record TTLs reliably. A
small DNS proxy therefore sits in front of dnsmasq:

1. Client DNS is intercepted to `192.168.0.116:5335` (the HA LAN IP) by
   nftables DNAT.
2. The proxy forwards the query to loopback dnsmasq on `127.0.0.1:1053`.
3. For selected domains, the proxy reads every A record (including the final A
   records after a CNAME), then adds/refreshes the address in the nftables
   timeout set using the DNS TTL with a minimum of `stale_after`.
4. The response is sent to the client only after the set update is attempted,
   so the first connection can see the new route. On startup the gateway also
   resolves every selected domain once in a background worker, so routes exist
   even if a client still has the A record cached from before a restart.
5. Addresses expire by the kernel TTL/timeout. A later DNS answer refreshes an
   existing element's timeout; old addresses are removed when their timeout
   expires.

The proxy handles both UDP and TCP DNS. AAAA answers are suppressed by dnsmasq
for these clients, so clients use IPv4 for selected services without globally
disabling IPv6.

### DNS caveats

- The TV must use **`192.168.0.116` as its DNS server** (or use the HA gateway,
  with port 53 intercepted). If the TV points DNS at the router
  (`192.168.0.1`), the DNS query is answered on-link by the router and never
  reaches HA. If the TV uses a public DNS address while its IPv4 gateway is HA,
  port 53 is intercepted; this does not catch encrypted DNS.
- DoH (DNS over HTTPS, usually TCP 443) cannot be identified at the packet
  level and is not blocked. Disable "Private DNS"/DoH on the TV if bypass is
  observed. DoT/DoQ on port 853 is dropped.
- DNS is bound to the HA LAN IP and is not published to the internet; do not
  create a port forward to it. Other LAN clients are not redirected, but a LAN
  device that explicitly queries `192.168.0.116:5335` can use the resolver.
- The proxy and dnsmasq are per-add-on processes. If the add-on stops, client
  DNS and the gateway stop. Revert the TV to the router before stopping.
- A client dynamic address is kept for `max(DNS TTL, stale_after)`. The TTL
  still refreshes the nft timeout; the grace period prevents a short-TTL CDN
  address from disappearing while the TV still has a cached address or a
  long-lived connection. Old addresses are removed after that expiry.

## IPv6

IPv6 is left enabled globally. This is intentional so Matter/Thread and other
IPv6-only local services continue to work. For selected clients, AAAA answers
are suppressed, so services reached through the gateway use IPv4.

Residual limitation: if the TV also receives a global IPv6 prefix and an IPv6
default route from the router, the TV can still reach IPv6-only destinations
directly without passing through HA. The add-on cannot stop that from the HA
host. If you observe such bypass, disable IPv6 on the TV (not globally on HA).
The add-on does not change the router's RA/DHCPv6 or firewall.

## TV configuration (example)

On the TV, set a static IPv4 configuration:

```text
IPv4 address: 192.168.0.111
Subnet mask:  255.255.255.0
Gateway:      192.168.0.116   (HAOS)
DNS:          192.168.0.116   (HAOS)
```

Reboot the TV after changing DNS/gateway. The router (`192.168.0.1`) does not
need changes. LAN traffic, DLNA and TorrServer stay direct; only the selected
public IPv4 traffic is marked for the VPN.

The add-on detects the LAN interface and HA address automatically from the
route to the first client. All `vpn_clients` must be on the same directly
connected LAN.

## Testing and expected behavior

1. **Existing Spotify** (client routing still off or on):
   - The host Spotify routes still use `awgspot0`; other host traffic and
     remote HA access remain direct.
   - The full-tunnel add-on remains stopped.
2. **TV full VPN mode** (`client_routing_mode: all`):
   - All public IPv4 from the TV goes through the tunnel.
   - Private/LAN destinations, DNS to HA and the VPN endpoint remain direct.
   - If the VPN is unavailable, selected external traffic is blackholed while
     direct LAN traffic and DNS behavior continue.
3. **TV domain mode** (`client_routing_mode: domains`, `youtube_enabled: true`):
   - YouTube domains resolve to A records that are dynamically added to the
     nft set and marked.
   - A site that is **not** in the set (for example Kinopoisk) resolves and
     uses the direct route.
4. **Local services**: TV ↔ DLNA/TorrServer on the LAN should be direct.
5. **Restart**: stop/start the add-on; the old nftables entries/rules are
   removed and rebuilt. If the client setup fails, Spotify-only routing remains.
6. **Other devices**: only the listed `vpn_clients` are marked/NATed/redirected.
   Verify another LAN device and external HA access independently.

Use `log_level: debug` while discovering missing domains. dnsmasq logs the
query names (`query[A] ...`); the client gateway logs dynamic set additions and
a periodic status line with:

- client count and mode;
- `vpn_iface=up|DOWN`;
- handshake age;
- `domain_routes=<count>` (the dynamic nft set);
- `host_routes=<count>` (host Spotify routes via `awgspot0`).

## Kill switch and failure handling

The policy table contains both the tunnel default route and a `blackhole
default` route (metric 1000). If `awgspot0` disappears, the tunnel route
disappears but the blackhole route and policy rule remain, so marked client
traffic is dropped rather than leaked to the direct route. Unmarked traffic
continues directly.

If client routing is active, the main add-on process keeps the client gateway
running when the VPN interface or host Spotify route manager fails, logging
that the gateway is degraded. Restart the add-on to restore the tunnel. If the
VPN server is merely unreachable, the interface exists and selected packets
are sent into the tunnel and dropped; direct traffic continues.

This is fail-closed for the configured **selected** traffic, not for the whole
TV. If the add-on itself stops, all of its gateway/DNS rules are removed; the
TV has no working DNS/gateway until it is reconfigured or the add-on is
started again.

## Rollback

Before stopping or removing the add-on, restore the TV to:

```text
Gateway: 192.168.0.1    (router)
DNS:     192.168.0.1    (router)
```

Then reboot the TV. Stop the add-on; it removes its nftables tables, policy
rule/table and scoped iptables rules, restores any sysctl it changed, and
removes its temporary files. The original direct default route was never
changed.

If selective routing is not desired, simply leave `client_routing_enabled`
false. The host Spotify-only behavior remains. The backup add-on
`AmneziaWG Full Test` can be started again if needed; do not run it together
with this one.

## Music Assistant

Music Assistant's **Audio Streaming → Published IP address** must remain the
HA LAN IP (for example `192.168.0.116`), not an address auto-detected from the
VPN interface. This is separate from this add-on and keeps local playback to
the Yandex Station working.

## Limitations

- IPv4 only for the client gateway; IPv6 is deliberately not globally disabled
  and is subject to the router's IPv6/RA behavior described above.
- One directly connected LAN interface, all clients on the same on-link subnet.
- `vpn_clients` accepts individual IPv4 addresses, not CIDR ranges.
- DNS routing is destination based. Shared CDN addresses can route unrelated
  services that happen to use the same IP; conversely, a missing domain requires
  adding it to `extra_domains` or debugging the actual queries.
- Encrypted DNS (DoH on TCP 443) is not intercepted. DoT/DoQ on 853 is dropped.
- The host Spotify and client routing share the same `awgspot0` tunnel; stopping
  the add-on stops both layers.
- If the TV uses a VPN client of its own, the HA gateway cannot see or control
  that traffic.
- The client DNS proxy is reachable on the HA LAN IP (port 5335). It is not a
  public resolver because nothing is port-forwarded, but do not expose that
  port to the internet.

## Security notes

- Never commit `awg.conf`, a private key, or `vpn_config_inline` values.
- `/data/options.json` and backups contain secrets. Backups are created as
  mode-600 files in a mode-700 directory; protect and delete them when no longer
  needed.
- The add-on needs `NET_ADMIN`, host networking and `/dev/net/tun`. It changes
  the host's nftables/iptables policy-routing state for the selected clients
  and restores its own changes on stop.
- The configuration and key material are never printed to the add-on log.
