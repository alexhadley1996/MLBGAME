"""Uploaded Baseball Reference season tables replace per-player page fetches."""
from showdown import assemble
from showdown.sources import bref, bref_csv
from test_assemble_batted_ball import _patch_common, Store as _BaseStore

BASERUN = """Rk,Player,Age,Team,Lg,PA,ROE,XI,SB,CS,SB%,XBT%,Player-additional
1,Ian Kinsler,32,DET,AL,726,7,0,15,7,68%,48%,kinslia01
"""
VALUE = """Rk,Player,Age,Team,Lg,PA,WAR,Salary,Player-additional
1,Ian Kinsler,32,DET,AL,726,5.0,"$16,000,000",kinslia01
"""
ADV = """Rk,Player,Age,Team,Lg,PA,LD%,GB%,FB%,GB/FB,Pull%,Cent%,Oppo%,XBT%,Player-additional
1,Ian Kinsler,32,DET,AL,726,22.3%,38.5%,28.5%,1.35,33.4%,50.7%,15.8%,48%,kinslia01
"""
PVALUE = "Rk\tPlayer\tAge\tTeam\tLg\tIP\tG\tSalary\n1\tYordano Ventura\t23\tKCR\tAL\t183.0\t31\t$500,000\n"


class Store(_BaseStore):
    def __init__(self, tables):
        super().__init__()
        self.tables = {t: bref_csv.read(text)[1] for t, text in tables.items()}

    def bref_has(self, season, table):
        return table in self.tables

    def bref(self, season, table, key):
        return self.tables.get(table, {}).get(key)

    def bref_rows(self, season, table):
        return self.tables.get(table)


def _no_pages(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("fetched a Baseball Reference page")
    for fn in ("hitter_extras", "pitcher_extras", "season_batted_ball", "league_baserunning"):
        monkeypatch.setattr(bref, fn, boom)


def test_detects_tables():
    assert bref_csv.read(BASERUN)[0] == "bat_baserunning"
    assert bref_csv.read(VALUE)[0] == "bat_value"
    assert bref_csv.read(ADV)[0] == "bat_advanced"
    assert bref_csv.read(PVALUE)[0] == "pit_value"
    assert bref_csv.read("a,b\n1,2\n") == (None, {})


def test_hitter_uses_uploaded_tables(monkeypatch):
    _patch_common(monkeypatch, "hitting")
    _no_pages(monkeypatch)
    s = assemble.hitter(641933, 2014, Store({"bat_baserunning": BASERUN, "bat_value": VALUE,
                                             "bat_advanced": ADV}))
    assert s.line.ROE == 7 and abs(s.xbt_pct - 0.48) < 1e-9 and s.salary == 16_000_000
    assert abs(s.spray.pull - 0.334) < 1e-9
    assert abs(s.batted_ball.LD - 0.223 / 1.0) < 0.02          # rates normalized with pop-ups


def test_pitcher_salary_from_upload_by_name(monkeypatch):
    _patch_common(monkeypatch, "pitching")
    _no_pages(monkeypatch)
    from showdown.sources import mlb_statsapi as mlb
    monkeypatch.setattr(mlb, "person", lambda m, *a: {"name": "Yordano Ventura", "bats": "R", "throws": "R"})
    s = assemble.pitcher(570649, 2014, Store({"pit_value": PVALUE, "pit_advanced": ADV.replace("PA", "IP")}))
    assert s.salary == 500_000


def test_league_baserunning_from_upload():
    rows = bref_csv.read(BASERUN)[1]
    lg = bref_csv.league_baserunning(rows)
    assert lg["roe"] == 7 and abs(lg["sb_pct"] - 15 / 22) < 1e-9 and abs(lg["xbt"] - 0.48) < 1e-9
