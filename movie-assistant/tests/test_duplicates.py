import base64

import pytest

from app.torrserver import TorrServerClient, format_title, infohash_from_magnet
from conftest import cfg, release, req


MAGNET = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Test"


def test_infohash_hex_and_base32():
    assert infohash_from_magnet(MAGNET) == "0123456789abcdef0123456789abcdef01234567"
    raw = bytes.fromhex("0123456789abcdef0123456789abcdef01234567")
    b32 = base64.b32encode(raw).decode()
    assert infohash_from_magnet(f"magnet:?xt=urn:btih:{b32}") == raw.hex()


@pytest.mark.asyncio
async def test_duplicate_by_infohash():
    client = TorrServerClient(cfg())
    async def fake_list():
        return [{"hash": "0123456789abcdef0123456789abcdef01234567", "title": "Something"}]
    client.list_torrents = fake_list
    dup, existing, reason = await client.find_duplicate(req(query="Тестовый фильм"), MAGNET)
    assert dup and reason == "infohash"


@pytest.mark.asyncio
async def test_duplicate_movie_by_title_year():
    client = TorrServerClient(cfg())
    async def fake_list():
        return [{"hash": "x", "title": "Тестовый фильм (2020) [1080p]"}]
    client.list_torrents = fake_list
    dup, _, reason = await client.find_duplicate(req(), MAGNET)
    assert dup and reason == "movie"
    # Different year is not a duplicate.
    dup2, _, _ = await client.find_duplicate(req(year=2021), MAGNET)
    assert not dup2


@pytest.mark.asyncio
async def test_series_season_duplicate_logic():
    client = TorrServerClient(cfg())
    async def fake_list():
        return [{"hash": "x", "title": "Тестовый фильм — Сезон 1 [1080p]"}]
    client.list_torrents = fake_list
    dup, _, reason = await client.find_duplicate(req(type="series", season=1), MAGNET)
    assert dup and reason == "series_season"
    dup2, _, _ = await client.find_duplicate(req(type="series", season=2), MAGNET)
    assert not dup2


def test_format_title_movie_and_series():
    r = release(title_ru="Гарри Поттер и Кубок огня", year=2005, resolution="1080p", hdr="SDR")
    assert format_title(req(query="Гарри Поттер и Кубок огня"), r) == "Гарри Поттер и Кубок огня (2005) [1080p]"
    r4k = release(title_ru="Вонка", year=2023, resolution="2160p", hdr="HDR10")
    assert format_title(req(query="Вонка"), r4k) == "Вонка (2023) [4K HDR10]"
    s = release(title_ru="Игра престолов", year=2011, resolution="1080p",
                content_type="series", season_start=2, season_end=2)
    assert format_title(req(type="series", query="Игра престолов", season=2), s) == "Игра престолов — Сезон 2 [1080p]"
    s_full = release(title_ru="Очень странные дела", resolution="1080p",
                     content_type="series", season_start=1, season_end=4)
    assert format_title(req(type="series", query="Очень странные дела"), s_full) == "Очень странные дела — Сезоны 1–4 [1080p]"
