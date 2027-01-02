from conftest import cfg, release, req
from app.ranking import rank_releases


def test_movie_size_limit_50gb_inclusive():
    releases = [
        release(index=1, size_gb=49.99, size_bytes=int(49.99 * 1024**3)),
        release(index=2, size_gb=50.0, size_bytes=int(50.0 * 1024**3)),
        release(index=3, size_gb=50.01, size_bytes=int(50.01 * 1024**3)),
        release(index=4, size_gb=60.0, size_bytes=int(60.0 * 1024**3)),
    ]
    res = rank_releases(releases, req(type="movie"), cfg())
    ranked_sizes = sorted(r.size_gb for r in res.ranked)
    assert ranked_sizes == [49.99, 50.0]
    assert res.excluded_counts.get("too_large") == 2


def test_old_small_sizes_accepted_under_50gb():
    releases = [
        release(index=1, size_gb=5.99, size_bytes=int(5.99 * 1024**3)),
        release(index=2, size_gb=6.0, size_bytes=int(6.0 * 1024**3)),
        release(index=3, size_gb=6.01, size_bytes=int(6.01 * 1024**3)),
        release(index=4, size_gb=20.0, size_bytes=int(20.0 * 1024**3)),
    ]
    res = rank_releases(releases, req(type="movie"), cfg())
    assert len(res.ranked) == 4
    assert res.excluded_counts.get("too_large", 0) == 0


def test_movie_size_unknown_excluded():
    res = rank_releases([release(size_gb=0, size_bytes=0)], req(type="movie"), cfg())
    assert not res.ranked
    assert res.excluded_counts.get("size_unknown") == 1


def test_series_unlimited_size():
    releases = [
        release(index=1, size_gb=60, size_bytes=int(60 * 1024**3), content_type="series",
                season_start=1, season_end=1, episode_start=1, episode_end=8),
        release(index=2, size_gb=150, size_bytes=int(150 * 1024**3), content_type="series",
                season_start=2, season_end=2, episode_start=1, episode_end=8),
        release(index=3, size_gb=8, size_bytes=int(8 * 1024**3), content_type="series",
                season_start=1, season_end=1, episode_start=1, episode_end=1),
    ]
    res = rank_releases(releases, req(type="series", query="Тестовый фильм"), cfg())
    assert len(res.ranked) == 3


def test_series_season_limit_zero_means_unlimited():
    c = cfg()
    c["series"]["max_size_gb"] = 0
    rel = release(size_gb=250, size_bytes=int(250 * 1024**3), content_type="series",
                  season_start=1, season_end=4)
    res = rank_releases([rel], req(type="series"), c)
    assert len(res.ranked) == 1
