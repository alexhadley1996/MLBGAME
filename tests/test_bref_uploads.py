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


GROUPED = """,,,,,,,,,,,,,,,,,,,Batted Ball,,,,,,,,,-additional
Rk,Player,Age,Team,Lg,PA,rOBA,Rbat+,BAbip,ISO,HR%,SO%,BB%,EV,HardH%,LD%,GB%,FB%,GB/FB,Pull%,Cent%,Oppo%,WPA,cWPA,RE24,RS%,SB%,XBT%,
1,Aaron Judge,32,NYY,AL,704,.458,218,.367,.379,8.2,24.9,18.9,96.2,60.9,21.1,32.5,46.4,0.70,40.4,36.1,23.5,9.4,8.1%,73.4,35%,83%,45%,judgeaa01
,MLB Average,,,,,.310,100,.291,.156,3.0,22.6,8.2,88.9,39.4,20.3,42.5,37.2,1.14,39.5,34.3,26.2,,,,30%,75%,40%,
,LgAvg per 600 PA,,,,600,.310,100,.291,.156,3.0,22.6,8.2,,,,,,,,,,,,,,,,
"""


def test_group_header_row_and_summary_rows():
    table, rows = bref_csv.read(GROUPED)
    assert table == "bat_advanced"
    assert set(k for k in rows if not k.startswith("n:")) == {"judgeaa01"}   # id column found
    assert not any("average" in k or "lgavg" in k for k in rows)            # summaries dropped
    assert abs(rows["judgeaa01"]["XBT"] - 0.45) < 1e-9


def test_pitcher_skips_pages_when_season_uploaded(monkeypatch):
    _patch_common(monkeypatch, "pitching")
    _no_pages(monkeypatch)
    s = assemble.pitcher(570649, 2014, Store({"bat_baserunning": BASERUN}))
    assert s.salary is None


def test_id_in_unlabeled_trailing_column():
    # group row without "-additional", real header's last cell blank: ids still read
    text = (",,,,,,Batted Ball,,,\n"
            "Rk,Player,Age,Team,Lg,PA,LD%,GB%,FB%,\n"
            "1,Aaron Judge,32,NYY,AL,704,21.1%,32.5%,46.4%,judgeaa01\n"
            ",MLB Average,,,,,20.3%,42.5%,37.2%,\n"
            ",LgAvg per 600 PA,,,,600,,,,\n")
    table, rows = bref_csv.read(text)
    assert table == "bat_advanced" and "judgeaa01" in rows
    assert not any("average" in k or "lgavg" in k for k in rows)


def test_fg_rows_kind_fits_bref_kinds():
    from webapp import db
    longest = max(len("bref:" + t) for t in list(bref_csv.LABELS))
    assert db.fg_rows.c.kind.type.length >= longest


def test_ids_with_underscores():
    text = ("Rk,Player,Age,Team,Lg,PA,ROE,XI,SB,CS,SB%,XBT%,Player-additional\n"
            "1,U L Washington,27,KCR,AL,500,4,0,10,5,67%,40%,washiu_01\n")
    assert "washiu_01" in bref_csv.read(text)[1]
