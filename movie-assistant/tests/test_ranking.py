from conftest import cfg, release, req
from app.ranking import rank_releases


def best(releases, request, config=None):
    res = rank_releases(releases, request, config or cfg())
    assert res.ranked, "expected at least one candidate"
    return res.best


def test_example1_1080p_many_seeds_beats_4k_one_seed():
    a = release(index=1, resolution="2160p", size_gb=5.8, size_bytes=int(5.8*1024**3), seeders=1)
    b = release(index=2, resolution="1080p", size_gb=5.2, size_bytes=int(5.2*1024**3), seeders=150)
    assert best([a, b], req()).index == 2


def test_example2_1080p_beats_4k_three_seeds():
    a = release(index=1, resolution="2160p", size_gb=5.9, size_bytes=int(5.9*1024**3), seeders=3)
    b = release(index=2, resolution="1080p", size_gb=4.8, size_bytes=int(4.8*1024**3), seeders=60)
    assert best([a, b], req()).index == 2


def test_example3_4k_wins_when_availability_comparable():
    a = release(index=1, resolution="2160p", size_gb=5.9, size_bytes=int(5.9*1024**3), seeders=120)
    b = release(index=2, resolution="1080p", size_gb=5.1, size_bytes=int(5.1*1024**3), seeders=150)
    assert best([a, b], req()).resolution == "2160p"


def test_example4_smaller_release_preferred_when_both_available():
    a = release(index=1, resolution="1080p", size_gb=8.0, size_bytes=int(8.0*1024**3), seeders=500)
    b = release(index=2, resolution="1080p", size_gb=5.0, size_bytes=int(5.0*1024**3), seeders=50)
    assert best([a, b], req()).size_gb == 5.0


def test_example5_1080p_beats_720p_even_with_fewer_seeds():
    a = release(index=1, resolution="1080p", size_gb=5.5, size_bytes=int(5.5*1024**3), seeders=200)
    b = release(index=2, resolution="720p", size_gb=2.0, size_bytes=int(2.0*1024**3), seeders=250)
    assert best([a, b], req()).resolution == "1080p"


def test_example6_1080p_5gb_beats_4k_20gb():
    a = release(index=1, resolution="2160p", size_gb=20.0, size_bytes=int(20.0*1024**3), seeders=300)
    b = release(index=2, resolution="1080p", size_gb=5.0, size_bytes=int(5.0*1024**3), seeders=30)
    assert best([a, b], req()).resolution == "1080p"


def test_example7_zero_seeders_excluded():
    a = release(index=1, resolution="1080p", size_gb=5.0, size_bytes=int(5.0*1024**3), seeders=0)
    b = release(index=2, resolution="720p", size_gb=3.0, size_bytes=int(3.0*1024**3), seeders=20)
    res = rank_releases([a, b], req(), cfg())
    assert res.best.index == 2
    assert res.excluded_counts.get("no_seeders") == 1


def test_example8_series_1080p_beats_4k_two_seeds():
    a = release(index=1, resolution="2160p", size_gb=80, size_bytes=int(80*1024**3), seeders=2,
                content_type="series", season_start=1, season_end=1, episode_start=1, episode_end=8)
    b = release(index=2, resolution="1080p", size_gb=45, size_bytes=int(45*1024**3), seeders=100,
                content_type="series", season_start=1, season_end=1, episode_start=1, episode_end=8)
    assert best([a, b], req(type="series")).resolution == "1080p"


def test_dolby_vision_without_hdr10_excluded():
    dv = release(hdr="Dolby Vision")
    hdr = release(index=2, hdr="HDR10")
    res = rank_releases([dv, hdr], req(), cfg())
    assert res.best.index == 2
    assert res.excluded_counts.get("incompatible_dolby_vision") == 1


def test_dolby_vision_with_hdr10_layer_allowed():
    dv = release(hdr="Dolby Vision (HDR10)")
    res = rank_releases([dv], req(), cfg())
    assert len(res.ranked) == 1


def test_camrip_excluded_and_no_russian_audio_excluded():
    cam = release(release_type="CAMRip")
    no_ru = release(index=2, has_russian_audio=False, dub_quality="")
    ok = release(index=3)
    res = rank_releases([cam, no_ru, ok], req(), cfg())
    assert res.best.index == 3
    assert res.excluded_counts.get("bad_release_type") == 1
    assert res.excluded_counts.get("no_russian_audio") == 1


def test_year_filter_and_franchise_title_filter():
    wrong_year = release(index=1, year=2001)
    right = release(index=2, year=2005)
    res = rank_releases([wrong_year, right], req(query="Тестовый фильм", year=2005), cfg())
    assert res.best.index == 2
    assert res.excluded_counts.get("year_mismatch") == 1
    other = release(index=3, title_ru="Совсем другое кино", title_orig="Other")
    res2 = rank_releases([other], req(query="Тестовый фильм"), cfg())
    assert not res2.ranked
    assert res2.excluded_counts.get("title_mismatch") == 1


def test_unknown_resolution_excluded_when_known_exists():
    unknown = release(index=1, resolution="", size_gb=1.5, size_bytes=int(1.5*1024**3), seeders=300)
    hd = release(index=2, resolution="1080p", size_gb=19.4, size_bytes=int(19.4*1024**3), seeders=376)
    res = rank_releases([unknown, hd], req(), cfg())
    assert res.best.index == 2
    assert res.excluded_counts.get("resolution_unknown") == 1


def test_exact_title_preferred_over_partial_franchise():
    batman = release(index=1, title_ru="Бэтмен: Начало", title_orig="Batman Begins",
                     seeders=300, size_gb=8.0, size_bytes=int(8.0*1024**3))
    inception = release(index=2, title_ru="Начало", title_orig="Inception",
                        seeders=50, size_gb=5.0, size_bytes=int(5.0*1024**3))
    res = rank_releases([batman, inception], req(query="Начало"), cfg())
    assert res.best.index == 2
    assert res.excluded_counts.get("title_not_exact") == 1
