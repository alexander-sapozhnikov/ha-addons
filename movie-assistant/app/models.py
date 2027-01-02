from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional
import re


@dataclass
class Release:
    index: int = 0
    source: str = ""
    title_ru: str = ""
    title_orig: str = ""
    year: Optional[int] = None
    content_type: Optional[str] = None  # movie / series
    resolution: str = ""               # 2160p / 1080p / 720p
    release_type: str = ""             # WEB-DL / BDRip / ...
    hdr: str = ""                      # HDR10+ / HDR10 / Dolby Vision / SDR
    codec: str = ""                    # HEVC / H.264 / AV1
    audio_raw: str = ""
    has_russian_audio: bool = False
    dub_quality: str = ""              # dub / mvo / dvo / avo / other
    size_bytes: int = 0
    size_gb: float = 0.0
    date: str = ""
    downloads: int = 0
    seeders: int = 0
    leechers: int = 0
    magnet_command: str = ""
    season_start: Optional[int] = None
    season_end: Optional[int] = None
    episode_start: Optional[int] = None
    episode_end: Optional[int] = None
    complete_series: bool = False
    raw_block: str = ""
    # ranking diagnostics
    score: float = 0.0
    score_parts: dict = field(default_factory=dict)
    excluded_reason: str = ""

    @property
    def title(self) -> str:
        return self.title_ru or self.title_orig

    @property
    def infohash(self) -> str:
        return ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["title"] = self.title
        return d


@dataclass
class SearchRequest:
    type: str  # movie / series
    query: str
    season: Optional[int] = None
    episode: Optional[int] = None
    year: Optional[int] = None
    request_id: str = ""
    source_device: str = ""
    resolved: bool = False

    def normalized(self) -> "SearchRequest":
        q = re.sub(r"\s+", " ", self.query or "").strip()
        return SearchRequest(
            type=self.type,
            query=q,
            season=self.season,
            episode=self.episode,
            year=self.year,
            request_id=self.request_id,
            source_device=self.source_device,
            resolved=self.resolved,
        )
