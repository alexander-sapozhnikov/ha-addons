from app.config import parse_webproxy_url
from app.proxy import ProxyManager
from conftest import cfg


def test_parse_webproxy_link_and_pair():
    assert parse_webproxy_url("https://t.me/webproxy?server=example.org&secret=" + "aa" * 16) == ("example.org", "dd" + "aa" * 16)
    assert parse_webproxy_url("tg://proxy?server=example.org&secret=dd" + "bb" * 16) == ("example.org", "dd" + "bb" * 16)
    assert parse_webproxy_url("example.org:dd" + "cc" * 16) == ("example.org", "dd" + "cc" * 16)
    assert parse_webproxy_url("not a proxy") is None


def test_sticky_primary_and_failover_on_failure():
    c = cfg()
    c["proxy"]["webproxy_urls"] = [
        "https://t.me/webproxy?server=one.example&secret=" + "11" * 16,
        "https://t.me/webproxy?server=two.example&secret=" + "22" * 16,
    ]
    m = ProxyManager(c)
    assert len(m.endpoints) == 2
    cands = m.candidates()
    assert cands[0].index == 0
    m.mark_success(m.endpoints[0])
    assert m.active.index == 0
    # Still primary after successful work.
    assert m.candidates()[0].index == 0
    # Primary fails: next candidate is backup, and success makes it sticky.
    m.mark_failure(m.endpoints[0])
    assert m.candidates()[0].index == 0  # current is still primary until it actually fails over
    m.mark_success(m.endpoints[1])
    assert m.active.index == 1
    assert m.candidates()[0].index == 1
    assert m.candidates()[1].index == 0


def test_backoff_increases_after_failures():
    c = cfg()
    c["proxy"]["webproxy_urls"] = ["https://t.me/webproxy?server=one.example&secret=" + "11" * 16]
    m = ProxyManager(c)
    m.mark_failure(m.endpoints[0])
    first = m.cooldown_until[0]
    m.mark_failure(m.endpoints[0])
    second = m.cooldown_until[0]
    assert second >= first
    assert m.failures[0] == 2


def test_no_endpoints():
    c = cfg()
    c["proxy"]["webproxy_urls"] = []
    m = ProxyManager(c)
    assert not m.has_endpoints
    assert m.candidates() == []
