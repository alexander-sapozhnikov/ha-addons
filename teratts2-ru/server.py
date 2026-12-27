#!/usr/bin/env python3
"""Wyoming TTS server for TeraTTSv2.

Adapted from the Supertonic 3 RU Wyoming server structure (MIT), with the
Supertonic engine replaced by TeraTTSv2. Text is automatically wrapped in
<ru>/<en> tags before synthesis.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from functools import partial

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

from text_utils import (
    ensure_language_tags,
    pop_complete_sentences,
    split_language_segments,
    split_sentences,
)
from tts_engine import TeraTTS

_LOGGER = logging.getLogger(__name__)

CHUNK_BYTES = 4096
DEFAULT_VOICE = "ru_f1"
DEFAULT_LANGUAGE = "ru"
TTS_NAME = "teratts2_ru"
TTS_DESCRIPTION = (
    "TeraTTSv2 — local Russian/English ONNX TTS with automatic language tags "
    "and streaming"
)
ATTRIBUTION = Attribution(
    name="TeraSpace",
    url="https://huggingface.co/TeraSpace/TeraTTSv2",
)


class TeraHandler(AsyncEventHandler):
    """One Wyoming client connection."""

    def __init__(
        self,
        reader,
        writer,
        *,
        tts: TeraTTS,
        default_voice: str,
        default_language: str,
        duration_scale: float,
        synth_lock: asyncio.Lock,
    ) -> None:
        super().__init__(reader, writer)
        self.tts = tts
        self.default_voice = default_voice
        self.default_language = default_language
        self.duration_scale = duration_scale
        self.synth_lock = synth_lock

        self._stream_voice: str | None = None
        self._stream_language: str | None = None
        self._text_buf = ""
        self._audio_started = False

    def _voice_and_language(self, voice) -> tuple[str, str]:
        name = voice.name if voice and voice.name else self.default_voice
        language = ""
        if voice and voice.language:
            language = voice.language.split("-")[0].lower()

        if name not in self.tts.voices:
            _LOGGER.warning(
                "Unknown voice %s, falling back to %s",
                name,
                self.default_voice,
            )
            name = self.default_voice
        if language not in ("ru", "en"):
            language = self.default_language
        return name, language

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self._send_info()
            return True

        if Synthesize.is_type(event.type):
            if self._stream_voice is not None:
                return True
            synth = Synthesize.from_event(event)
            await self._synthesize(synth)
            return True

        if SynthesizeStart.is_type(event.type):
            start = SynthesizeStart.from_event(event)
            self._stream_voice, self._stream_language = self._voice_and_language(
                start.voice
            )
            self._text_buf = ""
            self._audio_started = False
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
        voices = []
        for name in self.tts.voices:
            language = "ru" if name.startswith("ru_") else "en"
            voices.append(
                TtsVoice(
                    name=name,
                    description=name,
                    version="2.0",
                    attribution=ATTRIBUTION,
                    installed=True,
                    languages=[language],
                )
            )

        info = Info(
            tts=[
                TtsProgram(
                    name=TTS_NAME,
                    description=TTS_DESCRIPTION,
                    version="2.0",
                    attribution=ATTRIBUTION,
                    installed=True,
                    voices=voices,
                    supports_synthesize_streaming=True,
                )
            ]
        )
        await self.write_event(info.event())

    async def _synthesize(self, synth: Synthesize) -> None:
        voice, language = self._voice_and_language(synth.voice)
        text = synth.text.strip()
        if not text:
            return

        if "<ru>" in text.lower() or "<en>" in text.lower():
            sentences = [text]
        else:
            sentences = split_sentences(text)

        for sentence in sentences:
            await self._speak(sentence, voice, language)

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
                self._stream_language or self.default_language,
            )

    async def _finish_streaming(self) -> None:
        if self._audio_started:
            await self.write_event(AudioStop().event())
            self._audio_started = False
        await self.write_event(SynthesizeStopped().event())
        self._stream_voice = None
        self._stream_language = None
        self._text_buf = ""

    async def _speak(self, sentence: str, voice: str, language: str) -> None:
        sentence = sentence.strip()
        if not sentence:
            return

        tagged = ensure_language_tags(sentence, language)
        _LOGGER.debug("Language-tagged text: %r", tagged)
        _LOGGER.info(
            "Synthesize | voice=%s language=%s text=%r",
            voice,
            language,
            sentence[:100],
        )

        loop = asyncio.get_running_loop()
        segments = split_language_segments(tagged)
        _LOGGER.debug("Synthesis segments: %r", segments)

        for segment in segments:
            async with self.synth_lock:
                wav = await loop.run_in_executor(
                    None,
                    lambda segment=segment: self.tts.synthesize(
                        segment,
                        voice=voice,
                        duration_scale=self.duration_scale,
                    ),
                )

            if not self._audio_started:
                await self.write_event(
                    AudioStart(
                        rate=self.tts.sample_rate,
                        width=2,
                        channels=1,
                    ).event()
                )
                self._audio_started = True

            pcm = TeraTTS.to_int16(wav)
            for offset in range(0, len(pcm), CHUNK_BYTES):
                await self.write_event(
                    AudioChunk(
                        rate=self.tts.sample_rate,
                        width=2,
                        channels=1,
                        audio=pcm[offset : offset + CHUNK_BYTES],
                    ).event()
                )



async def main() -> None:
    parser = argparse.ArgumentParser(description="Wyoming TeraTTSv2 server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=10302)
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    parser.add_argument("--language", default=DEFAULT_LANGUAGE, choices=["ru", "en"])
    parser.add_argument("--duration-scale", type=float, default=1.0)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument(
        "--ruaccent-mode",
        default="full",
        choices=["full", "dictionary"],
    )
    parser.add_argument(
        "--diffusion-model",
        default="distilled",
        choices=["distilled", "teacher"],
    )
    parser.add_argument("--cache-dir", default="/data/huggingface")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    tts = TeraTTS(
        threads=args.threads,
        ruaccent_mode=args.ruaccent_mode,
        diffusion_model=args.diffusion_model,
        cache_dir=args.cache_dir,
    )

    if args.voice not in tts.voices:
        _LOGGER.warning(
            "Configured voice %s not available; using %s",
            args.voice,
            tts.default_voice,
        )
        args.voice = tts.default_voice

    _LOGGER.info(
        "TeraTTSv2 Wyoming server listening on %s:%d (voices=%s)",
        args.host,
        args.port,
        ",".join(tts.voices),
    )

    synth_lock = asyncio.Lock()
    server = AsyncServer.from_uri(f"tcp://{args.host}:{args.port}")
    await server.run(
        partial(
            TeraHandler,
            tts=tts,
            default_voice=args.voice,
            default_language=args.language,
            duration_scale=args.duration_scale,
            synth_lock=synth_lock,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
