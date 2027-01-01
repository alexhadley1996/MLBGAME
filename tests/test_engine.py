import pytest
from collections import OrderedDict

from showdown import fixtures, config as C
from showdown.baseline import build_baseline
from showdown.engine import build_hitter_card, build_pitcher_card
from showdown.chart import apply_mods, HITTER_LAYOUT, PITCHER_LAYOUT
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
    for c in cs.values():
        assert list(c["chart"])[-2:] == ["FB out (deep)", "HR"]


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
    assert cs["Steven Kwan"]["approach"] == "Contact"
    assert cs["Steven Kwan"]["power"] == "Slap"
    assert cs["Gunnar Henderson"]["approach"] == "Normal"
    assert cs["Sandy Alcantara"]["command"] == "Command"
    assert C.TRAIT_TAGS["Contact"] == "CON" and C.TRAIT_TAGS["Painter"] == "CMD"


def test_shrink_and_stretch():
    chart = OrderedDict([("SO", 20), ("GB out", 30), ("BB", 10), ("1B", 30),
                         ("FB out (deep)", 4), ("HR", 6)])
    c, cut, nums, _ = apply_mods(chart, {"SO": 0.55})
    assert c["SO"] == 11 and abs(cut - 0.09) < 1e-9 and nums == set(range(12, 21))
    c, cut, _, read = apply_mods(chart, {"SO": 1.15})
    assert c["SO"] == 23 and c["GB out"] == 27 and c["BB"] == 10 and cut == 0
    # HR sits at the end: shrinking cuts the bottom of the range ...
    c, cut, nums, _ = apply_mods(chart, {"HR": 0.5})
    assert c["HR"] == 3 and nums == {95, 96, 97}
    # ... and stretching turns deep fly balls into homers.
    c, cut, _, read = apply_mods(chart, {"HR": 1.25})
    assert c["HR"] == 8 and c["FB out (deep)"] == 2
    # Slugger / Slap are a flat one number, even on a card with no HR at all.
    c, _, _, _ = apply_mods(chart, {"HR": {"add": 1}})
    assert c["HR"] == 7 and c["FB out (deep)"] == 3
    c, cut, nums, _ = apply_mods(chart, {"HR": {"add": -1}})
    assert c["HR"] == 5 and nums == {95}
    none = dict(chart, HR=0)
    c, _, _, _ = apply_mods(none, {"HR": {"add": 1}})
    assert c["HR"] == 1 and c["FB out (deep)"] == 3


def test_regression_modes():
    from showdown.models import BattingLine, HitterSeason
    league, hitters, _ = fixtures.load(2026)
    B = build_baseline(league)
    g = hitters[0]
    hot = HitterSeason(name="Hot Rookie", year=2026, team="BAL", bats="R",
                       line=BattingLine(PA=100, H=35, D=8, T=1, HR=8, BB=12, SO=18, HBP=1),
                       batted_ball=g.batted_ball, wrc_plus=210)
    full = build_hitter_card(hot, B, regression="as_happened")
    small = build_hitter_card(hot, B, regression="small_sample")
    talent = build_hitter_card(hot, B, regression="true_talent")
    assert small["onbase"] < full["onbase"]
    assert small["validation"]["real"]["HR/650"] < full["validation"]["real"]["HR/650"]
    # True talent keeps more of a fast-settling stat (K%) than a slow one (HR rate).
    lg = stats(B.league_rates)
    keep = lambda k: ((talent["validation"]["real"][k] - lg[k])
                      / (full["validation"]["real"][k] - lg[k]))
    assert keep("K%") > keep("HR/650")
    # A full season is untouched by the small-sample option.
    a = build_hitter_card(g, B, regression="as_happened")["chart"]
    b = build_hitter_card(g, B, regression="small_sample")["chart"]
    assert a == b


def test_star_odds():
    hit, err, out = star_probs(0)
    assert (hit, err, out) == (0.50, 0.05, 0.50)
    hit, err, out = star_probs(3)
    assert err == 0.05 and out == 0.65 and hit == 0.35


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
    text = 'Name,Season,PA,wRC+,GB%,LD%,FB%,IFFB%,PlayerId,MLBAMID\nGunnar Henderson,2026,702,101,44.1%,17.5%,38.4%,10.6%,26289,683002\n'
    kind, rows = read(text)
    rec = rows[0]
    assert kind == "players" and rec["mlb_id"] == 683002
    assert rec["wrc_plus"] == 101 and abs(rec["GB"] - 0.441) < 1e-9
    kind, rows = read('Season,Team,Basic (5yr),3yr,1yr,1B,2B,3B,HR,SO,BB,GB,FB,LD,IFFB,FIP\n2026,Orioles,98,98,98,102,96,98,100,98,97,100,100,101,97,99\n')
    assert kind == "parks" and rows[0]["team"] == "Orioles" and rows[0]["single"] == 102
    bb = batted_ball_from_fg(rec)
    assert abs(bb["PU"] - 0.384 * 0.106) < 1e-9


def test_full_count_slots_keep_stats(cards):
    _, cs = cards
    sandy = cs["Sandy Alcantara"]
    assert sandy["chart"]["3-2"] >= 2 and sandy["chart"]["3-2"] % 2 == 0


def test_framing_and_steal_odds():
    from showdown.matchup import framing_k_share
    from showdown.game import _success
    assert framing_k_share(0) == 0.5 and framing_k_share(3) == 0.65
    assert abs(_success(0, C.STEAL_TARGET) - 0.75) < 1e-9      # average runner vs average battery
    assert _success(3, C.STEAL_TARGET) > _success(0, C.STEAL_TARGET)


def test_baserunning_ratings(cards):
    _, cs = cards
    g = cs["Gunnar Henderson"]
    assert g["running"] > g["steal"]          # fast and aggressive on the bases, poor 2026 stealer
    assert not g["green_light"]


def test_pierre_2003_steal_rating():
    from showdown.models import BattingLine
    from showdown.running import steal
    line = BattingLine(PA=746, H=204, D=28, T=7, HR=1, BB=45, SO=35, HBP=6, SB=65, CS=20)
    rating, green, success, _ = steal(line, None, 2573 / (2573 + 1132), 0.09)
    assert rating >= 1 and green


def test_simulator_runs():
    from showdown.game import Sim, Batter, Pitcher, Defense, report
    league, _, _ = fixtures.load(2026)
    B = build_baseline(league)
    lineup = [Batter(name="a", chart=B.hitter_chart, onbase=10) for _ in range(9)]
    st = Sim(lineup, Pitcher(name="p", chart=B.pitcher_chart, control=3), Defense(), seed=1).run(3000)
    r = report(st)
    assert 3.5 < r["R/G"] < 4.8
    assert 0.6 < r["SB%2"] < 0.9


def test_close_call_only_settles_toss_ups():
    from collections import OrderedDict
    from showdown.closecall import settle
    chart = OrderedDict([("A", 50), ("B", 50)])
    err = lambda c: (c["A"] - 50) ** 2 + 1.0          # 49/51 are 2x worse: not toss-ups
    stat = lambda c: {"SLG": c["B"] / 100}
    c, note = settle(chart, err, stat, {"SLG": 0.40}, ["xSLG"])
    assert c == chart and note is None
    err2 = lambda c: 1.0                               # every option equally accurate
    c, note = settle(chart, err2, stat, {"SLG": 0.40}, ["xSLG"])
    assert c["B"] == 49 and "xSLG" in note


def test_mlb_fielding_parsing(monkeypatch):
    from showdown.sources import mlb_statsapi as mlb
    def split(pos, inn, team=True, **kw):
        s = {"stat": dict(position={"abbreviation": pos}, innings=inn, **kw)}
        if team:
            s["team"] = {"id": 1}
        return s
    fake = [split("SS", "1100.2"), split("3B", "150.1"), split("DH", "0.0"),
            split("C", "300.0", team=True, stolenBases=20, caughtStealing=6),
            split("C", "200.0", team=True, stolenBases=10, caughtStealing=4)]
    monkeypatch.setattr(mlb, "season_splits", lambda *a: fake)
    rows = {r["position"]: r for r in mlb.fielding(1, 2026)}
    assert set(rows) == {"SS", "3B", "C"}
    assert rows["SS"]["innings"] == 1100.7 and rows["3B"]["innings"] == 150.3
    assert rows["C"]["innings"] == 500 and (rows["C"]["sb"], rows["C"]["cs"]) == (30, 10)


def test_catcher_run_game_from_savant():
    from showdown import running as RUN
    # +6 throwing and +4 blocking runs in 1100 innings (regressed) -> +2
    assert RUN.run_game(None, None, 0.23, 4.0, 6.0, 1100) == 2
    # nothing known -> average
    assert RUN.run_game(None, None, 0.23, None, None, 1100) == 0
    assert RUN.framing(15.0, 1100, 0.03) > 0


def test_bundled_constants():
    from showdown.assemble import bundled_constants
    w = bundled_constants(2014)
    assert w["wOBAScale"] == 1.304 and w["cFIP"] == 3.132 and w["runCS"] == -0.377
    assert bundled_constants(1871)["wHR"] == 1.584 and bundled_constants(1700) is None


def test_park_fallbacks():
    from showdown import parks
    col = parks.lahman(2025, "Rockies", "COL")          # BPF 112 -> hits +7.2%
    assert abs(col.HR - 107.2) < 1e-9 and col.SO == 100
    assert parks.lahman(2025, "Rockies", role="pitcher").HR > col.HR   # PPF 115
    assert parks.lahman(1927, "Yankees") is not None and parks.lahman(2025, "Nobody") is None
    sv = parks.from_savant({"1B": 110, "2B": 104, "3B": 140, "HR": 112, "BB": 98, "SO": 90})
    assert (sv.single, sv.triple, sv.HR, sv.SO) == (105, 120, 106, 95)


def test_savant_park_page_parsing(monkeypatch):
    from showdown.sources import savant
    page = ('<script>var data = [{"venue_id": 19, "venue_name": "Coors Field", '
            '"name_display_club": "Rockies", "main_team_id": 115, "index_1b": "110", '
            '"index_hr": "112", "index_so": "90"}];</script>')
    monkeypatch.setattr(savant, "get", lambda url, **k: "<html>" if "csv" in url else page)
    savant._MEMO.clear()
    t = savant.park_factors(2025)
    assert t["115"]["HR"] == 112 and t["rockies"]["1B"] == 110 and t["coors field"]["SO"] == 90


def test_running_throws_safe_held_out():
    from showdown.game import throw_odds
    # Average runner, average arm, single to CF, runner on 2nd: safe 12 or less, out 21+.
    safe, held, out = throw_odds(0, C.HIT_THROWS["2nd_to_home_on_1B"]["safe"]["CF"], 21)
    assert (safe, out) == (0.60, 0.0) and abs(held - 0.40) < 1e-9
    # A strong arm against a slow runner (ARM - RUN = +3) can get him: 3 numbers out.
    assert throw_odds(3, 12, 21)[2] == 0.15
    # Every play has a number for every spray zone, and first to third is easiest to right.
    for rule in C.HIT_THROWS.values():
        assert set(rule["safe"]) == {"LF", "LC", "CF", "RC", "RF"}
    s = C.HIT_THROWS["1st_to_3rd_on_1B"]["safe"]
    assert s["LF"] < s["CF"] < s["RF"]
    # Tag-ups use the same (safe, out) cells.
    assert C.TAG_HOME["medium"] == (17, 19)
    safe, held, out = throw_odds(0, *C.TAG_HOME["medium"])
    assert (safe, out) == (0.85, 0.10) and abs(held - 0.05) < 1e-9


def test_grounder_rules():
    from showdown.game import throw_odds
    for table in (C.GB_SECOND, C.GB_THIRD):
        assert set(table) == {"1B", "2B", "SS", "3B"}
    assert C.GB_SECOND["2B"] == "safe" and C.GB_SECOND["1B"] == "safe"
    # Reading a grounder to second with nobody out: average runner scores 55%, never out.
    safe, held, out = throw_odds(0, *C.GB_THIRD["2B"])
    assert (safe, out) == (0.55, 0.0) and abs(held - 0.45) < 1e-9
    # Going on contact scores more runners and loses more of them.
    s_on, o_on = C.GB_THIRD["SS"]
    read = throw_odds(0, s_on, o_on)
    contact = throw_odds(0, s_on + C.CONTACT_PLAY["safe"], o_on + C.CONTACT_PLAY["out"])
    assert contact[0] > read[0] and contact[2] > read[2]
    # Run expectancy: one out on the play costs runs.
    assert C.re24("__3", 1) > C.re24("__3", 2) > 0 and C.re24("123", 3) == 0


def test_infield_in_rule():
    from showdown.game import Sim
    assert set(C.INFIELD_IN) == {"single_on", "safe", "out"}
    assert C.INFIELD_IN["safe"] < 0 and C.INFIELD_IN["out"] < 0 and 1 <= C.INFIELD_IN["single_on"] <= 5
    # The simulator keeps the infield back unless told otherwise (league numbers).
    assert Sim([], None, None).infield_in == "never"
    assert Sim([], None, None, policy={"infield_in": "always"}).infield_in == "always"


def test_dice_version_runners_always_try():
    from showdown.game import Batter, Defense, Pitcher, Sim
    assert set(C.DICE_HITS) == {"out", "home_nobody_out", "third_two_outs"}
    assert set(C.DICE_STEALS) == {"green_2nd", "other_2nd", "green_3rd"}
    slow = Batter("slow", {}, 10, running=-3)
    # A slow runner against a strong arm: the manager holds him, the dice version sends him.
    man = Sim([], None, Defense(), policy={"mode": "manager"})
    dice = Sim([], None, Defense(), policy={"mode": "auto"})
    import random
    rng = random.Random(1)
    assert man._throw(slow, 2, 8, 21, 0.76, rng) == "stay"
    assert dice._throw(slow, 2, 8, 21, 0.76, rng) in ("safe", "held", "out")


def test_workings_match_the_card():
    from showdown import fixtures, workings
    from showdown.baseline import build_baseline
    from showdown.engine import build_hitter_card, build_pitcher_card
    league, hs, ps = fixtures.load(2026)
    B = build_baseline(league)
    h = build_hitter_card(hs[0], B)
    w = {x["rating"].split(" ")[0]: x for x in workings.explain(h, hs[0], B)}
    assert f"rounds to {h['natural_onbase']}" in " ".join(w["On-Base"]["steps"])
    assert any(x["rating"] == f"RUN {'+' if h['running'] > 0 else ''}{h['running']}".replace("-", "−")
               for x in workings.explain(h, hs[0], B))
    p = build_pitcher_card(ps[0], B)
    steps = " ".join(s for x in workings.explain(p, ps[0], B) for s in x["steps"])
    assert f"rounds to {p['natural_control']}" in steps and f"rounds to {p['ip']}." in steps
    # Workings never change the card version.
    from webapp import cardstore
    assert "workings.py" in cardstore._SKIP


def test_onbase_and_control_scale():
    from showdown import ratings as R
    onbase = {43: 6, 44: 7, 59: 7, 60: 8, 75: 8, 76: 9, 91: 9, 92: 10, 107: 10, 108: 11, 123: 11, 124: 12,
              139: 12, 140: 13, 155: 13, 156: 14, 171: 14, 172: 15, 187: 15, 188: 16, 203: 16, 204: 17,
              219: 17, 220: 18, 260: 18, 10: 6}
    for w, level in onbase.items():
        assert R.natural_onbase(wrc_plus=w)[0] == level, w
    control = {30: 7, 47: 7, 48: 6, 62: 6, 63: 5, 77: 5, 78: 4, 92: 4, 93: 3, 107: 3, 108: 2, 122: 2,
               123: 1, 137: 1, 138: 0, 170: 0}
    for f, level in control.items():
        assert R.natural_control(fip_minus=f)[0] == level, f
    assert (C.ONBASE_MIN, C.ONBASE_MAX, C.CONTROL_MIN, C.CONTROL_MAX) == (6, 18, 0, 7)


# ---------------------------------------------------------------- sims ---
def test_full_game_box_score_adds_up():
    from showdown import sims
    from tests.simleague import make_teams
    teams, cards = make_teams(2)
    a, h = teams
    extra = walkoffs = 0
    for seed in range(300):
        box = sims.play_game(a, h, sims.plan_game(a), sims.plan_game(h), cards, seed=seed)
        for key, other in (("away", "home"), ("home", "away")):
            s, o = box[key], box[other]
            assert sum(b["r"] for b in s["batting"]) == s["runs"] == sum(x for x in s["line"] if x is not None)
            assert sum(p["r"] for p in o["pitching"]) == s["runs"]          # every run charged to a pitcher
            assert sum(b["h"] for b in s["batting"]) == s["hits"]
            assert len(s["batting"]) == 9 and len({b["pos"] for b in s["batting"]}) == 9
            outs = sum(p["outs"] for p in o["pitching"])
            assert outs in range(3 * (box["innings"] - 1), 3 * box["innings"] + 1)
        assert box["away"]["runs"] != box["home"]["runs"]
        if box["innings"] >= 9 and box["home"]["line"][-1] is None:       # bottom of the last not played
            assert box["home"]["runs"] > box["away"]["runs"]
        if box["walkoff"]:
            walkoffs += 1
            assert box["home"]["runs"] > box["away"]["runs"]
        extra += box["innings"] > 9
        decs = [p["dec"] for k in ("away", "home") for p in box[k]["pitching"] if p["dec"]]
        assert decs.count("W") == 1 and decs.count("L") == 1 and decs.count("S") <= 1
        win = "away" if box["away"]["runs"] > box["home"]["runs"] else "home"
        assert any(p["dec"] == "W" for p in box[win]["pitching"])
        for k in ("away", "home"):
            closer = [p for p in box[k]["pitching"] if p["name"].endswith("Pitcher11")]
            if closer:                       # the closer only ever comes in for the 9th with a 1-3 run lead
                assert box[k]["pitching"][-1]["name"].endswith("Pitcher11") or box["innings"] > 9
    assert 0 < extra < 60 and walkoffs > 0


def test_extra_innings_runner_only_from_2020():
    from showdown import sims
    from tests.simleague import make_teams
    lengths = {}
    for year in (2019, 2026):
        teams, cards = make_teams(2, year)
        a, h = teams
        inn = [sims.play_game(a, h, sims.plan_game(a), sims.plan_game(h), cards, seed=s)["innings"] for s in range(400)]
        long_ones = [i for i in inn if i > 9]
        lengths[year] = sum(long_ones) / len(long_ones)
    assert lengths[2026] < lengths[2019]          # the runner on 2nd ends extra innings sooner


def test_season_schedule_and_usage():
    from collections import Counter
    from showdown import sims
    from tests.simleague import make_teams
    teams, cards = make_teams(4)
    sched = sims.make_schedule(teams, 40, 2026, seed=3)
    per = Counter()
    for _, a, h in sched:
        assert a != h
        per[a] += 1
        per[h] += 1
    assert set(per.values()) == {40}
    season = sims.Season(teams, cards, games=40, seed=3)
    res = season.run()
    assert len(res["log"]) == 80
    assert sum(t["W"] for t in res["teams"]) == sum(t["L"] for t in res["teams"]) == 80
    for t in teams:
        u = season.usage[t.abbr]
        assert u.played == 40
        starts = sorted(n for n in u.gs.values())
        assert sum(starts) == 40 and starts[0] >= 7          # five starters share the starts
        for m, days in u.pitched.items():                    # nobody pitches three days running
            assert not any(d in days and d + 1 in days and d + 2 in days for d in days)
    st = sims.standings(res)
    assert sum(len(rows) for _, _, rows in st) == 4
    lead = sims.leaders(res)
    assert lead["batting"][0][0] == "AVG" and lead["batting"][0][1]


def test_starters_get_four_days_rest():
    from showdown import sims
    from tests.simleague import make_teams
    teams, cards = make_teams(2)
    season = sims.Season(teams, cards, games=30, seed=1)
    res = season.run()
    for t in teams:
        games = [g for g in res["log"] if t.abbr in (g["away"], g["home"])]
        last = {}
        for i, g in enumerate(games):
            sp = g["plan"][t.abbr]["starter"]
            if sp in last:
                assert i - last[sp] >= sims.STARTER_REST
            last[sp] = i


def test_season_game_replays_exactly():
    from showdown import sims
    from tests.simleague import make_teams
    teams, cards = make_teams(2)
    res = sims.Season(teams, cards, games=10, seed=9).run()
    by = {t.abbr: t for t in teams}
    for g in res["log"][:5]:
        box = sims.play_game(by[g["away"]], by[g["home"]], g["plan"][g["away"]], g["plan"][g["home"]], cards,
                             seed=9 * 100003 + g["n"])
        assert (box["away"]["runs"], box["home"]["runs"]) == (g["ar"], g["hr"])


def test_swingman_innings_per_start():
    from showdown import ratings as R
    # Sean Manaea 2026: 33 games, 19 starts, 150.2 IP; 107.2 of them in his starts
    assert R.innings_rating(33, 19, 150.667) == 6                       # estimated without game logs
    assert R.innings_rating(33, 19, 150.667, start_ip=107.667, relief_ip=43.0) == 6
    per, how = R.innings_per(33, 19, 150.667, 107.667, 43.0)
    assert how == "starts_log" and abs(per - 5.67) < 0.01
    assert R.innings_rating(32, 32, 190.0) == 6                         # pure starter: unchanged
    assert R.innings_rating(60, 0, 62.0) == 1                           # pure reliever: unchanged
    # mostly relief, a few starts as an opener: relief outings only
    assert R.innings_per(50, 5, 60.0, start_ip=5.0, relief_ip=55.0) == (55.0 / 45, "relief_log")
    assert R.innings_per(50, 5, 60.0)[1] == "games"



def test_card_for_a_player_who_never_put_a_ball_in_play():
    """Three trips, three strikeouts: no batted balls, so the league mix stands in."""
    from showdown.models import HitterSeason, PitcherSeason, BattingLine, BattedBall
    from showdown import fixtures
    from showdown.baseline import build_baseline
    from showdown.engine import build_hitter_card, build_pitcher_card
    league, _, _ = fixtures.load(2026)
    BASE = build_baseline(league)
    line = BattingLine(PA=3, H=0, D=0, T=0, HR=0, BB=0, SO=3)
    card = build_hitter_card(HitterSeason("K Only", 2026, "", "R", line, BattedBall(0, 0, 0, 0)), BASE)
    assert sum(card["chart"].values()) == 100
    walk = BattingLine(PA=1, H=0, D=0, T=0, HR=0, BB=1, SO=0)
    pc = build_pitcher_card(PitcherSeason("One Walk", 2026, "", "R", walk, BattedBall(0, 0, 0, 0), G=1, IP=0), BASE)
    assert sum(pc["chart"].values()) == 100


def test_pitcher_charts_carry_no_triples():
    """Triples live on hitter charts; a pitcher's extra triples allowed become doubles."""
    import dataclasses
    from showdown import fixtures
    from showdown.baseline import build_baseline
    from showdown.engine import build_pitcher_card
    league, _, pitchers = fixtures.load(2026)
    B = build_baseline(league)
    p = pitchers[0]
    heavy = dataclasses.replace(p, allowed=dataclasses.replace(p.allowed, T=p.allowed.T + 12, D=max(0, p.allowed.D - 12)))
    for s in (p, heavy):
        for reg in ("small_sample", "as_happened", "true_talent"):
            card = build_pitcher_card(s, B, regression=reg)
            assert card["chart"].get("3B", 0) == 0 and sum(card["chart"].values()) == 100
