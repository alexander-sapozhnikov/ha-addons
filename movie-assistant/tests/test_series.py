from conftest import cfg, release, req
from app.ranking import rank_releases


def test_season_filter_selects_requested_season():
    s1 = release(index=1, content_type="series", season_start=1, season_end=1,
                 episode_start=1, episode_end=8, size_gb=10, size_bytes=int(10*1024**3))
    s2 = release(index=2, content_type="series", season_start=2, season_end=2,
                 episode_start=1, episode_end=8, size_gb=12, size_bytes=int(12*1024**3))
    res = rank_releases([s1, s2], req(type="series", season=2), cfg())
    assert len(res.ranked) == 1
    assert res.best.season_start == 2


def test_complete_season_range_matches_requested_season():
    box = release(content_type="series", season_start=1, season_end=4,
                  episode_start=1, episode_end=10)
    res = rank_releases([box], req(type="series", season=3), cfg())
    assert len(res.ranked) == 1


def test_episode_filter_matches_range():
    rel = release(content_type="series", season_start=1, season_end=1,
                  episode_start=1, episode_end=8)
    ok = rank_releases([rel], req(type="series", season=1, episode=3), cfg())
    assert len(ok.ranked) == 1
    bad = rank_releases([rel], req(type="series", season=1, episode=12), cfg())
    assert not bad.ranked
    assert bad.excluded_counts.get("episode_mismatch") == 1


def test_series_without_season_request_prefers_complete_series():
    single = release(index=1, content_type="series", season_start=1, season_end=1,
                     size_gb=15, size_bytes=int(15*1024**3), seeders=100)
    full = release(index=2, content_type="series", season_start=1, season_end=4,
                   size_gb=60, size_bytes=int(60*1024**3), seeders=100)
    res = rank_releases([single, full], req(type="series"), cfg())
    assert res.best.index == 2


def test_series_with_unknown_season_excluded_when_season_requested():
    rel = release(content_type="movie")
    res = rank_releases([rel], req(type="series", season=1), cfg())
    assert not res.ranked
    assert res.excluded_counts.get("season_unknown") == 1


def test_requested_season_prefers_exact_season_over_full_box():
    exact = release(index=1, content_type="series", season_start=2, season_end=2,
                    episode_start=1, episode_end=10, size_gb=50, size_bytes=int(50*1024**3), seeders=100)
    full = release(index=2, content_type="series", season_start=1, season_end=8,
                   episode_start=1, episode_end=10, size_gb=360, size_bytes=int(360*1024**3), seeders=100)
    res = rank_releases([exact, full], req(type="series", season=2), cfg())
    assert res.best.index == 1
