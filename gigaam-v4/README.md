# GigaAM v4 STT add-on

Wyoming speech-to-text server based on GigaAM v4 (ONNX), port **10300** by default.

## Options

| Option | Values | Default | Description |
|---|---|---|---|
| `GIGAAM_V4_VARIANT` | `rnnt` / `ctc` | `rnnt` | Model variant |
| `HF_REPO` | string | `Altushkins/GigaAM-v4-onnx` | Hugging Face model repository |
| `WYOMING_URI` | `tcp://0.0.0.0:<port>` | `tcp://0.0.0.0:10300` | Wyoming listen address and port |

The model is downloaded on first start into `/data/hf` and reused afterwards.

## Integration

Add a Wyoming integration pointing at `127.0.0.1:<port>` (default `10300`).
The entity is created as `stt.*` and selected as Speech-to-text in the
Assist pipeline.
