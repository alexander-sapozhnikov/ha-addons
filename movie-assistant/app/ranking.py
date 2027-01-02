from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .models import Release, SearchRequest

_STOPWORDS = {
    "и", "в", "во", "на", "с", "со", "к", "ко", "по", "о", "об", "от", "до", "из",
    "за", "для", "а", "но", "или", "же", "ли", "же", "the", "a", "an", "of", "and",
    "or", "in", "on", "at", "to", "for", "with", "part", "фильм", "кино", "сериал",
    "сезон", "серию", "серия", "серии", "найди", "мне", "пожалуйста",
}
_BAD_MARKERS = re.compile(
    r"(?i)(\bCAMRip\b|\bCAM\b|\bTS\b|\bTC\b|\bTELESYNC\b|\bDVDScr\b|трейлер|"
    r"саундтрек|soundtrack|\bOST\b|\bbonus\b|доп\.?\s*материал|дополнительн|"
    r"making[ _-]?of|\bsample\b|\[CD\]|\[Аудио\]|антологии и сборники игр|"
    r"старые игры|аудиокниг|программное обеспечение|софт для|компьютерные игры)"
)
_RES_SCORE = {"2160p": 1.0, "1080p": 0.68, "1080i": 0.64, "720p": 0.32,
              "576p": 0.18, "480p": 0.08}
_SOURCE_SCORE = {
    "BDRemux": 1.0, "Remux": 1.0, "Blu-ray": 0.97, "BDRip": 0.95,
    "WEB-DL": 0.92, "WEBRip": 0.75, "HDRip": 0.70, "HDTV": 0.65,
    "DVDRip": 0.50, "DVD9": 0.45, "DVD5": 0.45, "SATRip": 0.40,
}
_HDR_SCORE = {"HDR10+": 1.0, "HDR10": 0.93, "Dolby Vision (HDR10)": 0.90,
              "HLG": 0.80, "SDR": 0.65}
_AUDIO_SCORE = {"dub": 1.0, "mvo": 0.82, "dvo": 0.60, "avo": 0.42, "other": 0.30}
_CODEC_SCORE = {"HEVC": 1.0, "H.264": 0.85, "AV1": 0.75}


from .titles import normalize_text, tokens, parse_title_part


def _token_match(q: str, title_tokens: set[str]) -> bool:
    if q in title_tokens:
        return True
    if len(q) >= 4:
        for t in title_tokens:
            if len(t) >= 4 and (t.startswith(q) or q.startswith(t)):
                return True
    return False


def title_matches(query: str, release: Release) -> bool:
    q_tokens = tokens(query)
    if not q_tokens:
        return True
    hay = set(tokens(release.title_ru + " " + release.title_orig))
    matched = sum(1 for q in q_tokens if _token_match(q, hay))
    return matched / len(q_tokens) >= 0.75


def _parse_year(query: str) -> Optional[int]:
    m = re.search(r"\b(19\d{2}|20\d{2})\b", query or "")
    return int(m.group(1)) if m else None


def clean_query(query: str) -> tuple[str, Optional[int]]:
    year = _parse_year(query)
    if year:
        q = re.sub(r"[\(\[\s]*\b" + str(year) + r"\b[\)\]\s]*", " ", query)
    else:
        q = query
    return re.sub(r"\s+", " ", q).strip(" -–—,()[]"), year


def _exclude_reason(rel: Release, req: SearchRequest, cfg: dict) -> str:
    try:
        max_movie = float(cfg.get("movies", {}).get("max_size_gb", 50))
        max_series = float(cfg.get("series", {}).get("max_size_gb", 0))
        min_seeders = int(cfg.get("search", {}).get("min_seeders", 1))
        minimum_res = cfg.get("quality", {}).get("minimum_resolution", "720p")
        require_ru = bool(cfg.get("quality", {}).get("require_russian_audio", True))
    except Exception:
        max_movie, max_series, min_seeders, minimum_res, require_ru = 50, 0, 1, "720p", True

    if not title_matches(req.query, rel):
        return "title_mismatch"

    if req.type == "movie":
        q_base, q_part = parse_title_part(req.query)
        r_title = rel.title_ru or rel.title_orig
        r_base, r_part = parse_title_part(r_title)
        if not r_part and rel.title_orig and rel.title_orig != r_title:
            _, r_part_orig = parse_title_part(rel.title_orig)
            if r_part_orig:
                r_part = r_part_orig
        if q_part is None:
            # Without an explicit part, never silently pick a numbered sequel.
            if r_part is not None and r_part > 1:
                return "sequel_not_requested"
        else:
            if r_part is None:
                if q_part != 1:
                    return "part_mismatch"
            elif r_part != q_part:
                return "part_mismatch"

    if req.year and rel.year and rel.year != req.year:
        return "year_mismatch"
    if req.year and rel.year is None:
        return "year_unknown"

    if req.type == "movie" and (rel.content_type == "series" or rel.season_start is not None or rel.episode_start is not None):
        return "not_a_movie"

    if _BAD_MARKERS.search(rel.title_ru + " " + rel.title_orig + " " + rel.release_type):
        return "bad_release_type"
    if rel.release_type in ("CAMRip", "CAM", "TS", "TC", "DVDScr"):
        return "bad_release_type"

    if rel.hdr == "Dolby Vision":
        return "incompatible_dolby_vision"

    if rel.resolution and minimum_res:
        order = {"480p": 0, "576p": 1, "720p": 2, "1080i": 2, "1080p": 3, "2160p": 4}
        if order.get(rel.resolution, 0) < order.get(minimum_res, 2):
            return "resolution_too_low"

    if rel.seeders < max(1, min_seeders) or rel.seeders <= 0:
        return "no_seeders"

    if require_ru and not rel.has_russian_audio:
        return "no_russian_audio"

    if rel.size_bytes <= 0:
        return "size_unknown"

    if req.type == "movie":
        if max_movie > 0 and rel.size_gb > max_movie + 1e-6:
            return "too_large"
    else:
        if max_series > 0 and rel.size_gb > max_series + 1e-6:
            return "too_large"

    if req.type == "series":
        if req.season is not None:
            if rel.season_start is None:
                return "season_unknown"
            end = rel.season_end or rel.season_start
            if not (rel.season_start <= req.season <= end):
                return "season_mismatch"
        if req.episode is not None:
            if rel.episode_start is not None:
                if not (rel.episode_start <= req.episode <= (rel.episode_end or rel.episode_start)):
                    return "episode_mismatch"
            elif rel.season_start is None:
                return "episode_unknown"
        if req.season is not None and rel.content_type == "movie":
            return "not_a_series"
    return ""


def _size_stability(rel: Release, req: SearchRequest, cfg: dict) -> float:
    if req.type == "series":
        max_series = float(cfg.get("series", {}).get("max_size_gb", 0))
        if max_series <= 0:
            # No total size limit for series: size is not a penalty; completeness is.
            return 0.8
        ratio = max(rel.size_gb, 0.001) / max_series
        return max(0.0, 1.0 - min(1.0, ratio) * 0.5)
    # Movies: a small, smooth preference for lighter files, with a stronger
    # penalty above 12 GiB where buffering/progressive download risk grows.
    size = max(rel.size_gb, 2.0)
    if size <= 12.0:
        score = 1.0 - 0.04 * math.log2(size / 2.0)
    else:
        base = 1.0 - 0.04 * math.log2(12.0 / 2.0)
        score = base - 0.5 * math.log2(size / 12.0)
    return max(0.0, min(1.0, score))


def _availability(rel: Release, req: SearchRequest, cfg: dict) -> tuple[float, dict]:
    preferred = max(10, int(cfg.get("search", {}).get("preferred_seeders", 30) or 30))
    # Saturating utility: extra seeders above the preferred level add almost nothing.
    seeders = rel.seeders
    seeder_score = min(1.0, math.log1p(seeders) / math.log1p(float(preferred)))
    ratio_penalty = 0.0
    if seeders > 0 and rel.leechers > seeders:
        ratio_penalty = min(1.0, (rel.leechers / seeders - 1.0)) * 0.10
    seeder_score *= (1.0 - ratio_penalty)
    popularity = min(1.0, math.log1p(max(0, rel.downloads)) / math.log1p(100000.0))
    size_stab = _size_stability(rel, req, cfg)
    avail = 0.40 * seeder_score + 0.50 * size_stab + 0.10 * popularity
    return avail, {"seeder_score": round(seeder_score, 4), "size_stability": round(size_stab, 4),
                   "popularity": round(popularity, 4)}


def _video_quality(rel: Release, cfg: dict) -> tuple[float, dict]:
    qcfg = cfg.get("quality", {})
    res_score = _RES_SCORE.get(rel.resolution, 0.45)
    src_score = _SOURCE_SCORE.get(rel.release_type, 0.60)
    if qcfg.get("prefer_hdr", True):
        hdr_score = _HDR_SCORE.get(rel.hdr, 0.60)
        if rel.hdr == "HDR10+" and not qcfg.get("prefer_hdr10_plus", True):
            hdr_score = _HDR_SCORE["HDR10"]
    else:
        hdr_score = 0.7
    codec_score = _CODEC_SCORE.get(rel.codec, 0.80)
    # Excessively compressed 4K is penalised when the size is clearly too small.
    compression_penalty = 0.0
    if rel.resolution == "2160p" and rel.size_gb and rel.size_gb < 4.0:
        compression_penalty = min(0.10, (4.0 - rel.size_gb) / 4.0 * 0.10)
    score = 0.78 * res_score + 0.12 * src_score + 0.05 * hdr_score + 0.05 * codec_score - compression_penalty
    return max(0.0, min(1.0, score)), {
        "resolution": round(res_score, 3), "source": round(src_score, 3),
        "hdr": round(hdr_score, 3), "codec": round(codec_score, 3),
        "compression_penalty": round(compression_penalty, 3),
    }


def _audio_quality(rel: Release, cfg: dict) -> tuple[float, dict]:
    score = _AUDIO_SCORE.get(rel.dub_quality or "other", 0.30)
    if not rel.has_russian_audio:
        score = 0.0
    return score, {"dub_quality": rel.dub_quality or "unknown"}


def _compat(rel: Release, req: SearchRequest, cfg: dict) -> tuple[float, dict]:
    base = 1.0
    if not rel.resolution:
        base -= 0.15
    if rel.codec == "AV1":
        base -= 0.40
    if rel.release_type in ("Blu-ray", "BDRemux", "Remux"):
        base -= 0.03  # large remuxes can be heavier over DLNA
    if rel.hdr == "Dolby Vision (HDR10)":
        base -= 0.05
    base = max(0.0, min(1.0, base))

    if req.type == "series":
        if req.season is not None:
            end = rel.season_end or rel.season_start or 0
            if rel.season_start == req.season and end == req.season:
                fit = 1.0
            elif rel.season_start is not None and rel.season_start <= req.season <= end:
                fit = 0.45
            else:
                fit = 0.1
        else:
            if rel.complete_series:
                fit = 1.0
            elif rel.season_start is not None:
                count = max(1, (rel.season_end or rel.season_start) - rel.season_start + 1)
                fit = min(1.0, 0.30 + 0.08 * count)
            else:
                fit = 0.2
    else:
        fit = 1.0
    score = 0.50 * base + 0.50 * fit
    return score, {"base": round(base, 3), "series_fit": round(fit, 3)}


@dataclass
class RankingResult:
    ranked: list[Release] = field(default_factory=list)
    excluded: list[Release] = field(default_factory=list)
    excluded_counts: dict = field(default_factory=dict)
    reason_by_hash: dict = field(default_factory=dict)

    @property
    def best(self) -> Optional[Release]:
        return self.ranked[0] if self.ranked else None


def rank_releases(releases: Iterable[Release], req: SearchRequest, cfg: dict) -> RankingResult:
    result = RankingResult()
    weights = cfg.get("ranking", {})
    wa = float(weights.get("availability_weight", 50))
    wv = float(weights.get("video_quality_weight", 25))
    wau = float(weights.get("audio_quality_weight", 15))
    wc = float(weights.get("compatibility_weight", 10))
    wsum = wa + wv + wau + wc or 1.0

    for rel in releases:
        reason = _exclude_reason(rel, req, cfg)
        if reason:
            rel.excluded_reason = reason
            result.excluded.append(rel)
            result.excluded_counts[reason] = result.excluded_counts.get(reason, 0) + 1
            continue
        avail, aparts = _availability(rel, req, cfg)
        video, vparts = _video_quality(rel, cfg)
        audio, apart2 = _audio_quality(rel, cfg)
        compat, cparts = _compat(rel, req, cfg)
        total = (wa * avail + wv * video + wau * audio + wc * compat) / wsum * 100.0
        rel.score = round(total, 4)
        rel.excluded_reason = ""
        rel.score_parts = {
            "availability": round(avail, 4), "video": round(video, 4),
            "audio": round(audio, 4), "compatibility": round(compat, 4),
            "availability_parts": aparts, "video_parts": vparts,
            "audio_parts": apart2, "compatibility_parts": cparts,
        }
        result.ranked.append(rel)

    # If at least one candidate has a known resolution, do not silently pick a
    # release whose resolution cannot be verified.
    if any(r.resolution for r in result.ranked):
        kept = []
        for r in result.ranked:
            if not r.resolution:
                r.excluded_reason = "resolution_unknown"
                result.excluded.append(r)
                result.excluded_counts["resolution_unknown"] = result.excluded_counts.get("resolution_unknown", 0) + 1
            else:
                kept.append(r)
        result.ranked = kept

    # Prefer exact title matches over titles that merely contain the query
    # (e.g. "Начало" vs "Бэтмен: Начало") when an exact match exists.
    qset = set(tokens(req.query))
    if qset and result.ranked:
        exact = []
        others = []
        for r in result.ranked:
            ru = set(tokens(r.title_ru))
            orig = set(tokens(r.title_orig))
            if ru == qset or orig == qset:
                exact.append(r)
            else:
                others.append(r)
        if exact:
            for r in others:
                r.excluded_reason = "title_not_exact"
                result.excluded.append(r)
                result.excluded_counts["title_not_exact"] = result.excluded_counts.get("title_not_exact", 0) + 1
            result.ranked = exact

    result.ranked.sort(key=lambda r: (-r.score, -r.seeders, r.size_gb))
    for r in result.ranked:
        result.reason_by_hash[f"{r.index}:{r.source}:{r.title_ru}"] = r.score_parts
    return result
