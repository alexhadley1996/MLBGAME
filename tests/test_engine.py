import pytest
from collections import OrderedDict

from showdown import fixtures, config as C
from showdown.baseline import build_baseline
from showdown.engine import build_hitter_card, build_pitcher_card
from showdown.chart import reshape, HITTER_LAYOUT, PITCHER_LAYOUT
from showdown.matchup import star_probs, expected, stats
from showdown.adjust import era_convert, per_pa
from showdown.ratings import salary_text
from showdown.sources.bref import tables, find
from showdown.sources.fangraphs_csv import read, batted_ball_from_fg


@pytest.fixture(scope="module")
def cards():
    league, hitters, pitchers = fixtures.load(2026)
    B = build_baseline(league)
    out = {h.name: build_hitter_card(h, B) for h in hitters}
    out.update({p.name: build_pitcher_card(p, B) for p in pitchers})
    return B, out


def test_charts_are_100_slots(cards):
    B, cs = cards
    assert sum(B.pitcher_chart.values()) == 100
    assert sum(B.hitter_chart.values()) == 100
    for c in cs.values():
        assert sum(c["chart"].values()) == 100
        assert min(c["chart"].values()) >= 0


def test_layouts_put_tto_first(cards):
    _, cs = cards
    assert list(cs["Gunnar Henderson"]["chart"])[0] == "BB"
    assert list(cs["Sandy Alcantara"]["chart"])[0] == "SO"


@pytest.mark.parametrize("name", ["Gunnar Henderson", "Steven Kwan", "Sandy Alcantara"])
def test_card_reproduces_real_line(cards, name):
    v = cards[1][name]["validation"]
    for k, tol in (("AVG", 0.004), ("OBP", 0.004), ("SLG", 0.006), ("K%", 0.004),
                   ("BB%", 0.004), ("wOBA", 0.003)):
        assert abs(v["exact"][k] - v["real"][k]) <= tol, (k, v["exact"][k], v["real"][k])


def test_levels_follow_overall_quality(cards):
    _, cs = cards
    assert cs["Gunnar Henderson"]["onbase"] == 10          # 101 wRC+
    assert cs["Steven Kwan"]["natural_onbase"] == 11       # 114 wRC+
    assert abs(cs["Steven Kwan"]["onbase"] - 11) <= 1      # +/-1 rule
    assert cs["Sandy Alcantara"]["control"] == 3           # 97 FIP-


def test_tiers(cards):
    _, cs = cards
    assert cs["Steven Kwan"]["approach"] == "Contact Hitter"
    assert cs["Gunnar Henderson"]["approach"] == "Normal"
    assert cs["Sandy Alcantara"]["command"] == "Painter"


def test_shrink_and_stretch():
    chart = OrderedDict([("SO", 20), ("GB out", 30), ("BB", 10), ("1B", 40)])
    c, cut = reshape(chart, "SO", 0.55)
    assert c["SO"] == 11 and abs(cut - 0.09) < 1e-9
    c, cut = reshape(chart, "SO", 1.15)
    assert c["SO"] == 23 and c["GB out"] == 27 and c["BB"] == 10 and cut == 0


def test_star_odds():
    hit, err, out = star_probs(0)
    assert (hit, err, out) == (0.45, 0.05, 0.50)
    hit, err, out = star_probs(3)
    assert err == 0.05 and out == 0.65


def test_salary_text():
    assert salary_text(6_540_000, 2026) == "$6.5M"
    assert salary_text(760_000, 2026) == "$0.8M"
    assert salary_text(70_000, 1927) is None


def test_era_convert_identity():
    league, _, _ = fixtures.load(2026)
    r = per_pa(league.line)
    out = era_convert(r, r, r)
    for k in r:
        assert abs(out[k] - r[k]) < 1e-12


def test_bref_reads_commented_tables():
    html = """<table id="batting_standard"><tbody>
      <tr><th data-stat="year_ID">2026</th><td data-stat="onbase_plus_slugging_plus">104</td></tr>
      </tbody></table>
      <!-- <table id="batting_baserunning"><tbody>
      <tr><th data-stat="year_ID">2026</th><td data-stat="ROE">7</td></tr>
      </tbody></table> -->"""
    t = tables(html)
    assert find(t, 2026, "ROE") == "7"
    assert find(t, 2026, "onbase_plus_slugging_plus") == "104"


def test_fangraphs_csv():
    text = 'Name,Season,PA,wRC+,GB%,LD%,FB%,IFFB%\nGunnar Henderson,2026,702,101,44.1%,17.5%,38.4%,10.6%\n'
    rec = read(text)[("Gunnar Henderson", 2026)]
    assert rec["wrc_plus"] == 101 and abs(rec["GB"] - 0.441) < 1e-9
    bb = batted_ball_from_fg(rec)
    assert abs(bb["PU"] - 0.384 * 0.106) < 1e-9
