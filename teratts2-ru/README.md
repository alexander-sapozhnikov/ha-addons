# TeraTTSv2 RU TTS — Home Assistant add-on

On-device Russian/English text-to-speech for Home Assistant over the
[Wyoming protocol](https://www.home-assistant.io/integrations/wyoming/),
powered by **TeraTTSv2**.

Text-to-speech powered by
[TeraTTSv2 by TeraSpace](https://huggingface.co/TeraSpace/TeraTTSv2).

## Features

- **Local, no cloud API.** The add-on downloads the ONNX model from Hugging
  Face on first start and then synthesizes locally.
- **Russian and English.** Text is automatically wrapped in the required
  `<ru>…</ru>` or `<en>…</en>` tags when the caller does not provide them.
  Mixed-language sentences are split into script runs, so an English phrase
  inside Russian text gets its own `<en>` segment (and vice versa). ASCII
  digits are always assigned to the Russian segment, so numbers are expanded
  in Russian. Text that already contains tags is passed through unchanged.
- **Distilled sampler** by default (`distilled`), with optional `teacher`.
- **Russian stress marking** and number expansion are handled by the
  TeraTTSv2 runtime. `ruaccent_mode: full` uses the bundled neural graphs;
  `dictionary` is the lighter dictionary-only mode.
- **Streaming input** via Wyoming `SynthesizeStart` / `SynthesizeChunk` /
  `SynthesizeStop`, with sentence-level audio chunks. Language-tagged
  segments inside a sentence are synthesized separately; this avoids a
  TeraTTSv2 bug where multiple tags in one call can produce long silent gaps.
- **10 voice styles**: `ru_f1`, `ru_f2`, `ru_m1`, `ru_m5`, `eng_f3`,
  `eng_f4_whisper`, `eng_f5`, `eng_m2_whisper`, `eng_m3`, `eng_m4`.
  `ru_f1` and `ru_m5` are the recommended Russian voices.

## Options

| Option | Default | Description |
|---|---|---|
| `voice` | `ru_f1` | Voice style used when the caller does not specify one |
| `language` | `ru` | Fallback language for untagged text with no Cyrillic/Latin letters |
| `duration_scale` | `1.0` | Speech duration factor; higher is slower |
| `threads` | `4` | ONNX Runtime CPU threads |
| `ruaccent_mode` | `full` | `full` (neural RUAccent) or `dictionary` (faster, lower memory) |
| `diffusion_model` | `distilled` | `distilled` (8-step, fast) or `teacher` |
| `debug_logging` | `false` | Verbose logging |

## Installation

This add-on is part of
[alexander-sapozhnikov/ha-addons](https://github.com/alexander-sapozhnikov/ha-addons).
Install it from that repository in the Home Assistant App store.

1. Start the add-on. The first start downloads about 1.2 GB of model files
   into `/data/huggingface`; later starts use the cache.
2. In Home Assistant add a **Wyoming** integration:

   | Host | Port |
   |---|---|
   | `127.0.0.1` | `10302` |

3. A TTS entity named **TeraTTSv2 RU TTS** becomes available. Select it in
   the Assist pipeline or use it in TTS scripts.

There is no automatic mDNS discovery in this version; add the Wyoming
integration manually with the host and port above.

## Test

The model is loaded with the pinned revision in `tts_engine.py`. A short
startup log line `TeraTTSv2 ready` confirms that the model is loaded. The
first synthesis downloads the model if it is not cached yet.

## Model and licensing

The model weights are not bundled in the image. They are downloaded from
[`TeraSpace/TeraTTSv2`](https://huggingface.co/TeraSpace/TeraTTSv2) at
runtime. The model license is the TeraTTSv2 Open RAIL-M with a commercial
attribution condition; see `THIRD_PARTY_NOTICES.md` and the model repository.

The Wyoming server structure is adapted from the Supertonic 3 RU add-on in
this repository (MIT). See `LICENSE`.
