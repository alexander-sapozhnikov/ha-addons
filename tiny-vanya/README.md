# Tiny Vanya TTS (ONNX) — Home Assistant add-on

On-device Russian/English text-to-speech over the
[Wyoming protocol](https://www.home-assistant.io/integrations/wyoming/),
powered by [Tiny Vanya](https://huggingface.co/region23/tiny-vanya) **v0.4.14**
on ONNX Runtime (CPU only).

The add-on runs alongside the existing TTS add-ons and does not change them.

## Features

- Voice `M1` (male) by default; `F1` (female) is available as an option.
- Russian and English with the model's own text front end: numbers, dates,
  stress and English words are handled by Tiny Vanya. This add-on adds no
  normalization, transliteration, stress marks or language tags.
- Speed and pitch use the developer defaults (Tiny Vanya 0.4.14: speed 1.2,
  pitch shift three semitones down).
- **Sentence-level streaming input.** Wyoming
  `SynthesizeStart` / `SynthesizeChunk` / `SynthesizeStop` are supported.
  Complete sentences are synthesized as soon as they arrive and their PCM is
  emitted immediately, so playback starts before the assistant has finished
  its answer. Tiny Vanya has no native incremental audio output, so each
  sentence is a separate synthesis call, played in order.
- The selected voice model is downloaded once on first start into
  `/data/models/tiny-vanya` and loaded once at service startup; it stays in
  memory.
- Audio: 24 kHz, mono, 16-bit PCM.
- Boots automatically with Home Assistant OS.

## Options

| Option | Default | Description |
|---|---|---|
| `voice` | `M1` | `M1` (male) or `F1` (female) |
| `threads` | `4` | ONNX Runtime CPU threads |

Speed and pitch are intentionally not configurable in this version.

## Installation

Add the repository
`https://github.com/alexander-sapozhnikov/ha-addons` to the App store, install
**Tiny Vanya TTS (ONNX)** and start it. The first start downloads the selected
voice (about 150 MB).

Then add a **Wyoming** integration in Home Assistant:

| Host | Port |
|---|---|
| `127.0.0.1` | `10303` |

The TTS entity is `tts.tiny_vanya`; choose voice `M1` in the Assist pipeline.
Voice `M1` is the default when the caller does not name one.

## Switching back

The existing Silero, Supertonic and TeraTTSv2 integrations are untouched. To
return to the previous synthesizer, select its TTS entity and voice in the
pipeline settings (for example TeraTTSv2 `tts.teratts2_ru`, voice `ru_m5`, or
enable and start the Silero add-on/integration and use `tts.silero`, voice
`xenia`). No add-on needs to be removed.

## Streaming details

Text is buffered until a sentence boundary (`.`, `!`, `?`, `…` followed by
whitespace or the end of the text, with common abbreviations and decimals
protected) or until more than 300 characters have accumulated. Only then is
the fragment passed to Tiny Vanya. Fragments are synthesized in order with a
lock around the ONNX session and their audio chunks are written in order.
When Home Assistant cancels the response it closes the Wyoming connection;
the in-flight synthesis stops being written and the next stream starts with
a clean buffer.

## Source and license

The Wyoming server structure follows the other TTS add-ons in this repository
(MIT). Tiny Vanya code is Apache-2.0; the voice weights are Dialogs OpenRAIL.
See the model repository for the model license and notices.
