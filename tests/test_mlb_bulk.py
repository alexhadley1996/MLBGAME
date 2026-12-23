"""Season-wide MLB tables answer per-player questions without per-player requests."""
from showdown.sources import mlb_statsapi as mlb


def _fake_get(calls):
    def get(url, max_age_days=30, as_json=False):
        calls.append(url)
        if "/stats?stats=season&group=hitting" in url:
            return {"stats": [{"splits": [
                {"player": {"id": 1}, "team": {"id": 110}, "stat": {"plateAppearances": 600}},
                # traded with a combined line
                {"player": {"id": 2}, "stat": {"plateAppearances": 500}},
                {"player": {"id": 2}, "team": {"id": 110}, "stat": {"plateAppearances": 300}},
                {"player": {"id": 2}, "team": {"id": 147}, "stat": {"plateAppearances": 200}},
                # traded without a combined line
                {"player": {"id": 3}, "team": {"id": 110}, "stat": {"plateAppearances": 100}},
                {"player": {"id": 3}, "team": {"id": 147}, "stat": {"plateAppearances": 90}},
            ]}]}
        if "/sports/1/players" in url:
            return {"people": [{"id": 1, "fullName": "One", "batSide": {"code": "L"},
                                "pitchHand": {"code": "R"}}]}
        if "/people/3/stats" in url:
            return {"stats": [{"splits": [{"stat": {"plateAppearances": 190}}]}]}
        if "/people/9" in url:
            return {"people": [{"fullName": "Nine", "batSide": {"code": "S"}, "pitchHand": {"code": "L"}}]}
        return {"stats": [{"splits": []}]}
    return get


def test_bulk_tables(monkeypatch):
    calls = []
    monkeypatch.setattr(mlb, "get", _fake_get(calls))
    monkeypatch.setattr(mlb, "_bulk_off", False)
    mlb._bulk.clear()
    assert mlb.season_splits(1, 2024, "hitting")[0]["stat"]["plateAppearances"] == 600
    assert len(mlb.season_splits(2, 2024, "hitting")) == 3          # combined line kept
    assert mlb.season_splits(3, 2024, "hitting")[0]["stat"]["plateAppearances"] == 190  # asked directly
    assert sum("/stats?stats=season&group=hitting" in u for u in calls) == 1           # one season download
    assert mlb.person(1, 2024) == {"name": "One", "bats": "L", "throws": "R"}
    assert mlb.person(9, 2024)["bats"] == "S"                       # not in the table: asked directly


def test_bulk_tables_are_compact_and_capped(monkeypatch):
    calls = []
    monkeypatch.setattr(mlb, "get", _fake_get(calls))
    monkeypatch.setattr(mlb, "_bulk_off", False)
    mlb._bulk.clear()
    rows = mlb.season_splits(1, 2024, "hitting")
    assert set(rows[0]) <= {"stat", "team"}                      # only what cards use is kept
    assert "fields=" in next(u for u in calls if "group=hitting" in u)
    for y in (2022, 2023, 2024, 2025):
        mlb._season_table(y, "hitting")
    assert {k[0] for k in mlb._bulk} == {2024, 2025}               # two seasons in memory at most


def test_bulk_table_without_needed_stats_falls_back(monkeypatch):
    def get(url, max_age_days=30, as_json=False):
        if "playerPool=ALL" in url:
            return {"stats": [{"splits": [{"player": {"id": 1}, "team": {"id": 1}, "stat": {"gamesPlayed": 3}}]}]}
        return {"stats": [{"splits": [{"stat": {"plateAppearances": 7}}]}]}
    monkeypatch.setattr(mlb, "get", get)
    monkeypatch.setattr(mlb, "_bulk_off", False)
    mlb._bulk.clear()
    assert mlb.season_splits(1, 2024, "hitting")[0]["stat"]["plateAppearances"] == 7
