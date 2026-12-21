import asyncio
import logging
import os
import re
import numpy as np
import torch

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

try:
    from ru_normalizr import Normalizer
    _normalizer = Normalizer()
except Exception:
    _normalizer = None

logging.basicConfig(level=logging.INFO)
_LOGGER = logging.getLogger("wyoming-silero")

WYOMING_URI = os.environ.get("WYOMING_URI", "tcp://0.0.0.0:10200")
SILERO_SPEAKER = os.environ.get("SILERO_SPEAKER", "v5_ru")
DEFAULT_VOICE = os.environ.get("SILERO_VOICE", "baya")
SAMPLE_RATE = int(os.environ.get("SILERO_SAMPLE_RATE", "48000"))

VOICES = ["aidar", "baya", "kseniya", "xenia", "eugene"]


_LATIN_MAP = str.maketrans({
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "й", "z": "з",
    "A": "А", "B": "Б", "C": "К", "D": "Д", "E": "Е", "F": "Ф", "G": "Г",
    "H": "Х", "I": "И", "J": "Дж", "K": "К", "L": "Л", "M": "М", "N": "Н",
    "O": "О", "P": "П", "Q": "К", "R": "Р", "S": "С", "T": "Т", "U": "У",
    "V": "В", "W": "В", "X": "Кс", "Y": "Й", "Z": "З",
})


def _split_text(text: str, max_len: int = 600) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    cur = ""
    for part in text.replace("\n", ". ").split(". "):
        part = part.strip()
        if not part:
            continue
        if len(cur) + len(part) + 2 <= max_len:
            cur = f"{cur}. {part}" if cur else part
        else:
            if cur:
                chunks.append(cur)
            cur = part[:max_len]
    if cur:
        chunks.append(cur)
    return chunks or [text[:max_len]]


def _synthesize_sync(model, text: str, voice: str, sample_rate: int) -> np.ndarray:
    tensors = [
        model.apply_tts(text=chunk, speaker=voice, sample_rate=sample_rate).numpy()
        for chunk in _split_text(text)
    ]
    audio = np.concatenate(tensors) if len(tensors) > 1 else tensors[0]
    return (audio * 32767.0).clip(-32768, 32767).astype(np.int16)


def normalize_text(text: str) -> str:
    if _normalizer is not None:
        try:
            text = _normalizer.normalize(text)
        except Exception as e:
            _LOGGER.warning("Normalizer failed: %s", e)
    return text.translate(_LATIN_MAP)


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")


def _pop_complete_sentences(buf: str) -> tuple[list[str], str]:
    parts = _SENTENCE_SPLIT_RE.split(buf)
    if len(parts) <= 1:
        return [], buf
    complete = [p.strip() for p in parts[:-1] if p.strip()]
    return complete, parts[-1]


class SileroEventHandler(AsyncEventHandler):
    def __init__(self, model, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.model = model
        self._streaming = False
        self._stream_voice = DEFAULT_VOICE
        self._stream_buffer = ""
        self._audio_started = False

    async def _send_text_audio(self, raw_text: str, voice: str) -> None:
        text = normalize_text(raw_text).strip()
        if not text or not any(ch.isalnum() for ch in text):
            return

        _LOGGER.info("Synthesizing (%s): %s", voice, text)
        loop = asyncio.get_running_loop()
        audio_np = await loop.run_in_executor(
            None,
            lambda: _synthesize_sync(self.model, text, voice, SAMPLE_RATE),
        )
        audio_bytes = audio_np.tobytes()

        if not self._audio_started:
            await self.write_event(
                AudioStart(rate=SAMPLE_RATE, width=2, channels=1).event()
            )
            self._audio_started = True

        chunk_size = 4096
        for i in range(0, len(audio_bytes), chunk_size):
            await self.write_event(
                AudioChunk(
                    audio=audio_bytes[i : i + chunk_size],
                    rate=SAMPLE_RATE,
                    width=2,
                    channels=1,
                ).event()
            )

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            info = Info(
                tts=[
                    TtsProgram(
                        name="silero",
                        description="Silero TTS v5.6 RU + ru-normalizr",
                        attribution=Attribution(
                            name="Silero Team",
                            url="https://github.com/snakers4/silero-models",
                        ),
                        installed=True,
                        version="5.6",
                        supports_synthesize_streaming=True,
                        voices=[
                            TtsVoice(
                                name=v,
                                description=f"Silero {v} (RU)",
                                attribution=Attribution(
                                    name="Silero Team",
                                    url="https://github.com/snakers4/silero-models",
                                ),
                                installed=True,
                                languages=["ru"],
                                version="5.6",
                            )
                            for v in VOICES
                        ],
                    )
                ]
            )
            await self.write_event(info.event())
            return True

        if SynthesizeStart.is_type(event.type):
            start = SynthesizeStart.from_event(event)
            voice = DEFAULT_VOICE
            if start.voice and start.voice.name in VOICES:
                voice = start.voice.name
            self._streaming = True
            self._stream_voice = voice
            self._stream_buffer = ""
            self._audio_started = False
            return True

        if SynthesizeChunk.is_type(event.type):
            if not self._streaming:
                return True
            chunk = SynthesizeChunk.from_event(event)
            self._stream_buffer += chunk.text
            sentences, self._stream_buffer = _pop_complete_sentences(self._stream_buffer)
            for sentence in sentences:
                await self._send_text_audio(sentence, self._stream_voice)
            return True

        if SynthesizeStop.is_type(event.type):
            if self._streaming:
                if self._stream_buffer.strip():
                    await self._send_text_audio(self._stream_buffer, self._stream_voice)
                if self._audio_started:
                    await self.write_event(AudioStop().event())
                await self.write_event(SynthesizeStopped().event())
                self._streaming = False
                self._stream_buffer = ""
                self._audio_started = False
            return True

        if Synthesize.is_type(event.type):
            if self._streaming:
                return True
            synth = Synthesize.from_event(event)
            voice = DEFAULT_VOICE
            if synth.voice and synth.voice.name in VOICES:
                voice = synth.voice.name

            self._audio_started = False
            await self._send_text_audio(synth.text, voice)
            if self._audio_started:
                await self.write_event(AudioStop().event())
            self._audio_started = False
            return True

        return True


async def main() -> None:
    _LOGGER.info("Loading Silero TTS (%s)...", SILERO_SPEAKER)
    torch.set_num_threads(4)
    model, _ = torch.hub.load(
        repo_or_dir="snakers4/silero-models",
        model="silero_tts",
        language="ru",
        speaker=SILERO_SPEAKER,
        trust_repo=True,
    )
    _LOGGER.info("Silero TTS loaded. Starting Wyoming server on %s", WYOMING_URI)
    server = AsyncServer.from_uri(WYOMING_URI)
    await server.run(lambda *args, **kwargs: SileroEventHandler(model, *args, **kwargs))


if __name__ == "__main__":
    asyncio.run(main())
