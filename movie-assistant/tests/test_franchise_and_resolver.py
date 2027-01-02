import pytest

from app.models import SearchRequest
from app.ranking import rank_releases
from app.resolver import QueryResolver
from app.titles import has_unresolved_ordinal, parse_title_part
from app.torrserver import TorrServerClient
from conftest import cfg, release, req


def test_parse_title_part_russian_and_numeric():
    assert parse_title_part("Один дома") == (["один", "дома"], None)
    assert parse_title_part("Один дома 3") == (["один", "дома"], 3)
    assert parse_title_part("Один дома 2: Затерянный в Нью-Йорке") == (["один", "дома"], 2)
    assert parse_title_part("Гарри Поттер пятая часть") == (["гарри", "поттер"], 5)
    assert parse_title_part("Гарри Поттер и Дары смерти: Часть 2") == (
        ["гарри", "поттер", "дары", "смерти"], 2)
    assert has_unresolved_ordinal("Гарри Поттер пятая часть")


def test_query_without_part_rejects_sequels():
    original = release(index=1, title_ru="Один дома", title_orig="Home Alone",
                       year=1990, seeders=150)
    sequel = release(index=2, title_ru="Один дома 3", title_orig="Home Alone 3",
                     year=1997, seeders=300)
    res = rank_releases([original, sequel], req(query="Один дома"), cfg())
    assert res.best.index == 1
    assert res.excluded_counts.get("sequel_not_requested") == 1


def test_query_with_explicit_part_selects_that_part():
    original = release(index=1, title_ru="Один дома", year=1990, seeders=150)
    part3 = release(index=2, title_ru="Один дома 3", year=1997, seeders=300)
    res = rank_releases([original, part3], req(query="Один дома 3"), cfg())
    assert res.best.index == 2


def test_resolved_year_excludes_wrong_sequel():
    wrong = release(index=1, title_ru="Один дома", year=2021, seeders=300)
    right = release(index=2, title_ru="Один дома", year=1990, seeders=50)
    res = rank_releases([wrong, right], req(query="Один дома", year=1990), cfg())
    assert res.best.index == 2
    assert res.excluded_counts.get("year_mismatch") == 1


@pytest.mark.asyncio
async def test_duplicate_does_not_treat_sequel_as_original():
    client = TorrServerClient(cfg())
    async def fake_list():
        return [{"hash": "x", "title": "Один дома 3 (1997) [1080p]"}]
    client.list_torrents = fake_list
    dup, _, _ = await client.find_duplicate(req(query="Один дома"), "magnet:?xt=urn:btih:" + "0" * 40)
    assert not dup
    dup3, _, reason = await client.find_duplicate(req(query="Один дома 3"), "magnet:?xt=urn:btih:" + "0" * 40)
    assert dup3 and reason == "movie"


@pytest.mark.asyncio
async def test_resolver_returns_search_and_caches(monkeypatch):
    c = cfg()
    r = QueryResolver(c)
    r.token = "test"
    calls = {"n": 0}
    async def fake_call(instructions):
        calls["n"] += 1
        return {"action": "search", "type": "movie", "query": "Гарри Поттер и Орден Феникса",
                "year": "2007", "season": "", "episode": "", "question": ""}
    r._call_ai_task = fake_call
    request = SearchRequest(type="movie", query="Гарри Поттер пятая часть")
    out = await r.resolve(request)
    assert out.action == "search"
    assert out.query == "Гарри Поттер и Орден Феникса"
    assert out.year == 2007
    out2 = await r.resolve(request)
    assert out2.source == "cache"
    assert calls["n"] == 1
    await r.close()


@pytest.mark.asyncio
async def test_resolver_clarify(monkeypatch):
    c = cfg()
    r = QueryResolver(c)
    r.token = "test"
    async def fake_call(instructions):
        return {"action": "clarify", "type": "movie", "query": "", "year": "",
                "season": "", "episode": "", "question": "Какой именно фильм вы имеете в виду?"}
    r._call_ai_task = fake_call
    out = await r.resolve(SearchRequest(type="movie", query="тот фильм где был мужик"))
    assert out.action == "clarify"
    assert "Какой именно" in out.question
    await r.close()


@pytest.mark.asyncio
async def test_resolver_unavailable_falls_back_and_opens_circuit(monkeypatch):
    c = cfg()
    c["resolver"]["fail_cooldown"] = 60
    r = QueryResolver(c)
    r.token = "test"
    calls = {"n": 0}
    async def fake_call(instructions):
        calls["n"] += 1
        raise TimeoutError()
    r._call_ai_task = fake_call
    request = SearchRequest(type="movie", query="Один дома")
    out = await r.resolve(request)
    assert out.action == "fallback"
    assert out.query == "Один дома"
    out2 = await r.resolve(SearchRequest(type="movie", query="Клаус"))
    assert out2.action == "fallback"
    assert out2.reason == "circuit_open"
    assert calls["n"] == 1
    await r.close()


@pytest.mark.asyncio
async def test_resolver_invalid_response_falls_back():
    c = cfg()
    r = QueryResolver(c)
    r.token = "test"
    async def fake_call(instructions):
        return {"action": "search", "type": "movie", "query": "", "year": "", "question": ""}
    r._call_ai_task = fake_call
    out = await r.resolve(SearchRequest(type="movie", query="что-то непонятное"))
    assert out.action == "clarify"
    assert out.question
    await r.close()
