import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import DEFAULTS  # noqa: E402
from app.models import Release, SearchRequest  # noqa: E402


def cfg():
    return copy.deepcopy(DEFAULTS)


def release(**kw) -> Release:
    base = dict(
        index=1,
        source="rutracker",
        title_ru="Тестовый фильм",
        title_orig="Test Movie",
        year=2020,
        content_type="movie",
        resolution="1080p",
        release_type="WEB-DL",
        hdr="SDR",
        codec="HEVC",
        audio_raw="Dub + Original (Eng)",
        has_russian_audio=True,
        dub_quality="dub",
        size_bytes=int(5.0 * 1024**3),
        size_gb=5.0,
        downloads=10000,
        seeders=100,
        leechers=10,
        magnet_command="/m_test123",
    )
    base.update(kw)
    return Release(**base)


def req(**kw) -> SearchRequest:
    base = dict(type="movie", query="Тестовый фильм")
    base.update(kw)
    return SearchRequest(**base)
