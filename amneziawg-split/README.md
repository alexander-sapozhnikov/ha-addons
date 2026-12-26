# AmneziaWG Split — Spotify + selected LAN clients

Experimental selective routing: Spotify destinations go through AmneziaWG on the
HAOS host, and optionally selected LAN clients (for example a TV) can use HA as
their gateway and DNS server for full-VPN or domain-based routing. The client
feature is off by default; the original default route is never replaced.

See [DOCS.md](DOCS.md). Do not store the VPN config or private keys here.
