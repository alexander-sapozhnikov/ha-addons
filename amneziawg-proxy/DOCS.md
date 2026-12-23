# AmneziaWG Proxy Test (experimental)

This add-on is a **temporary test harness**, not the final selective-routing
solution. It gives a Playwright/Browser add-on a way to access the internet
through the existing AmneziaWG 3.1 VPN without changing the HAOS host network.

## What it does

- Runs in its **own network namespace** (`host_network` is false).
- Starts the userspace AmneziaWG client with an IPv4 full tunnel inside that
  namespace.
- Creates an endpoint bypass route via its original Docker gateway so the
  encrypted tunnel traffic does not loop.
- Replaces only the default route **inside the add-on namespace**, keeping the
  Docker bridge connected route for incoming proxy connections.
- Starts an HTTP proxy (`gost`) on port `1080` inside the add-on network.
- Does not expose that port to the LAN.
- Does not change HAOS routes, firewall rules, DNS or any other add-on.
- Does not modify Music Assistant.

The add-on is manual-start only.

## Use

1. Make sure `/config/awg.conf` exists on HAOS (the same config as Stage 1).
2. Install this add-on from the repository and start it.
3. Find the add-on's internal IP (for example from the app details). It will
   be on the internal add-on network, normally `172.30.33.x`.
4. Set the Browser add-on option:

   ```yaml
   outgoing_proxy: http://<proxy-add-on-ip>:1080
   ```

5. Restart the Browser add-on and test YouTube through Playwright.
6. After the test, remove `outgoing_proxy` from the Browser add-on and stop
   this add-on.

The proxy has no authentication and is reachable by other add-ons on the
internal Docker network. Do not publish its port on the LAN.

## Test result shown in the log

The add-on logs the external IPv4 address obtained through the VPN and an
HTTPS probe of `youtube.com` before starting the proxy. A successful egress IP
plus the HTTP probe shows that traffic really leaves through the full tunnel.
