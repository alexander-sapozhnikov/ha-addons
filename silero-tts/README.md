# Silero TTS add-on

Wyoming Russian TTS server based on Silero v5 with `ru-normalizr`, port **10200**.

## Options

| Option | Default | Description |
|---|---|---|
| `SILERO_SPEAKER` | `v5_ru` | Speaker model |
| `SILERO_VOICE` | `xenia` | Voice name |
| `SILERO_SAMPLE_RATE` | `48000` | Output sample rate |

Models are cached in `/data/torch` (`TORCH_HOME`).

## Integration

Add a Wyoming integration pointing at `127.0.0.1:10200`.
The entity is created as `tts.*` (voice names from the model) and selected as
Text-to-speech in the Assist pipeline.
