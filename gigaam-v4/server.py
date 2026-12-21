import asyncio
import logging
import os
import numpy as np
import sherpa_onnx
from huggingface_hub import snapshot_download

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info
from wyoming.server import AsyncEventHandler, AsyncServer

logging.basicConfig(level=logging.INFO)
_LOGGER = logging.getLogger("wyoming-gigaam-v4")

HF_REPO = os.environ.get("HF_REPO", "Altushkins/GigaAM-v4-onnx")
WYOMING_URI = os.environ.get("WYOMING_URI", "tcp://0.0.0.0:10300")


def load_recognizer():
    variant = os.environ.get("GIGAAM_V4_VARIANT", "rnnt").lower()
    _LOGGER.info("Downloading/loading model from %s (variant=%s)...", HF_REPO, variant)

    if variant == "ctc":
        model_dir = snapshot_download(
            repo_id=HF_REPO,
            allow_patterns=["gigaam-v4-ru-en/*", "gigaam-v4-ru/*", "*.txt"],
        )
        model_path = None
        tokens_path = None
        preferred = os.environ.get("GIGAAM_V4_CTC_SUB", "gigaam-v4-ru-en")
        fallback = "gigaam-v4-ru" if preferred != "gigaam-v4-ru" else "gigaam-v4-ru-en"
        for sub in (preferred, fallback):
            candidate = os.path.join(model_dir, sub, "model.int8.onnx")
            tokens = os.path.join(model_dir, sub, "tokens.txt")
            if os.path.isfile(candidate) and os.path.isfile(tokens):
                model_path, tokens_path = candidate, tokens
                break
        if not model_path:
            raise RuntimeError(f"CTC .onnx model not found in {model_dir}")
        _LOGGER.info("Using CTC model=%s, tokens=%s", model_path, tokens_path)
        return sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            model=model_path,
            tokens=tokens_path,
            num_threads=4,
            sample_rate=16000,
            feature_dim=64,
            decoding_method="greedy_search",
        )

    model_dir = snapshot_download(
        repo_id=HF_REPO,
        allow_patterns=["gigaam-v4-rnnt/*", "*.txt"],
    )
    base = os.path.join(model_dir, "gigaam-v4-rnnt")
    encoder = os.path.join(base, "encoder.int8.onnx")
    decoder = os.path.join(base, "decoder.onnx")
    joiner = os.path.join(base, "joiner.onnx")
    tokens_path = os.path.join(base, "tokens.txt")
    for path in (encoder, decoder, joiner, tokens_path):
        if not os.path.isfile(path):
            raise RuntimeError(f"RNNT model file not found: {path}")
    _LOGGER.info("Using RNNT model in %s", base)
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=encoder,
        decoder=decoder,
        joiner=joiner,
        tokens=tokens_path,
        num_threads=4,
        sample_rate=16000,
        feature_dim=64,
        decoding_method="greedy_search",
        model_type="nemo_transducer",
    )


class GigaAMv4EventHandler(AsyncEventHandler):
    def __init__(self, recognizer, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.recognizer = recognizer
        self.audio_buffer = bytearray()
        self.sample_rate = 16000
        self.channels = 1

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            info = Info(
                asr=[
                    AsrProgram(
                        name="gigaam-v4",
                        description="GigaAM v4 CTC STT via sherpa-onnx",
                        attribution=Attribution(
                            name="Salute-Developers / sherpa-onnx",
                            url="https://github.com/salute-developers/GigaAM",
                        ),
                        installed=True,
                        version="4.0",
                        models=[
                            AsrModel(
                                name="gigaam-v4-ctc",
                                description="GigaAM v4 CTC (RU + EN)",
                                attribution=Attribution(
                                    name="Salute-Developers",
                                    url="https://github.com/salute-developers/GigaAM",
                                ),
                                installed=True,
                                languages=["ru", "en"],
                                version="4.0",
                            )
                        ],
                    )
                ]
            )
            await self.write_event(info.event())
            return True

        if Transcribe.is_type(event.type):
            self.audio_buffer.clear()
            return True

        if AudioStart.is_type(event.type):
            audio_start = AudioStart.from_event(event)
            self.sample_rate = audio_start.rate
            self.channels = audio_start.channels
            self.audio_buffer.clear()
            return True

        if AudioChunk.is_type(event.type):
            chunk = AudioChunk.from_event(event)
            self.audio_buffer.extend(chunk.audio)
            return True

        if AudioStop.is_type(event.type):
            if not self.audio_buffer:
                await self.write_event(Transcript(text="").event())
                return True

            audio_int16 = np.frombuffer(self.audio_buffer, dtype=np.int16)
            if self.channels > 1:
                audio_int16 = audio_int16[:: self.channels]
            audio_float32 = audio_int16.astype(np.float32) / 32768.0

            def _recognize():
                stream = self.recognizer.create_stream()
                stream.accept_waveform(self.sample_rate, audio_float32)
                self.recognizer.decode_stream(stream)
                return stream.result.text.strip()

            loop = asyncio.get_running_loop()
            text = await loop.run_in_executor(None, _recognize)
            _LOGGER.info("Recognized: %s", text)
            await self.write_event(Transcript(text=text or "").event())
            # numpy still exports the buffer; clear() would raise BufferError
            # and abort the connection, so rebind instead.
            del audio_int16, audio_float32
            self.audio_buffer = bytearray()
            return True

        return True


async def main() -> None:
    recognizer = load_recognizer()
    _LOGGER.info("Starting Wyoming GigaAM v4 server on %s", WYOMING_URI)
    server = AsyncServer.from_uri(WYOMING_URI)
    await server.run(
        lambda *args, **kwargs: GigaAMv4EventHandler(recognizer, *args, **kwargs)
    )


if __name__ == "__main__":
    asyncio.run(main())
