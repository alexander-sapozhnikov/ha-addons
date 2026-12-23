# Supertonic 3 RU TTS — Home Assistant add-on

On-device Russian text-to-speech for Home Assistant over the
[Wyoming protocol](https://www.home-assistant.io/integrations/wyoming/), powered
by **Supertonic 3**. This is a fork of
[vpsh-code/ha-addons-supertonic](https://github.com/vpsh-code/ha-addons-supertonic)
(MIT) with a Russian text-preparation pipeline and Wyoming streaming input.

## What is added

- **Real streaming input.** The server handles
  `SynthesizeStart` / `SynthesizeChunk` / `SynthesizeStop` and advertises
  `supports_synthesize_streaming`, so HA can start speaking the first finished
  sentence instead of waiting for the whole answer.
- **Numbers and dates.** Before synthesis the text is passed through
  [ru-normalizr](https://github.com/NickZaitsev/ru-normalizr) (MIT) to expand
  numbers, dates, times and units into grammatically inflected Russian words.
- **No automatic stress dictionary.** Supertonic predicts stress and `ё`
  itself. The previous stress dictionary is not downloaded or loaded; an old
  `/data/russian_accents_full.sacc` is removed on update.
- **Mixed text.** Latin words are left as-is by the normalizer; number
  expansion still applies to the whole sentence. Use the `language` option to
  select the Supertonic language (`ru` by default).

The preprocessing is intentionally applied only for Russian language mode.
No text normalization is done beyond `ru-normalizr`.

## Options

| Option | Default | Description |
|---|---|---|
| `voice` | `F2` | `M1`–`M5`, `F1`–`F5` |
| `language` | `ru` | Supertonic language code (`ru`, `en`, ...) |
| `quality` | `5` | Denoising steps, 2–16 |
| `speed` | `1.0` | Speech speed, 0.5–2.0 |

Models are downloaded on the first start.

## Installation

Add this add-on repository to Home Assistant and install **Supertonic 3 RU TTS**:

```text
https://github.com/alexander-sapozhnikov/ha-addons
```

After the first start, add the Wyoming integration at `127.0.0.1:10300`.
A Supertonic TTS entity (`tts.supertonic3_ru`) becomes available.

In an Assist pipeline select this entity as text-to-speech. The voice selection
in HA is `F2` (or another `F1`–`F5` / `M1`–`M5`). The language used by the
server is the add-on's `language` option; the TTS pipeline's language field
should be `ru`.

## Streaming test

After adding the integration, running the pipeline should show:

```text
tts_output.stream_response = true
```

and the TTS server log will show `Stream sentence` entries before the assistant
run has ended.

## Source and license

This add-on is based on
[vpsh-code/ha-addons-supertonic](https://github.com/vpsh-code/ha-addons-supertonic)
(MIT). The Supertonic 3 models and inference code are by Supertone Inc. under
their own licenses. `ru-normalizr` is by NickZaitsev under MIT.

See [LICENSE](LICENSE).
