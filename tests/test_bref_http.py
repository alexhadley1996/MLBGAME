import importlib

import showdown.config as config
import showdown.sources.http as http


class FakeResponse:
    status_code = 200
    text = "<html>ok</html>"

    def raise_for_status(self):
        pass

    def json(self):
        return {"ok": 1}


def _fresh_cache(tmp_path):
    from sqlalchemy import create_engine
    http._engine = create_engine(f"sqlite:///{tmp_path}/c.sqlite", future=True)
    http._meta.create_all(http._engine)
    http._last.clear()


def test_bref_page_fetch_defaults_off(monkeypatch):
    """Per-player page fetches are off unless BREF_ENABLED=1: the uploaded season tables cover them."""
    monkeypatch.delenv("BREF_ENABLED", raising=False)
    importlib.reload(config)
    try:
        assert config.BREF_ENABLED is False
    finally:
        monkeypatch.delenv("BREF_ENABLED", raising=False)
        importlib.reload(config)


def test_bref_enabled_env_can_turn_off(monkeypatch):
    monkeypatch.setenv("BREF_ENABLED", "0")
    importlib.reload(config)
    try:
        assert config.BREF_ENABLED is False
    finally:
        monkeypatch.delenv("BREF_ENABLED", raising=False)
        importlib.reload(config)


def test_fixtures_mode_skips_bref_even_when_enabled(monkeypatch):
    """Offline fixture cards must not hit Baseball Reference, even with B-Ref on."""
    monkeypatch.setenv("DATA_MODE", "fixtures")
    monkeypatch.setenv("BREF_ENABLED", "1")
    importlib.reload(config)
    from showdown import assemble
    from showdown.sources import bref

    def boom(*_a, **_k):
        raise AssertionError("fixture mode must not call Baseball Reference")

    monkeypatch.setattr(bref, "league_baserunning", boom)
    monkeypatch.setattr(bref, "hitter_extras", boom)
    monkeypatch.setattr(bref, "pitcher_extras", boom)
    monkeypatch.setattr(bref, "season_batted_ball", boom)
    monkeypatch.setattr(bref, "league_batted_ball", boom)
    assemble._LEAGUES.clear()
    try:
        assert config.BREF_ENABLED is True
        lg, _B, notes = assemble.league(2026)
        hitter = assemble.hitter(683002, 2026)
        pitcher = assemble.pitcher(645261, 2026)
        assert lg.year == 2026 and notes == []
        assert hitter.name == "Gunnar Henderson"
        assert pitcher.name == "Sandy Alcantara"
    finally:
        assemble._LEAGUES.clear()
        monkeypatch.delenv("BREF_ENABLED", raising=False)
        importlib.reload(config)


def test_bref_requests_use_curl_cffi_chrome(monkeypatch, tmp_path):
    _fresh_cache(tmp_path)
    requests_calls, curl_calls = [], []
    monkeypatch.setattr(http.requests, "get",
                        lambda url, **kw: requests_calls.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(http.curl_requests, "get",
                        lambda url, **kw: curl_calls.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(http, "MIN_GAP", {})
    url = "https://www.baseball-reference.com/players/h/hendeju01-bat.shtml"
    assert http.get(url) == "<html>ok</html>"
    assert requests_calls == []
    assert len(curl_calls) == 1
    got_url, kw = curl_calls[0]
    assert got_url == url
    assert kw.get("impersonate") == "chrome"
    assert "User-Agent" not in (kw.get("headers") or {})
    http._engine = None


def test_apex_bref_host_uses_curl_cffi(monkeypatch, tmp_path):
    _fresh_cache(tmp_path)
    curl_calls = []
    monkeypatch.setattr(http.requests, "get",
                        lambda url, **kw: (_ for _ in ()).throw(AssertionError("requests.get")))
    monkeypatch.setattr(http.curl_requests, "get",
                        lambda url, **kw: curl_calls.append(kw) or FakeResponse())
    monkeypatch.setattr(http, "MIN_GAP", {})
    http.get("https://baseball-reference.com/leagues/majors/2026-baserunning-batting.shtml")
    assert curl_calls[0].get("impersonate") == "chrome"
    http._engine = None


def test_other_hosts_still_use_requests(monkeypatch, tmp_path):
    _fresh_cache(tmp_path)
    requests_calls, curl_calls = [], []
    monkeypatch.setattr(http.requests, "get",
                        lambda url, **kw: requests_calls.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(http.curl_requests, "get",
                        lambda url, **kw: curl_calls.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(http, "MIN_GAP", {})
    url = "https://statsapi.mlb.com/api/v1/x"
    assert http.get(url) == "<html>ok</html>"
    assert curl_calls == []
    assert len(requests_calls) == 1
    assert requests_calls[0][1]["headers"]["User-Agent"] == http.USER_AGENT
    http._engine = None
