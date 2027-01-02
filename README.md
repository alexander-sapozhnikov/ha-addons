# HAOS add-ons

Personal Home Assistant OS add-on repository.

## Contents

- `gigaam-v4/` — Wyoming GigaAM v4 speech-to-text server (port 10301, host network)
- `silero-tts/` — Wyoming Silero TTS RU on ONNX Runtime, no PyTorch (port 10200, host network)
- `supertonic3-ru/` — Wyoming Supertonic 3 RU TTS with streaming and ru-normalizr (port 10300)
- `teratts2-ru/` — Wyoming TeraTTSv2 RU/EN TTS with ONNX, distilled sampler and automatic language tags (port 10302)
- `tiny-vanya/` — Wyoming Tiny Vanya RU/EN TTS on ONNX Runtime, voice M1/F1, sentence-level streaming (port 10303)
- `movie-assistant/` — Telegram search bot + TorrServer movie/series assistant with voice commands, WEB Proxy failover, 50 GB movie limit and unlimited series
- `mcp-fetch/` — Fetch MCP server (Streamable HTTP on port 8905) for Home Assistant AI tools
- `amneziawg-client/` — **experimental Stage 1** AmneziaWG 3.1 client with a single-IP test route (manual start)
- `amneziawg-proxy/` — **experimental test harness** full-tunnel AmneziaWG HTTP proxy for Browser/Playwright
- `amneziawg-full/` — **experimental** full IPv4 host default route with LAN/VPS exceptions, for temporary Spotify setup
- `amneziawg-split/` — **experimental Stage 2** Spotify-only IPv4 routing through AmneziaWG plus an optional default-off LAN client gateway (for example a TV); default route stays direct

GigaAM and Silero use `host_network: true`; Supertonic, TeraTTSv2 and Tiny Vanya
use published ports. Home Assistant connects to GigaAM at `127.0.0.1:10301`,
Silero at `127.0.0.1:10200`, Supertonic at `127.0.0.1:10300`, TeraTTSv2 at
`127.0.0.1:10302`, and Tiny Vanya at `127.0.0.1:10303`.

`amneziawg-client` also uses `host_network: true`, but starts manually and must not
be enabled at boot during Stage 1. Its VPN config belongs at `/config/awg.conf`
on HAOS and must never be committed to this repository.

`amneziawg-proxy` is an isolated test harness used only to verify that traffic can
exit through the VPN. It uses its own network namespace and is not required for the
Stage 1 host-network prototype.

`amneziawg-full` is a temporary host-network full-tunnel test that keeps the original
default route as fallback and excludes explicit VPS/direct IPs. It is not a substitute
for the planned selective routing stage.

`amneziawg-split` is the selective Stage 2 prototype. It keeps the host default route
direct and installs only Spotify destination routes through its own AmneziaWG
interface. It can also act as an opt-in gateway and DNS server for selected LAN
clients; that client feature is off by default and uses dynamic DNS-based or
full-VPN routing. Stop `amneziawg-full` before starting it; both use the same VPN
key. Selective routing is IP-based, so shared CDN addresses used by Spotify
artwork may also take the VPN path. See `amneziawg-split/DOCS.md` for the exact
behavior, TV setup and rollback.

Model files are cached in the add-on's persistent `/data` directory:

- GigaAM: `/data/hf` (`HF_HOME`)
- Silero: `/data/models` (checkpoint per version, downloaded on first start)
- Supertonic: `/data/models` (downloaded on first start)
- TeraTTSv2: `/data/huggingface` (downloaded on first start)
- Tiny Vanya: `/data/models/tiny-vanya` (selected voice, downloaded on first start)

## Install on Home Assistant OS

### Option A — local add-ons (via SSH / Samba)

1. Install the **Advanced SSH & Web Terminal** (or Samba) add-on.
2. Copy both folders to `/addons/` on HAOS, e.g.:

   ```
   /addons/gigaam-v4/
   /addons/silero-tts/
   ```

3. In Home Assistant: **Settings → Apps → App store** (or **Settings → Add-ons → Add-on store**),
   open the three-dot menu → **Check for updates**. The add-ons appear under
   **Local add-ons**.
4. Install and start each add-on.

### Option B — Git repository

1. Push this folder to a Git repository.
2. In the App store: three-dot menu → **Repositories** → add the repository URL.
3. Install the add-ons from the store.

## After installation

Add two Wyoming integrations in Home Assistant (Settings → Devices & Services →
Add Integration → Wyoming):

| Integration | Host | Port |
|---|---|---|
| GigaAM v4 | `127.0.0.1` | `10301` |
| Silero | `127.0.0.1` | `10200` |
| Supertonic 3 RU | `127.0.0.1` | `10300` |
| TeraTTSv2 RU | `127.0.0.1` | `10302` |
| Tiny Vanya | `127.0.0.1` | `10303` |

Then select them in the Assist pipeline (Speech-to-text → GigaAM v4;
Text-to-speech → Supertonic 3 RU, voice `F2`, or Silero, voice `xenia`, or
TeraTTSv2 RU, voice `ru_f1`, or Tiny Vanya, voice `M1`).
