from app.parser import extract_magnet, parse_offset_info, parse_search_message, parse_size


SAMPLE = """Вы искали гарри поттер и кубок огня
(offset 10, всего 139).

#11 [rutracker]
Гарри Поттер и Кубок огня /
Harry Potter and the Goblet of Fire
[2005, Великобритания, США,
WEB-DL 2160p, SDR]
Dub + 3x DVO + 3x AVO + Original (Eng)

✅ 20.68 GB
2024-09-07
💾 32.3K
419 S / 73 L

Скачать: /m_b8f91cd05fb4033c6959
"""


def test_parse_sample_release():
    releases = parse_search_message(SAMPLE)
    assert len(releases) == 1
    r = releases[0]
    assert r.index == 11
    assert r.source == "rutracker"
    assert r.title_ru == "Гарри Поттер и Кубок огня"
    assert r.title_orig == "Harry Potter and the Goblet of Fire"
    assert r.year == 2005
    assert r.resolution == "2160p"
    assert r.release_type == "WEB-DL"
    assert r.hdr == "SDR"
    assert r.has_russian_audio and r.dub_quality == "dub"
    assert round(r.size_gb, 2) == 20.68
    assert r.downloads == 32300
    assert r.seeders == 419 and r.leechers == 73
    assert r.magnet_command == "/m_b8f91cd05fb4033c6959"
    assert "💾" not in r.audio_raw


def test_parse_multiple_releases_and_bad_block_does_not_break():
    text = """Ищем
#1 [nnmclub]
Фильм один / Movie One
[2010, США, BDRip 1080p, HDR10]
MVO + Original (Eng)
✅ 4,8 GB
2020-01-01
💾 1.2K
50 S / 5 L
Скачать: /m_aaa111

#2 [rutor]
Фильм два / Movie Two
[2012, США, WEB-DL 720p]
Original (Eng) only
✅ 2 GB
💾 100
10 S / 2 L
Скачать: /m_bbb222

#3 [broken]
без метаданных
"""
    rels = parse_search_message(text)
    assert len(rels) == 2
    assert rels[0].resolution == "1080p" and rels[0].hdr == "HDR10"
    assert rels[0].dub_quality == "mvo"
    assert round(rels[0].size_gb, 2) == 4.80
    assert rels[1].has_russian_audio is False
    assert rels[1].resolution == "720p"


def test_parse_sizes_and_units():
    assert round(parse_size("5.99 GB")[1], 2) == 5.99
    assert round(parse_size("6,00 GB")[1], 2) == 6.00
    assert parse_size("500 MB")[0] == 500 * 1024**2
    assert parse_size("1 TB")[0] == 1024**4
    assert parse_size("2 GiB")[0] == 2 * 1024**3
    assert parse_size("unknown")[0] == 0


def test_parse_series_markers():
    text = """#1 [rutracker]
Игра престолов / Game of Thrones
[2011, США, WEB-DL 1080p, SDR]
Dub + Original (Eng)
✅ 45 GB
💾 10K
100 S / 20 L
Скачать: /m_series1
#2 [rutracker]
Игра престолов / Game of Thrones
[2011, США, WEB-DL 1080p]
Сезоны 1-4 / Dub
✅ 180 GB
💾 20K
20 S / 5 L
Скачать: /m_series2
#3 [rutracker]
Гарри Поттер / Harry Potter
[2001, BDRip 1080p]
Сезон 1, Серии 1-8 / Dub
✅ 40 GB
💾 5K
50 S / 5 L
Скачать: /m_series3
"""
    rels = parse_search_message(text)
    assert len(rels) == 3
    # blocks 1/2 have no season markers -> detected movie, but season block 3 is series
    assert rels[2].content_type == "series"
    assert rels[2].season_start == 1 and rels[2].season_end == 1
    assert rels[2].episode_start == 1 and rels[2].episode_end == 8
    # explicit season range on second block
    assert rels[1].content_type == "series"
    assert rels[1].season_start == 1 and rels[1].season_end == 4
    assert rels[2].has_russian_audio


def test_offset_and_magnet_extraction():
    assert parse_offset_info("(offset 10, всего 139).") == {"offset": 10, "total": 139}
    m = extract_magnet("Вот ссылка: magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Test")
    assert m.startswith("magnet:?xt=urn:btih:0123456789abcdef")


def test_parse_actual_bot_compact_format():
    text = """Вы искали  гарри поттер и кубок огня
Результатов: 139 , по убыванию количества скачиваний

#1 [rutracker] Гарри Поттер и кубок огня / Harry Potter and the Goblet of Fire (Майк Ньюэлл / Mike Newell) [2005, США, Великобритания, фэнтези, приключения, семейный, BDRip] Dub
Фильмы 2001-2005
✅ 1.46 GB | 2022-01-11 | 💾 204.1K | 236 S / 5 L
Скачать: /m_ef08c09d

#2 [rutracker] Гарри Поттер и Кубок огня / Harry Potter and the Goblet of Fire (Майк Ньюэлл / Mike Newell) [2005, США, Великобритания, фэнтези, приключения, семейный, WEB-DL 1080p] [Open Matte] Dub + 2x DVO + 3x AVO + Original Eng + Sub Rus, Eng
Зарубежное кино (HD Video)
✅ 19.43 GB | 2025-01-19 | 💾 68.5K | 376 S / 21 L
Скачать: /m_de994f37

Следующие 10 (из 139) -> /s_e56a6198

cправка: /help, обновления: /updates
"""
    rels = parse_search_message(text)
    assert len(rels) == 2
    r = rels[0]
    assert r.index == 1 and r.source == "rutracker"
    assert r.title_ru == "Гарри Поттер и кубок огня"
    assert r.title_orig == "Harry Potter and the Goblet of Fire"
    assert r.year == 2005
    assert r.release_type == "BDRip"
    assert r.has_russian_audio and r.dub_quality == "dub"
    assert round(r.size_gb, 2) == 1.46
    assert r.date == "2022-01-11"
    assert r.downloads == 204100
    assert r.seeders == 236 and r.leechers == 5
    assert r.magnet_command == "/m_ef08c09d"
    r2 = rels[1]
    assert r2.resolution == "1080p"
    assert r2.release_type == "WEB-DL"
    assert r2.dub_quality == "dub"
    assert round(r2.size_gb, 2) == 19.43
    from app.parser import parse_next_page_command, parse_offset_info
    assert parse_offset_info(text) == {"offset": 0, "total": 139}
    assert parse_next_page_command(text) == "/s_e56a6198"


def test_no_results_phrase_from_live_bot():
    from app.telegram_client import is_no_results_message
    text = "Вы искали  несуществующийфильмzzz123\nТоррент-магнит оказался размагниченным, неспособным притягивать файлы."
    assert is_no_results_message(text)
    assert not is_no_results_message("#1 [rutracker] Фильм ...")


def test_randomized_no_results_reply_detected():
    from app.telegram_client import is_no_results_message
    text = ("Вы искали  несуществующийфильмzzz123\n"
            "Торрентный Бермудский треугольник: ваши файлы исчезли в цифровом море.\n\n"
            "hint: возможно, вы опечатались:")
    assert is_no_results_message(text)
