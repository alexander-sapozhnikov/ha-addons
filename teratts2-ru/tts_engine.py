"""TeraTTSv2 ONNX engine wrapper for the Wyoming add-on.

The model is downloaded from Hugging Face on first start and cached in
/data/huggingface. The revision is pinned to keep remote code stable.
"""

from __future__ import annotations

import logging

import numpy as np
from transformers import AutoModel

_LOGGER = logging.getLogger(__name__)

MODEL_ID = "TeraSpace/TeraTTSv2"
MODEL_REVISION = "4c3bf2eb99c148cb657af10bd3bf717befb714c8"
DEFAULT_SAMPLE_RATE = 44100


class TeraTTS:
    """Small wrapper around the official TeraTTSv2 ONNX model."""

    def __init__(
        self,
        *,
        threads: int = 4,
        ruaccent_mode: str = "full",
        diffusion_model: str = "distilled",
        cache_dir: str | None = None,
    ) -> None:
        _LOGGER.info(
            "Loading %s (revision=%s, diffusion=%s, ruaccent=%s, threads=%s)",
            MODEL_ID,
            MODEL_REVISION,
            diffusion_model,
            ruaccent_mode,
            threads,
        )

        kwargs = {
            "revision": MODEL_REVISION,
            "trust_remote_code": True,
            "provider": "CPUExecutionProvider",
            "threads": threads,
            "ruaccent_mode": ruaccent_mode,
            "diffusion_model": diffusion_model,
        }
        if cache_dir:
            kwargs["cache_dir"] = cache_dir

        self.model = AutoModel.from_pretrained(MODEL_ID, **kwargs)
        self.voices = list(getattr(self.model.config, "voices", []) or [])
        self.default_voice = str(
            getattr(self.model.config, "default_voice", "ru_f1")
        )
        self.sample_rate = int(
            getattr(self.model.config, "sample_rate", DEFAULT_SAMPLE_RATE)
        )

        if not self.voices:
            raise RuntimeError("TeraTTSv2 returned an empty voice list")

        _LOGGER.info(
            "TeraTTSv2 ready: voices=%s sample_rate=%d",
            self.voices,
            self.sample_rate,
        )

    def synthesize(
        self,
        text: str,
        voice: str,
        duration_scale: float = 1.0,
    ) -> np.ndarray:
        """Synthesize text (already language-tagged) into mono float32 audio."""
        waveform = self.model.generate_speech(
            text,
            voice=voice,
            duration_scale=duration_scale,
        )
        return np.asarray(waveform, dtype=np.float32).reshape(-1)

    @staticmethod
    def to_int16(wav: np.ndarray) -> bytes:
        return (np.clip(wav, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
