from __future__ import annotations

import re
from typing import Optional

from .models import Release

_BLOCK_RE = re.compile(r"(?m)^\s*#(\d+)\s*\[([^\]]+)\]\s*$")
_SIZE_UNITS = {"b": 1, "kb": 1024, "kib": 1024, "mb": 1024**2, "mib": 1024**2,
               "gb": 1024**3, "gib": 1024**3, "tb": 1024**4, "tib": 1024**4}


def parse_size(text: str) -> tuple[int, float]:
    """Return (bytes, GiB). Supports comma decimals and common units."""
    if not text:
        return 0, 0.0
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(TB|TiB|GB|GiB|MB|MiB|KB|KiB)\b", text, re.I)
    if not m:
        return 0, 0.0
    value = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    size_bytes = int(value * _SIZE_UNITS[unit])
    return size_bytes, size_bytes / (1024**3)


def parse_compact_number(text: str) -> int:
    if not text:
        return 0
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*([KkMm]|тыс|млн)?", text)
    if not m:
        return 0
    value = float(m.group(1).replace(",", "."))
    suffix = (m.group(2) or "").lower()
    if suffix in ("k", "тыс"):
        value *= 1_000
    elif suffix in ("m", "млн"):
        value *= 1_000_000
    return int(round(value))


def _strip_brackets_metadata(lines: list[str], start: int) -> tuple[list[str], list[str], int]:
    """Collect lines until closing metadata bracket. Returns (before, meta, next_index)."""
    meta_lines: list[str] = []
    i = start
    depth = 0
    first = True
    while i < len(lines):
        line = lines[i].strip()
        if first:
            # metadata starts on this line with '['
            idx = line.find("[")
            if idx >= 0:
                line = line[idx:]
            depth += line.count("[") - line.count("]")
            meta_lines.append(line)
            first = False
            i += 1
            if depth <= 0:
                break
            continue
        depth += line.count("[") - line.count("]")
        meta_lines.append(line)
        i += 1
        if depth <= 0:
            break
    return lines[:start], meta_lines, i


def _split_title(raw: str) -> tuple[str, str]:
    text = re.sub(r"\s+", " ", raw.replace("\n", " "))
    text = text.strip().strip("/").strip()
    # remove a trailing standalone hyphen/pipe
    if "/" in text:
        a, b = text.split("/", 1)
        return a.strip(" -–—|"), b.strip(" -–—|")
    return text, ""


def _detect_seasons_episodes(text: str) -> dict:
    res: dict = {}
    lower = text.lower()

    season_start = season_end = None
    ep_start = ep_end = None

    m = re.search(r"(?i)(?:сезон[ыа]?|сезоны)\s*:?\s*(\d{1,2})(?:\s*[-–—]\s*(\d{1,2}))?", text)
    if m:
        season_start = int(m.group(1))
        season_end = int(m.group(2)) if m.group(2) else season_start
    if season_start is None:
        m = re.search(r"(?i)(\d{1,2})(?:\s*[-–—]\s*(\d{1,2}))?\s*(?:[-йя]?\s*)?сезон", text)
        if m:
            season_start = int(m.group(1))
            season_end = int(m.group(2)) if m.group(2) else season_start
    if season_start is None:
        m = re.search(r"(?i)\bS(\d{1,2})(?:\s*[-–—]\s*S?(\d{1,2}))?\b", text)
        if m:
            season_start = int(m.group(1))
            season_end = int(m.group(2)) if m.group(2) else season_start

    m = re.search(r"(?i)\bS(\d{1,2})E(\d{1,3})\b", text)
    if m:
        season_start = season_end = int(m.group(1))
        ep_start = ep_end = int(m.group(2))
    if ep_start is None:
        m = re.search(r"(?i)(?:сери[ияю]|эпизод[ыа]?)\s*:?\s*(\d{1,3})(?:\s*[-–—]\s*(\d{1,3}))?", text)
        if m:
            ep_start = int(m.group(1))
            ep_end = int(m.group(2)) if m.group(2) else ep_start
    if ep_start is None:
        m = re.search(r"(?i)(\d{1,3})(?:\s*[-–—]\s*(\d{1,3}))?\s*(?:сери[яйию]|эпизод\w*)", text)
        if m:
            ep_start = int(m.group(1))
            ep_end = int(m.group(2)) if m.group(2) else ep_start
    if ep_start is None:
        m = re.search(r"(?i)\bE(\d{1,3})\b", text)
        if m:
            ep_start = ep_end = int(m.group(1))

    if season_start is not None:
        res["season_start"] = season_start
        res["season_end"] = season_end or season_start
    if ep_start is not None:
        res["episode_start"] = ep_start
        res["episode_end"] = ep_end or ep_start
    if "все сезон" in lower or "полный сериал" in lower or "complete series" in lower:
        res["complete_series"] = True
        res.setdefault("season_start", 1)
        res.setdefault("season_end", 99)
    return res


def _parse_audio(text: str) -> tuple[bool, str]:
    low = text.lower()
    if not low:
        return False, ""
    # Ignore original-only / subtitles-only markers for Russian presence.
    has_ru = bool(re.search(
        r"(?i)(\bdub\b|dvo|avo|mvo|дубляж|дублир|озвучк|многоголос|двухголос|одноголос|"
        r"лиценз|пифагор|hdrezka|lostfilm|амедиа|русск|\brus\b|\bru\b|проф\.?\s*озвуч)",
        text,
    ))
    # The bot sometimes prints "Original (Eng)" only - that is not Russian.
    if not has_ru:
        return False, ""
    if re.search(r"(?i)(\bdub\b|дубляж|дублир|лиценз|официальн|пифагор|hdrezka|lostfilm|амедиа)", text):
        return True, "dub"
    if re.search(r"(?i)(\bmvo\b|многоголос|много ?голос)", text):
        return True, "mvo"
    if re.search(r"(?i)(\bdvo\b|двухголос|двух ?голос)", text):
        return True, "dvo"
    if re.search(r"(?i)(\bavo\b|одноголос|одно ?голос)", text):
        return True, "avo"
    return True, "other"


def _parse_release_block(block: str, index: int, source: str) -> Optional[Release]:
    lines = block.splitlines()
    meta_idx = None
    for i, line in enumerate(lines):
        if line.strip().startswith("["):
            meta_idx = i
            break
    if meta_idx is None:
        return None
    before, meta_lines, rest_idx = _strip_brackets_metadata(lines, meta_idx)
    title_raw = " ".join(x.strip() for x in before if x.strip())
    if not title_raw:
        return None
    title_ru, title_orig = _split_title(title_raw)
    meta = " ".join(x.strip() for x in meta_lines).strip("[] ")
    rest = lines[rest_idx:]

    rel = Release(index=index, source=source.strip().lower(), title_ru=title_ru,
                  title_orig=title_orig, raw_block=block)

    meta_tokens = [t.strip() for t in re.split(r"[,/]", meta) if t.strip()]
    year = None
    tag_text_parts: list[str] = []
    for tok in meta_tokens:
        ym = re.match(r"^\(?(\d{4})(?:\s*[-–—]\s*(?:\d{4})?)?\)?$", tok)
        if ym and year is None:
            year = int(ym.group(1))
        else:
            tag_text_parts.append(tok)
    if year is None:
        ym = re.search(r"\((\d{4})\)", title_raw)
        if ym:
            year = int(ym.group(1))
    rel.year = year
    tags = " ".join(tag_text_parts) + " " + meta

    rm = re.search(r"(?i)\b(2160p|4k|uhd|1080p|1080i|720p|576p|480p)\b", tags)
    if rm:
        r = rm.group(1).lower()
        rel.resolution = "2160p" if r in ("2160p", "4k", "uhd") else r
    tm = re.search(r"(?i)(BDRemux|Blu-?Ray\s*Remux|Blu-?Ray|BDRip|BD-Rip|WEB-?DL|WEB-?Rip|HDRip|DVDRip|HDTV|TS|TC|CAMRip|CAM|DVDScr|SATRip|DVD9|DVD5|Remux)", tags)
    if tm:
        t = tm.group(1).lower().replace(" ", "")
        mapping = {
            "blurayremux": "BDRemux", "bdremux": "BDRemux",
            "blu-rayremux": "BDRemux", "bluray": "Blu-ray", "blu-ray": "Blu-ray",
            "bdrip": "BDRip", "bd-rip": "BDRip", "web-dl": "WEB-DL", "webdl": "WEB-DL",
            "web-rip": "WEBRip", "webrip": "WEBRip", "hdrip": "HDRip", "dvdrip": "DVDRip",
            "hdtv": "HDTV", "ts": "TS", "tc": "TC", "camrip": "CAMRip", "cam": "CAM",
            "dvdscr": "DVDScr", "satrip": "SATRip", "dvd9": "DVD9", "dvd5": "DVD5",
            "remux": "Remux",
        }
        rel.release_type = mapping.get(t, t)
    if re.search(r"(?i)(HDR10\+|HDR10Plus)", tags):
        rel.hdr = "HDR10+"
    elif re.search(r"(?i)Dolby[ .]?Vision|DoVi|(?<![A-Za-z])DV(?![A-Za-z])", tags):
        if re.search(r"(?i)(HDR10|HYBRID|P8|Profile\s*8)", tags):
            rel.hdr = "Dolby Vision (HDR10)"
        else:
            rel.hdr = "Dolby Vision"
    elif re.search(r"(?i)HDR10", tags):
        rel.hdr = "HDR10"
    elif re.search(r"(?i)HLG", tags):
        rel.hdr = "HLG"
    elif re.search(r"(?i)\bSDR\b", tags):
        rel.hdr = "SDR"
    cm = re.search(r"(?i)(HEVC|H\.?265|x265|H\.?264|x264|AVC|AV1|VP9|MPEG-?2)", tags)
    if cm:
        c = cm.group(1).upper().replace(".", "").replace("-", "")
        if c in ("HEVC", "H265", "X265"):
            rel.codec = "HEVC"
        elif c in ("H264", "X264", "AVC"):
            rel.codec = "H.264"
        else:
            rel.codec = c

    # Remaining lines after metadata: audio, size, date, stats, command.
    rest_text = "\n".join(rest)
    size_bytes = 0
    for line in rest:
        s = line.strip()
        if re.search(r"(?i)(GB|GiB|MB|MiB|TB|TiB)\b", s) and re.search(r"\d", s):
            b, gb = parse_size(s)
            if b:
                size_bytes = b
                rel.size_gb = round(gb, 4)
                break
    rel.size_bytes = size_bytes

    dm = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", rest_text)
    if dm:
        rel.date = dm.group(1)

    # Downloads: look for 💾 or "Скачиваний"/"Загрузок"
    dl = None
    for line in rest:
        if "💾" in line or re.search(r"(?i)(скачив|загруз|downloads?|dl)", line):
            m = re.search(r"(\d+(?:[.,]\d+)?\s*[KkMm]?)", line)
            if m:
                dl = parse_compact_number(m.group(1))
                if dl:
                    break
    rel.downloads = dl or 0

    sm = re.search(r"(?i)(\d+)\s*(?:S|С|seeders?|сид\w*)\s*/\s*(\d+)\s*(?:L|Л|leechers?|лич\w*|пир\w*)", rest_text)
    if not sm:
        sm = re.search(r"(?i)(\d+)\s*(?:L|Л)\s*/\s*(\d+)\s*(?:S|С)", rest_text)
        if sm:
            rel.leechers, rel.seeders = int(sm.group(1)), int(sm.group(2))
        else:
            s1 = re.search(r"(?i)(?:сид\w*|seeders?)\s*:?\s*(\d+)", rest_text)
            l1 = re.search(r"(?i)(?:лич\w*|пир\w*|leechers?)\s*:?\s*(\d+)", rest_text)
            if s1:
                rel.seeders = int(s1.group(1))
            if l1:
                rel.leechers = int(l1.group(1))
    else:
        rel.seeders, rel.leechers = int(sm.group(1)), int(sm.group(2))

    mm = re.search(r"(/m_[A-Za-z0-9_-]+)", rest_text)
    if mm:
        rel.magnet_command = mm.group(1)

    # Audio can be on any of the rest lines (excluding stats/size/command lines).
    audio_lines = []
    for line in rest:
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"[✅💾\d\s.,:/\-]+", s):
            continue
        if re.search(r"(?i)^скачать\s*:", s):
            continue
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            continue
        if "💾" in s or s.startswith(("✅", "📅", "⭐", "🔥", "📥", "⬇")):
            continue
        if re.search(r"(?i)\d+\s*(?:S|С)\s*/\s*\d+\s*(?:L|Л)", s):
            continue
        if re.search(r"(?i)(GB|GiB|MB|MiB|TB|TiB)\b", s) and re.search(r"\d", s):
            continue
        audio_lines.append(s)
    rel.audio_raw = " | ".join(audio_lines)
    ru, dq = _parse_audio(rel.audio_raw)
    rel.has_russian_audio = ru
    rel.dub_quality = dq

    se = _detect_seasons_episodes(title_raw + " " + meta + " " + rel.audio_raw)
    for k, v in se.items():
        setattr(rel, k, v)
    if rel.season_start is not None or rel.episode_start is not None:
        rel.content_type = "series"
    elif re.search(r"(?i)сериал|сезон|серии", title_raw):
        rel.content_type = "series"
    else:
        rel.content_type = "movie"
    return rel


def parse_search_message(text: str) -> list[Release]:
    """Parse a Telegram bot search-results message into Release objects.

    A single unparseable block is skipped, never aborting the whole message.
    """
    if not text:
        return []
    matches = list(_BLOCK_RE.finditer(text))
    if not matches:
        return []
    releases: list[Release] = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        block = text[start:end]
        try:
            rel = _parse_release_block(block, int(m.group(1)), m.group(2))
        except Exception:
            rel = None
        if rel is not None:
            releases.append(rel)
    return releases


def parse_offset_info(text: str) -> dict:
    """Parse '(offset 10, всего 139)' info."""
    m = re.search(r"(?i)offset\s+(\d+)\s*,\s*всего\s+(\d+)", text or "")
    if not m:
        m = re.search(r"(?i)(\d+)\s*,\s*всего\s+(\d+)", text or "")
    if not m:
        return {}
    return {"offset": int(m.group(1)), "total": int(m.group(2))}


def extract_magnet(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"magnet:\?[^\s<>\"']+", text)
    return m.group(0) if m else ""
