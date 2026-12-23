#!/usr/bin/env python3
"""Wyoming TTS server for Supertonic 3 with Russian text preparation.

Forked from vpsh-code/ha-addons-supertonic (MIT), with:
  * real Wyoming streaming input (SynthesizeStart/Chunk/Stop);
  * sentence buffering for streaming;
  * ru-normalizr number/date expansion before synthesis;
  * Russian stress/ё dictionary lookup.

Run:
    python server.py --onnx-dir ... --voice-dir ... --dict ... --port 10300
"""

import argparse
import asyncio
import logging
from functools import partial
from pathlib import Path
from typing import Optional

import numpy as np
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import Attribution, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncEventHandler, AsyncServer
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeStopped,
)

from ru_text import RussianTextNormalizer, pop_complete_sentences
from tts_engine import AVAILABLE_LANGS, SupertonicTTS, Style, load_voice_style

_LOGGER = logging.getLogger(__name__)

VOICES = {
    "M1": "Male 1",
    "M2": "Male 2",
    "M3": "Male 3",
    "M4": "Male 4",
    "M5": "Male 5",
    "F1": "Female 1",
    "F2": "Female 2",
    "F3": "Female 3",
    "F4": "Female 4",
    "F5": "Female 5",
}

DEFAULT_VOICE = "F2"
DEFAULT_LANG = "ru"
CHUNK_BYTES = 4096


class SupertonicHandler(AsyncEventHandler):
    """One Wyoming connection."""

    def __init__(
        self,
        reader,
        writer,
        tts: SupertonicTTS,
        normalizer: RussianTextNormalizer,
        voice_dir: Path,
        default_voice: str,
        default_lang: str,
        total_step: int,
        speed: float,
        style_cache: dict,
    ):
        super().__init__(reader, writer)
        self.tts = tts
        self.normalizer = normalizer
        self.voice_dir = voice_dir
        self.default_voice = default_voice
        self.default_lang = default_lang
        self.total_step = total_step
        self.speed = speed
        self._style_cache = style_cache

        self._stream_voice: Optional[str] = None
        self._stream_lang: Optional[str] = None
        self._text_buf = ""
        self._audio_started = False

    def _get_style(self, voice_id: str) -> Style:
        if voice_id not in self._style_cache:
            path = self.voice_dir / f"{voice_id}.json"
            if not path.exists():
                _LOGGER.warning(
                    "Voice %s not found, falling back to %s",
                    voice_id,
                    self.default_voice,
                )
                path = self.voice_dir / f"{self.default_voice}.json"
            self._style_cache[voice_id] = load_voice_style([str(path)])
        return self._style_cache[voice_id]

    def _voice_and_lang(self, voice) -> tuple[str, str]:
        name = voice.name if voice and voice.name else self.default_voice
        lang = ""
        if voice and voice.language:
            lang = voice.language.split("-")[0].lower()

        # Be compatible with both "F2" and the old "ru_F2" style selection.
        if "_" in name:
            prefix, rest = name.split("_", 1)
            if prefix.lower() in AVAILABLE_LANGS and rest in VOICES:
                name = rest
                if not lang:
                    lang = prefix.lower()

        if name not in VOICES:
            name = self.default_voice
        if lang not in AVAILABLE_LANGS:
            lang = self.default_lang
        return name, lang

    async def handle_event(self, event: Event) -> bool:
        if event.type == "describe":
            voices = [
                TtsVoice(
                    name=voice_id,
                    description=description,
                    version="3.0",
                    attribution=Attribution(
                        name="Supertone Inc.",
                        url="https://github.com/supertone-inc/supertonic",
                    ),
                    installed=True,
                    languages=AVAILABLE_LANGS,
                )
                for voice_id, description in VOICES.items()
            ]
            info = Info(
                tts=[
                    TtsProgram(
                        name="supertonic3_ru",
                        description="Supertonic 3 RU — on-device TTS with Russian stress and numbers",
                        version="3.0",
                        attribution=Attribution(
                            name="Supertone Inc.",
                            url="https://github.com/supertone-inc/supertonic",
                        ),
                        installed=True,
                        voices=voices,
                        supports_synthesize_streaming=True,
                    )
                ]
            )
            await self.write_event(info.event())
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
            self._stream_voice, self._stream_lang = self._voice_and_lang(start.voice)
            self._text_buf = ""
            self._audio_started = False
            _LOGGER.info(
                "Stream started | voice=%s lang=%s",
                self._stream_voice,
                self._stream_lang,
            )
            await self.write_event(SynthesizeStart(voice=start.voice).event())
            return True

        if SynthesizeChunk.is_type(event.type):
            if self._stream_voice is None:
                return True
            chunk = SynthesizeChunk.from_event(event)
            self._text_buf += chunk.text
            await self._drain_sentences(force=False)
            return True

        if SynthesizeStop.is_type(event.type):
            if self._stream_voice is not None:
                await self._drain_sentences(force=True)
                if self._audio_started:
                    await self.write_event(AudioStop().event())
                await self.write_event(SynthesizeStopped().event())
                self._stream_voice = None
                self._stream_lang = None
                self._text_buf = ""
                self._audio_started = False
            return True

        return True

    async def _drain_sentences(self, *, force: bool) -> None:
        sentences, self._text_buf = pop_complete_sentences(
            self._text_buf, force=force
        )
        for sentence in sentences:
            await self._stream_sentence(sentence)

    async def _stream_sentence(self, sentence: str) -> None:
        voice_name = self._stream_voice or self.default_voice
        lang = self._stream_lang or self.default_lang
        prepared = self.normalizer.prepare(sentence, lang)
        if not prepared:
            return

        _LOGGER.info(
            "Stream sentence | voice=%s lang=%s | raw=%r | prepared=%r",
            voice_name,
            lang,
            sentence[:80],
            prepared[:80],
        )

        style = self._get_style(voice_name)
        loop = asyncio.get_running_loop()
        wav, _ = await loop.run_in_executor(
            None,
            lambda: self.tts._infer(
                prepared,
                lang,
                style,
                self.total_step,
                self.speed,
            ),
        )

        if not self._audio_started:
            await self.write_event(
                AudioStart(rate=self.tts.sample_rate, width=2, channels=1).event()
            )
            self._audio_started = True

        pcm = SupertonicTTS.to_int16(wav)
        for i in range(0, len(pcm), CHUNK_BYTES):
            await self.write_event(
                AudioChunk(rate=self.tts.sample_rate, width=2, channels=1, audio=pcm[i : i + CHUNK_BYTES]).event()
            )

    async def _synthesize(self, synth: Synthesize) -> None:
        voice_name, lang = self._voice_and_lang(synth.voice)
        prepared = self.normalizer.prepare(synth.text, lang)
        if not prepared:
            return

        _LOGGER.info(
            "Synthesize (full) | voice=%s lang=%s | raw=%r | prepared=%r",
            voice_name,
            lang,
            synth.text[:80],
            prepared[:80],
        )

        style = self._get_style(voice_name)
        loop = asyncio.get_running_loop()
        max_len = 120 if lang in ("ko", "ja") else 300
        chunks = self.tts._chunk(prepared, max_len)
        silence = SupertonicTTS.to_int16(np.zeros(int(0.3 * self.tts.sample_rate), dtype=np.float32))

        await self.write_event(
            AudioStart(rate=self.tts.sample_rate, width=2, channels=1).event()
        )

        for idx, chunk in enumerate(chunks):
            wav, _ = await loop.run_in_executor(
                None,
                lambda c=chunk: self.tts._infer(
                    c,
                    lang,
                    style,
                    self.total_step,
                    self.speed,
                ),
            )
            if idx > 0:
                for i in range(0, len(silence), CHUNK_BYTES):
                    await self.write_event(
                        AudioChunk(rate=self.tts.sample_rate, width=2, channels=1, audio=silence[i : i + CHUNK_BYTES]).event()
                    )
            pcm = SupertonicTTS.to_int16(wav)
            for i in range(0, len(pcm), CHUNK_BYTES):
                await self.write_event(
                    AudioChunk(rate=self.tts.sample_rate, width=2, channels=1, audio=pcm[i : i + CHUNK_BYTES]).event()
                )

        await self.write_event(AudioStop().event())


async def main() -> None:
    parser = argparse.ArgumentParser(description="Wyoming Supertonic 3 RU TTS server")
    parser.add_argument("--onnx-dir", required=True)
    parser.add_argument("--voice-dir", required=True)
    parser.add_argument("--dict", required=True, dest="dict_path")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=10300)
    parser.add_argument("--voice", default=DEFAULT_VOICE, choices=list(VOICES))
    parser.add_argument("--lang", default=DEFAULT_LANG)
    parser.add_argument("--steps", type=int, default=5)
    parser.add_argument("--speed", type=float, default=1.0)
    stress = parser.add_mutually_exclusive_group()
    stress.add_argument("--stress", dest="enable_stress", action="store_true", default=True)
    stress.add_argument("--no-stress", dest="enable_stress", action="store_false")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )

    if args.enable_stress:
        _LOGGER.info("Loading Russian accent dictionary from %s", args.dict_path)
    else:
        _LOGGER.info("Russian stress layer disabled; accent dictionary is not loaded")
    normalizer = RussianTextNormalizer(
        args.dict_path, enable_stress=args.enable_stress
    )

    _LOGGER.info("Loading Supertonic 3 from %s", args.onnx_dir)
    tts = SupertonicTTS(args.onnx_dir)
    _LOGGER.info("Ready | sample_rate=%d Hz", tts.sample_rate)

    style_cache: dict = {}
    server = AsyncServer.from_uri(f"tcp://{args.host}:{args.port}")
    _LOGGER.info("Wyoming Supertonic listening on %s:%d", args.host, args.port)

    handler_factory = partial(
        SupertonicHandler,
        tts=tts,
        normalizer=normalizer,
        voice_dir=Path(args.voice_dir),
        default_voice=args.voice,
        default_lang=args.lang,
        total_step=args.steps,
        speed=args.speed,
        style_cache=style_cache,
    )
    await server.run(handler_factory)


if __name__ == "__main__":
    asyncio.run(main())
