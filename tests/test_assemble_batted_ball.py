from showdown import assemble
from showdown.sources import bref, mlb_statsapi as mlb, savant
from showdown import players, salaries


HIT_STAT = {
    "plateAppearances": 650, "hits": 170, "doubles": 30, "triples": 2, "homeRuns": 20,
    "baseOnBalls": 50, "strikeOuts": 110, "hitByPitch": 5, "sacFlies": 4, "sacBunts": 1,
    "stolenBases": 8, "caughtStealing": 3,
}
PIT_STAT = {
    "battersFaced": 740, "hits": 160, "doubles": 28, "triples": 2, "homeRuns": 14,
    "baseOnBalls": 55, "strikeOuts": 160, "hitByPitch": 6, "sacFlies": 4, "sacBunts": 8,
    "stolenBases": 10, "caughtStealing": 4, "inningsPitched": "183.0",
    "gamesPlayed": 31, "gamesStarted": 31, "pickoffs": 1,
}


class Store:
    def __init__(self, rec=None):
        self.rec = rec or {}

    def fg_player(self, season, mlb_id):
        return self.rec

    def fg_park(self, season, nickname):
        return None

    def fg_constants(self, season):
        return None


def _patch_common(monkeypatch, kind="hitting"):
    monkeypatch.delenv("DATA_MODE", raising=False)
    monkeypatch.setattr(assemble.C, "BREF_ENABLED", True)
    monkeypatch.setattr(players, "by_mlbam", lambda mlbam: {
        "mlbam": str(mlbam), "bbref": "ventuyo01" if kind == "pitching" else "kinslia01",
        "first": "Test", "last": "Player",
    })
    stat = PIT_STAT if kind == "pitching" else HIT_STAT
    monkeypatch.setattr(mlb, "season_splits", lambda *a: [{"stat": stat, "team": {"id": 1}}])
    monkeypatch.setattr(mlb, "person", lambda mlbam, *a: {
        "name": "Test Player", "bats": "R", "throws": "R"})
    monkeypatch.setattr(mlb, "teams", lambda year: {1: {"abbr": "KCR", "nickname": "Royals"}})
    monkeypatch.setattr(mlb, "fielding", lambda *a: [])
    monkeypatch.setattr(salaries, "salary", lambda *a: None)
    monkeypatch.setattr(bref, "hitter_extras", lambda *a: {})
    monkeypatch.setattr(bref, "pitcher_extras", lambda *a: {})
    monkeypatch.setattr(savant, "batted_ball", lambda *a: {})
    monkeypatch.setattr(savant, "sprint_speed", lambda *a: {})
    monkeypatch.setattr(savant, "expected_stats", lambda *a: {})


def test_pre_2015_pitcher_uses_bref_mix(monkeypatch):
    _patch_common(monkeypatch, "pitching")
    monkeypatch.setattr(bref, "season_batted_ball", lambda year, kind="batter": {
        "ventuyo01": {"GB": 0.468, "LD": 0.237, "FB": 0.209, "PU": 0.086}
    })
    card = assemble.pitcher(570649, 2014, Store())
    assert abs(card.batted_ball.GB - 0.468) < 1e-9
    assert abs(card.batted_ball.LD - 0.237) < 1e-9
    assert "batted-ball mix from Baseball Reference" in card.notes
    assert "batted-ball mix estimated from league average" not in card.notes


def test_pre_2015_hitter_uses_bref_mix_and_spray(monkeypatch):
    _patch_common(monkeypatch, "hitting")
    monkeypatch.setattr(bref, "season_batted_ball", lambda year, kind="batter": {
        "kinslia01": {"GB": 0.385, "LD": 0.223, "FB": 0.285, "PU": 0.107,
                      "pull": 0.334, "center": 0.507, "oppo": 0.158}
    })
    card = assemble.hitter(641933, 2014, Store())
    assert abs(card.batted_ball.GB - 0.385) < 1e-9
    assert card.spray.pull == 0.334 and card.spray.center == 0.507
    assert "batted-ball mix from Baseball Reference" in card.notes
    assert "estimated from league average" not in " ".join(card.notes)


def test_fangraphs_upload_beats_bref(monkeypatch):
    _patch_common(monkeypatch, "pitching")
    called = []
    monkeypatch.setattr(bref, "season_batted_ball",
                        lambda *a, **k: called.append(1) or {"ventuyo01": {
                            "GB": 0.1, "LD": 0.1, "FB": 0.1, "PU": 0.7}})
    store = Store({"GB": 0.50, "LD": 0.20, "FB": 0.22, "IFFB": 0.10})
    card = assemble.pitcher(570649, 2014, store)
    assert abs(card.batted_ball.GB - 0.50) < 1e-9
    assert abs(card.batted_ball.PU - 0.022) < 1e-9
    assert called == []
    assert "Baseball Reference" not in " ".join(card.notes)


def test_savant_beats_bref_after_2015(monkeypatch):
    _patch_common(monkeypatch, "pitching")
    monkeypatch.setattr(savant, "batted_ball", lambda year, kind="batter": {
        570649: {"GB": 0.40, "LD": 0.21, "FB": 0.30, "PU": 0.09,
                 "pull": 0.4, "center": 0.3, "oppo": 0.3}
    })
    called = []
    monkeypatch.setattr(bref, "season_batted_ball", lambda *a, **k: called.append(1) or {})
    card = assemble.pitcher(570649, 2016, Store())
    assert abs(card.batted_ball.GB - 0.40) < 1e-9
    assert called == []


def test_falls_back_to_league_average_when_bref_has_no_row(monkeypatch):
    _patch_common(monkeypatch, "pitching")
    monkeypatch.setattr(bref, "season_batted_ball", lambda *a, **k: {})
    card = assemble.pitcher(570649, 2014, Store())
    assert card.batted_ball.GB == assemble.DEFAULT_MIX["GB"]
    assert "batted-ball mix estimated from league average" in card.notes


def test_bref_disabled_skips_fallback(monkeypatch):
    _patch_common(monkeypatch, "pitching")
    monkeypatch.setattr(assemble.C, "BREF_ENABLED", False)
    called = []
    monkeypatch.setattr(bref, "season_batted_ball", lambda *a, **k: called.append(1) or {})
    card = assemble.pitcher(570649, 2014, Store())
    assert called == []
    assert "batted-ball mix estimated from league average" in card.notes


def test_league_mix_from_bref_before_2015(monkeypatch):
    monkeypatch.delenv("DATA_MODE", raising=False)
    monkeypatch.setattr(assemble.C, "BREF_ENABLED", True)
    assemble._LEAGUES.clear()
    line = mlb.batting_line(HIT_STAT)
    monkeypatch.setattr(mlb, "league_totals", lambda year: line)
    monkeypatch.setattr(mlb, "league_runs", lambda year: 20000)
    monkeypatch.setattr(bref, "league_baserunning", lambda year: {})
    monkeypatch.setattr(bref, "league_batted_ball", lambda year: {
        "GB": 0.447, "LD": 0.246, "FB": 0.218, "PU": 0.089})
    lg, _B, notes = assemble.league(2014)
    try:
        assert abs(lg.batted_ball.GB - 0.447) < 1e-9
        assert "league batted-ball mix estimated" not in notes
    finally:
        assemble._LEAGUES.clear()
