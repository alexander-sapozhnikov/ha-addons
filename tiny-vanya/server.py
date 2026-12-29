#!/usr/bin/env python3
"""Wyoming TTS server for Tiny Vanya on ONNX Runtime.

Tiny Vanya has no native incremental audio output: one call synthesizes a
whole utterance. The server therefore keeps the Wyoming streaming input
contract (SynthesizeStart / SynthesizeChunk / SynthesizeStop) and synthesizes
the text sentence by sentence as sentences become complete, emitting the PCM
of each sentence immediately. This is the same streaming model as the other
TTS add-ons in this repository.

The model's own text handling is used as-is: no number normalization, stress
marks, transliteration or language tags are added here.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import re
from pathlib import Path
from typing import Optional

import numpy as np
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncEventHandler, AsyncServer
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeStopped,
)

from tiny_vanya.onnx_infer import Speech
from tiny_vanya.text import NothingToPronounce

_LOGGER = logging.getLogger(__name__)

MODEL_REPO = "region23/tiny-vanya"
MODEL_REVISION = "v0.4.14"
MODEL_VERSION = "0.4.14"
TTS_NAME = "tiny_vanya"
DEFAULT_VOICE = "M1"
VOICES = ("M1", "F1")
CHUNK_BYTES = 4096
# Same sentence-buffer ceiling as the other streaming TTS servers here.
MAX_BUFFER_CHARS = 300

ATTRIBUTION = Attribution(
    name="Region23",
    url="https://huggingface.co/region23/tiny-vanya",
)

# Sentence punctuation followed by whitespace or by the end of the current
# text chunk.
_SENTENCE_END_RE = re.compile(r"[.!?…]+(?:[\"'»”)\]]+)?(?=\s|$)")

# Conservative abbreviation list, only so the streaming splitter does not cut
# after "т.е." or an initial. The fragments are passed to the model unchanged.
_ABBREVIATIONS = {
    "т.е.", "т.п.", "т.д.", "т.к.", "т.н.", "т.о.", "т.ч.", "и т.д.",
    "и т.п.", "г.", "гг.", "ул.", "пр.", "пер.", "д.", "кв.", "корп.",
    "стр.", "рис.", "см.", "им.", "проф.", "доц.", "акад.", "напр.",
    "ок.", "руб.", "коп.", "тыс.", "млн.", "млрд.", "п.", "пп.", "в.",
    "вв.", "н.э.", "и.о.", "зав.", "зам.", "нач.", "отд.", "обл.",
    "гор.", "пос.", "дер.", "с.", "ст.", "ж.д.", "жд.", "мин.",
    "сек.", "ч.", "ед.", "экз.", "Mr.", "Mrs.", "Ms.", "Dr.", "e.g.",
    "i.e.", "etc.", "vs.",
}
_INITIAL_RE = re.compile(r"(?:^|[\s\"'«(])([A-Za-zА-Яа-яЁё])\.$")


def ensure_model(voice: str, model_dir: Path) -> Path:
    """Download the selected voice once into the persistent data directory."""
    from huggingface_hub import hf_hub_download

    model_dir.mkdir(parents=True, exist_ok=True)
    filename = f"onnx/{voice.lower()}.onnx"
    metadata = f"onnx/{voice.lower()}.json"
    model_path = model_dir / filename
    metadata_path = model_dir / metadata
    if not model_path.is_file() or not metadata_path.is_file():
        for name in (filename, metadata):
            hf_hub_download(
                repo_id=MODEL_REPO,
                filename=name,
                revision=MODEL_REVISION,
                local_dir=str(model_dir),
            )
    return model_path


def _is_abbreviation_or_initial(candidate: str) -> bool:
    text = candidate.rstrip(" \t\r\n\"'»”)]")
    lower = text.lower()
    for abbreviation in _ABBREVIATIONS:
        abbreviation_lower = abbreviation.lower()
        if not lower.endswith(abbreviation_lower):
            continue
        before = len(text) - len(abbreviation_lower)
        if before == 0 or not (
            text[before - 1].isalnum() or text[before - 1] == "-"
        ):
            return True
    return bool(_INITIAL_RE.search(text))


def _find_sentence_split(buffer: str) -> Optional[tuple[int, int]]:
    search_from = 0
    while True:
        match = _SENTENCE_END_RE.search(buffer, search_from)
        if match is None:
            return None

        end = match.end()
        candidate = buffer[:end].strip()
        if _is_abbreviation_or_initial(candidate):
            search_from = end
            continue

        # A dot at the end of the current chunk may be the decimal point of a
        # number whose fractional digit arrives with the next chunk.
        if end == len(buffer) and match.group(0) == "." and match.start() > 0:
            if buffer[match.start() - 1].isdigit():
                search_from = end
                continue

        next_start = end
        while next_start < len(buffer) and buffer[next_start].isspace():
            next_start += 1
        return end, next_start


def pop_complete_sentences(
    buffer: str, *, force: bool = False, max_chars: int = MAX_BUFFER_CHARS
) -> tuple[list[str], str]:
    """Split complete sentences off a streaming buffer."""
    sentences: list[str] = []

    while buffer:
        split = _find_sentence_split(buffer)
        if split is None:
            break
        end, next_start = split
        sentence = buffer[:end].strip()
        if sentence:
            sentences.append(sentence)
        buffer = buffer[next_start:].lstrip()

    if force:
        remainder = buffer.strip()
        if remainder:
            sentences.append(remainder)
        buffer = ""
    elif len(buffer) > max_chars:
        cut = buffer.rfind(" ", 0, max_chars)
        if cut <= 0:
            cut = max_chars
        remainder = buffer[:cut].strip()
        if remainder:
            sentences.append(remainder)
        buffer = buffer[cut:].lstrip()

    return sentences, buffer


class TinyVanyaHandler(AsyncEventHandler):
    """One Wyoming client connection."""

    def __init__(
        self,
        reader,
        writer,
        *,
        speech: Speech,
        default_voice: str,
        sample_rate: int,
        synth_lock: asyncio.Lock,
    ) -> None:
        super().__init__(reader, writer)
        self.speech = speech
        self.default_voice = default_voice
        self.sample_rate = sample_rate
        self.synth_lock = synth_lock

        self._stream_voice: str | None = None
        self._text_buf = ""
        self._audio_started = False

    def _voice(self, voice) -> str:
        name = voice.name if voice and voice.name else self.default_voice
        name = name.upper()
        # Accept the old "ru_M1" style voice selection as well.
        if "_" in name:
            name = name.rsplit("_", 1)[-1]
        if name != self.default_voice:
            _LOGGER.warning(
                "Voice %s is not loaded (add-on voice is %s), using %s",
                name,
                self.default_voice,
                self.default_voice,
            )
            name = self.default_voice
        return name

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self._send_info()
            return True

        # HA sends a full Synthesize after the streaming chunks for backwards
        # compatibility. Ignore it while a streaming session is active.
        if Synthesize.is_type(event.type):
            if self._stream_voice is not None:
                return True
            synth = Synthesize.from_event(event)
            await self._synthesize(synth)
            return True

        if SynthesizeStart.is_type(event.type):
            start = SynthesizeStart.from_event(event)
            self._stream_voice = self._voice(start.voice)
            self._text_buf = ""
            self._audio_started = False
            _LOGGER.info("Stream started | voice=%s", self._stream_voice)
            await self.write_event(SynthesizeStart(voice=start.voice).event())
            return True

        if SynthesizeChunk.is_type(event.type):
            if self._stream_voice is None:
                return True
            chunk = SynthesizeChunk.from_event(event)
            self._text_buf += chunk.text
            await self._drain_streaming(force=False)
            return True

        if SynthesizeStop.is_type(event.type):
            if self._stream_voice is not None:
                await self._drain_streaming(force=True)
                await self._finish_streaming()
            return True

        return True

    async def _send_info(self) -> None:
        info = Info(
            tts=[
                TtsProgram(
                    name=TTS_NAME,
                    description=(
                        "Tiny Vanya — local Russian/English ONNX TTS "
                        "with sentence-level streaming"
                    ),
                    version=MODEL_VERSION,
                    attribution=ATTRIBUTION,
                    installed=True,
                    supports_synthesize_streaming=True,
                    voices=[
                        TtsVoice(
                            name=self.default_voice,
                            description=(
                                f"Tiny Vanya {self.default_voice} "
                                f"({'male' if self.default_voice == 'M1' else 'female'})"
                            ),
                            version=MODEL_VERSION,
                            attribution=ATTRIBUTION,
                            installed=True,
                            languages=["ru", "en"],
                        )
                    ],
                )
            ]
        )
        await self.write_event(info.event())

    async def _synthesize(self, synth: Synthesize) -> None:
        voice = self._voice(synth.voice)
        sentences, _ = pop_complete_sentences(synth.text, force=True)
        for sentence in sentences:
            await self._speak(sentence, voice)
        if self._audio_started:
            await self.write_event(AudioStop().event())
            self._audio_started = False

    async def _drain_streaming(self, *, force: bool) -> None:
        sentences, self._text_buf = pop_complete_sentences(
            self._text_buf, force=force
        )
        for sentence in sentences:
            await self._speak(
                sentence,
                self._stream_voice or self.default_voice,
            )

    async def _finish_streaming(self) -> None:
        if self._audio_started:
            await self.write_event(AudioStop().event())
            self._audio_started = False
        await self.write_event(SynthesizeStopped().event())
        self._stream_voice = None
        self._text_buf = ""

    async def _speak(self, sentence: str, voice: str) -> None:
        sentence = sentence.strip()
        if not sentence or not any(char.isalnum() for char in sentence):
            return

        _LOGGER.info("Synthesize | voice=%s text=%r", voice, sentence[:100])
        loop = asyncio.get_running_loop()
        try:
            async with self.synth_lock:
                wav = await loop.run_in_executor(
                    None,
                    lambda: self.speech.speak(sentence, voice=voice),
                )
        except NothingToPronounce:
            _LOGGER.debug("Nothing to pronounce in %r", sentence)
            return

        if not self._audio_started:
            await self.write_event(
                AudioStart(
                    rate=self.sample_rate,
                    width=2,
                    channels=1,
                ).event()
            )
            self._audio_started = True

        pcm = (
            (np.clip(wav, -1.0, 1.0) * 32767.0)
            .round()
            .astype(np.int16)
            .tobytes()
        )
        for offset in range(0, len(pcm), CHUNK_BYTES):
            await self.write_event(
                AudioChunk(
                    rate=self.sample_rate,
                    width=2,
                    channels=1,
                    audio=pcm[offset : offset + CHUNK_BYTES],
                ).event()
            )


async def main() -> None:
    parser = argparse.ArgumentParser(description="Wyoming Tiny Vanya TTS server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=10303)
    parser.add_argument("--voice", default=DEFAULT_VOICE, choices=list(VOICES))
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--model-dir", default="/data/models/tiny-vanya")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    model_path = ensure_model(args.voice, Path(args.model_dir))
    _LOGGER.info(
        "Loading Tiny Vanya %s %s from %s ...",
        MODEL_VERSION,
        args.voice,
        model_path,
    )
    speech = Speech(model_path, threads=args.threads)
    sample_rate = int(speech.config["sample_rate"])
    _LOGGER.info(
        "Tiny Vanya ready | voice=%s | sample_rate=%d Hz | threads=%d",
        args.voice,
        sample_rate,
        args.threads,
    )

    server = AsyncServer.from_uri(f"tcp://{args.host}:{args.port}")
    _LOGGER.info("Wyoming Tiny Vanya listening on %s:%d", args.host, args.port)
    synth_lock = asyncio.Lock()
    await server.run(
        lambda reader, writer: TinyVanyaHandler(
            reader,
            writer,
            speech=speech,
            default_voice=args.voice,
            sample_rate=sample_rate,
            synth_lock=synth_lock,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
