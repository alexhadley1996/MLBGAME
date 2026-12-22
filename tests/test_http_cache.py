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


def test_rate_limit_and_failures_fail_fast(monkeypatch, tmp_path):
    import time
    from showdown.sources import http
    calls = []
    class R:
        def __init__(self, code): self.status_code, self.text = code, ""
        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")
    monkeypatch.setattr(http, "_fetch", lambda url, host: calls.append(url) or R(429 if "slow" in url else 403))
    monkeypatch.setattr(http.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("slept")))
    http._last.clear(); http._failed.clear(); http._cooldown.clear()
    for url in ("https://a.example/slow", "https://a.example/other"):
        try:
            http.get(url)
        except RuntimeError:
            pass
    assert calls == ["https://a.example/slow"]          # host left alone after "slow down"
    for _ in range(2):
        try:
            http.get("https://b.example/broken")
        except RuntimeError:
            pass
    assert calls.count("https://b.example/broken") == 1  # a failure isn't retried right away
