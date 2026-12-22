import showdown.sources.http as http


class FakeResponse:
    status_code = 200
    text = '{"ok": 1}'

    def raise_for_status(self):
        pass

    def json(self):
        return {"ok": 1}


def test_cache_hit_after_first_fetch(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    http._engine = create_engine(f"sqlite:///{tmp_path}/c.sqlite", future=True)
    http._meta.create_all(http._engine)
    calls = []
    monkeypatch.setattr(http.requests, "get", lambda url, **kw: calls.append(url) or FakeResponse())
    monkeypatch.setattr(http, "MIN_GAP", {})
    url = "https://statsapi.mlb.com/api/v1/x"
    assert http.get(url, as_json=True) == {"ok": 1}
    assert http.get(url, as_json=True) == {"ok": 1}      # second read comes from the cache
    assert http.get(url) == '{"ok": 1}'
    assert len(calls) == 1
    http._engine = None
