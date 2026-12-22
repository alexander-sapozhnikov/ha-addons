# HAOS add-ons

Personal Home Assistant OS add-on repository.

## Contents

- `gigaam-v4/` — Wyoming GigaAM v4 speech-to-text server (port 10300, host network)
- `silero-tts/` — Wyoming Silero TTS RU on ONNX Runtime, no PyTorch (port 10200, host network)
- `mcp-fetch/` — Fetch MCP server (Streamable HTTP on port 8905) for Home Assistant AI tools

Both add-ons use `host_network: true`, so Home Assistant connects to them at
`127.0.0.1:10300` (STT) and `127.0.0.1:10200` (TTS) — the same addresses as in the
old Container setup.

Model files are cached in the add-on's persistent `/data` directory:

- GigaAM: `/data/hf` (`HF_HOME`)
- Silero: `/data/models` (checkpoint per version, downloaded on first start)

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
| GigaAM v4 | `127.0.0.1` | `10300` |
| Silero | `127.0.0.1` | `10200` |

Then select them in the Assist pipeline (Speech-to-text → GigaAM v4,
Text-to-speech → Silero, voice `xenia`).
