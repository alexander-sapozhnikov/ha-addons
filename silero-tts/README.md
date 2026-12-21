# Silero TTS add-on (ONNX)

Wyoming Russian TTS server based on `silero-tts-onnx` (ONNX Runtime, no PyTorch),
port **10200**.

## Options

| Option | Values | Default | Description |
|---|---|---|---|
| `SILERO_VERSION` | `v5_ru` / `v5_6_ru` | `v5_6_ru` | Model checkpoint |
| `SILERO_VOICE` | `aidar` / `baya` / `kseniya` / `xenia` / `eugene` | `xenia` | Default voice |

The checkpoint is downloaded on first start into `/data/models/<version>`
(~300 MB) and reused afterwards. Numbers, stress and homographs are handled
by the upstream frontend; Latin words are transliterated (with a small
dictionary for Bluetooth / Spotify / YouTube / Wi-Fi).

## Integration

Add a Wyoming integration pointing at `127.0.0.1:10200`.
The entity is created as `tts.*` and selected as Text-to-speech in the
Assist pipeline (voice `xenia`).
