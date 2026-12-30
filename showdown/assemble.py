"""Put a player-season together from every source.

Each source is optional: if one fails or has no data for that season, the
card is still built and the gap is listed in the card's notes.

`store` supplies the FanGraphs uploads (see webapp/db.py). Set
DATA_MODE=fixtures to build only from data/fixtures (no network).
"""
import os
from functools import lru_cache
from . import config as C
from . import fixtures, players, salaries
from .models import (BattingLine, BattedBall, Spray, ParkFactors, League,
                     Fielding, HitterSeason, PitcherSeason)
from .baseline import build_baseline

# 2026 FanGraphs weights, used (rescaled) when a season's constants weren't uploaded.
W2026 = {"wBB": 0.698, "wHBP": 0.729, "w1B": 0.890, "w2B": 1.261, "w3B": 1.596,
         "wHR": 2.049, "wOBAScale": 1.238, "cFIP": 3.100}
DEFAULT_MIX = {"GB": 0.43, "LD": 0.24, "FB": 0.26, "PU": 0.07}


class EmptyStore:
    def fg_player(self, season, mlb_id): return None
    def fg_park(self, season, nickname): return None
    def fg_constants(self, season): return None
    def bref_has(self, season, table): return False
    def bref(self, season, table, key): return None
    def bref_rows(self, season, table): return None


class NoData(Exception):
    pass


def fixtures_mode():
    return os.environ.get("DATA_MODE", "").lower() == "fixtures"


def guess_kind(mlbam, year):
    """'pitcher' if he faced more batters than he batted that season, else 'hitter'."""
    if fixtures_mode():
        _, _, ps = fixtures.load(year)
        for p in ps:
            r = players.search(p.name)
            if r and r[0]["mlbam"] == str(mlbam):
                return "pitcher"
        return "hitter"
    from .sources import mlb_statsapi as mlb
    def total(group, key):
        try:
            sp = mlb.season_splits(mlbam, year, group)
        except Exception:
            return 0
        rows = [x for x in sp if "team" not in x] or sp
        return int(rows[0]["stat"].get(key, 0) or 0) if rows else 0
    return "pitcher" if total("pitching", "battersFaced") > total("hitting", "plateAppearances") else "hitter"


def _uploaded(store, year, table, ids, name):
    """(row, season_uploaded) from a Baseball Reference season table someone uploaded."""
    has = getattr(store, "bref_has", None)
    if not has or not has(year, table):
        return None, False
    from .sources.bref_csv import name_key
    row = store.bref(year, table, ids.get("bbref")) if ids.get("bbref") else None
    if row is None and name:
        row = store.bref(year, table, name_key(name))
    return row, True


def _uploaded_mix(row, hitter=True):
    from .sources import bref
    if not row:
        return None
    mix = bref.mix_from_rates(row.get("LD"), row.get("GB"), row.get("FB"))
    if mix and hitter and None not in (row.get("pull"), row.get("center"), row.get("oppo")):
        mix.update(pull=row["pull"], center=row["center"], oppo=row["oppo"])
    return mix


def _try(notes, label, fn, *a):
    try:
        return fn(*a)
    except Exception as e:                      # a source being down shouldn't stop a card
        notes.append(f"{label} unavailable ({type(e).__name__}: {str(e)[:120]})")
        return None


# -------------------------------------------------------------- league ---
_LEAGUES = {}


def league(year, store=None):
    """(League, Baseline) for a season, cached in memory."""
    if year in _LEAGUES:
        return _LEAGUES[year]
    if fixtures_mode():
        if not (fixtures.ROOT / f"{year}.json").exists():
            raise NoData(f"the test data only covers {', '.join(sorted(p.stem for p in fixtures.ROOT.glob('*.json')))}")
        lg, _, _ = fixtures.load(year)
        out = (lg, build_baseline(lg), [])
        _LEAGUES[year] = out
        return out
    from .sources import mlb_statsapi as mlb, bref, savant
    store = store or EmptyStore()
    notes = []
    line = mlb.league_totals(year)
    runs = _try(notes, "league runs", mlb.league_runs, year)
    up_rows = store.bref_rows(year, "bat_baserunning") if hasattr(store, "bref_rows") else None
    if up_rows:
        from .sources.bref_csv import league_baserunning as _up_league
        br = _up_league(up_rows)
    else:
        br = (_try(notes, "B-Ref league baserunning", bref.league_baserunning, year) or {}) if C.BREF_ENABLED else {}

    mix = None
    if year >= 2015:
        bb = _try(notes, "Savant batted balls", savant.batted_ball, year, "batter")
        if bb:
            n = len(bb)
            mix = {k: sum(v[k] for v in bb.values()) / n for k in DEFAULT_MIX}
    if not mix and C.BREF_ENABLED and year >= C.BREF_BATTED_BALL_FIRST_YEAR:
        mix = _try(notes, "B-Ref league batted balls", bref.league_batted_ball, year)
    if not mix:
        mix = dict(DEFAULT_MIX)
        notes.append("league batted-ball mix estimated")

    w = store.fg_constants(year) or bundled_constants(year)
    if not w:
        w = approx_weights(line, runs)
        notes.append("wOBA weights estimated (no FanGraphs constants for this season)")
    lg = League(year=year, line=line, batted_ball=BattedBall(**mix), woba_weights=w,
                roe_rate=(br.get("roe") / line.PA) if br.get("roe") else None,
                sb_pct=br.get("sb_pct") or (line.SB / (line.SB + line.CS) if line.SB + line.CS else None))
    lg.baserunning = {"XBT": br.get("xbt")}
    out = (lg, build_baseline(lg), notes)
    _LEAGUES[year] = out
    return out


CONSTANTS_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "fg_constants.csv")


@lru_cache(maxsize=1)
def _bundled():
    import csv
    try:
        with open(CONSTANTS_PATH, encoding="utf-8") as f:
            return {int(r["Season"]): {k: float(v) for k, v in r.items() if k != "Season" and v}
                    for r in csv.DictReader(f)}
    except FileNotFoundError:
        return {}


def bundled_constants(year):
    """FanGraphs Guts wOBA/FIP constants shipped with the site (1871-2026)."""
    return _bundled().get(int(year))


def approx_weights(line, runs=None):
    """Rescale the 2026 weights so league wOBA equals league OBP (FanGraphs' convention)."""
    pa = line.PA
    r = {"BB": line.BB / pa, "HBP": line.HBP / pa, "1B": line.singles / pa,
         "2B": line.D / pa, "3B": line.T / pa, "HR": line.HR / pa}
    raw = sum(W2026["w" + k] * v for k, v in r.items())
    obp = (line.H + line.BB + line.HBP) / pa
    s = obp / raw
    w = {k: v * s for k, v in W2026.items() if k.startswith("w") and k != "wOBAScale"}
    w["wOBA"] = obp
    w["wOBAScale"] = W2026["wOBAScale"] * s
    w["R/PA"] = runs / pa if runs else 0.118
    w["cFIP"] = W2026["cFIP"]
    return w


# ------------------------------------------------------------- players ---
def _team(splits, teams):
    """(abbr, nickname, team id) of the team he played most for."""
    team_rows = [s for s in splits if "team" in s]
    if not team_rows:
        return "", "", None
    key = "plateAppearances" if "plateAppearances" in team_rows[0]["stat"] else "battersFaced"
    top = max(team_rows, key=lambda s: s["stat"].get(key, 0))
    t = teams.get(top["team"]["id"], {})
    return t.get("abbr", ""), t.get("nickname", ""), top["team"]["id"]


def _park(store, year, nickname, notes, team_id=None, abbr="", side="", role="hitter"):
    """FanGraphs upload first, then Savant (2015+), then Lahman; else neutral."""
    from . import parks
    pf = store.fg_park(year, nickname) if nickname else None
    if pf:
        return ParkFactors(**{k: pf.get(k) or 100 for k in
                              ("single", "double", "triple", "HR", "SO", "BB", "GB", "FB", "LD")})
    if year >= 2015:
        from .sources import savant
        table = _try(notes, "Savant park factors", savant.park_factors, year, side) or {}
        row = table.get(str(team_id)) or table.get((nickname or "").lower())
        if row and any(row.get(k) is not None for k in ("1B", "HR", "SO")):
            return parks.from_savant(row)
    lp = parks.lahman(year, nickname, abbr, role)
    if lp:
        notes.append("park factors: overall team factor from the Lahman database")
        return lp
    notes.append("no park factors found for this season: park-neutral assumed")
    return ParkFactors()


def hitter(mlbam, year, store=None):
    if fixtures_mode():
        _, hs, _ = fixtures.load(year)
        for h in hs:
            r = players.search(h.name)
            if r and r[0]["mlbam"] == str(mlbam):
                return h
        raise NoData("not in the test data")
    from .sources import mlb_statsapi as mlb, bref, savant
    store = store or EmptyStore()
    notes = []
    ids = players.by_mlbam(mlbam) or {}
    splits = mlb.season_splits(mlbam, year, "hitting")
    if not splits:
        raise NoData(f"no {year} batting stats")
    total = [s for s in splits if "team" not in s] or splits
    line = mlb.batting_line(total[0]["stat"])
    info = mlb.person(mlbam, year)
    abbr, nick, team_id = _team(splits, _try(notes, "MLB teams", mlb.teams, year) or {})
    if len([s for s in splits if "team" in s]) > 1:
        notes.append(f"played for more than one team: park factors from {nick or 'his main team'}")

    fg = store.fg_player(year, mlbam) or {}
    mix = spray = sprint = None
    xstats, fielding = {}, []
    if year >= 2015:
        bb = (_try(notes, "Savant batted balls", savant.batted_ball, year, "batter") or {}).get(mlbam)
        if bb:
            mix = {k: bb[k] for k in DEFAULT_MIX}
            spray = Spray(bb["pull"], bb["center"], bb["oppo"]) if bb.get("pull") else None
        sprint = (_try(notes, "Savant sprint speed", savant.sprint_speed, year) or {}).get(mlbam)
        xstats = (_try(notes, "Savant expected stats", savant.expected_stats, year, "batter") or {}).get(mlbam, {})
    bref_bb = None
    if not mix:
        from .sources.fangraphs_csv import batted_ball_from_fg
        mix = batted_ball_from_fg(fg)
    up_adv, has_adv = _uploaded(store, year, "bat_advanced", ids, info["name"])
    if (not mix or not spray) and up_adv:
        bref_bb = _uploaded_mix(up_adv)
    elif ((not mix or not spray) and not has_adv and C.BREF_ENABLED and ids.get("bbref")
            and year >= C.BREF_BATTED_BALL_FIRST_YEAR):
        bref_bb = (_try(notes, "B-Ref batted balls", bref.season_batted_ball, year, "batter")
                   or {}).get(ids["bbref"])
    if not mix and bref_bb:
        mix = {k: bref_bb[k] for k in DEFAULT_MIX}
        notes.append("batted-ball mix from Baseball Reference")
    if not mix:
        mix = dict(DEFAULT_MIX)
        notes.append("batted-ball mix estimated from league average")
    if not spray and fg.get("pull"):
        spray = Spray(fg["pull"], fg["center"], fg["oppo"])
    if not spray and bref_bb and bref_bb.get("pull") is not None:
        spray = Spray(bref_bb["pull"], bref_bb["center"], bref_bb["oppo"])

    ex = {}
    up_run, has_run = _uploaded(store, year, "bat_baserunning", ids, info["name"])
    up_val, has_val = _uploaded(store, year, "bat_value", ids, info["name"])
    if has_run or has_val:                      # uploaded season tables: no per-player pages
        ex = {"roe": (up_run or {}).get("ROE"),
              "xbt": (up_run or {}).get("XBT") or (up_adv or {}).get("XBT"),
              "salary": (up_val or {}).get("Salary")}
    elif C.BREF_ENABLED and ids.get("bbref"):
        ex = _try(notes, "Baseball Reference", bref.hitter_extras, ids["bbref"], year) or {}
    rows = _try(notes, "MLB fielding", mlb.fielding, mlbam, year) or []
    if rows:
        oaa = {}
        if year >= 2016:
            for o in (_try(notes, "Savant OAA", savant.outs_above_average, year) or {}).get(mlbam, []):
                oaa[o["position"]] = o["oaa"]
        arm = (_try(notes, "Savant arm strength", savant.arm_strength, year) or {}).get(mlbam) if year >= 2020 else None
        catch = {}
        if any(f["position"] == "C" for f in rows):
            if year >= 2015:
                catch["framing"] = (_try(notes, "Savant framing", savant.catcher_framing, year) or {}).get(mlbam)
            if year >= 2016:
                catch["throwing"] = (_try(notes, "Savant catcher throwing", savant.catcher_throwing, year) or {}).get(mlbam)
            if year >= 2018:
                catch["blocking"] = (_try(notes, "Savant blocking", savant.catcher_blocking, year) or {}).get(mlbam)
        for f in rows:
            pos = f["position"]
            fielding.append(Fielding(
                position=pos, innings=f["innings"], oaa=oaa.get(pos),
                runs=None if pos in oaa else f["runs"],
                arm_mph=arm if pos in ("LF", "CF", "RF") else None,
                arm_pos_avg_mph=87.0 if arm and pos in ("LF", "CF", "RF") else None,
                sb_against=f["sb"] if pos == "C" and f["sb"] + f["cs"] else None,
                cs=f["cs"] if pos == "C" and f["sb"] + f["cs"] else None,
                framing_runs=catch.get("framing") if pos == "C" else None,
                throwing_runs=catch.get("throwing") if pos == "C" else None,
                blocking_runs=catch.get("blocking") if pos == "C" else None))
    line.ROE = int(ex["roe"]) if ex.get("roe") is not None else None
    if fg.get("IFH") is not None:
        line.IFH = int(fg["IFH"])

    wrc = fg.get("wrc_plus")
    return HitterSeason(
        name=info["name"], year=year, team=abbr, bats=info["bats"], line=line,
        batted_ball=BattedBall(**mix), spray=spray, wrc_plus=wrc, ops_plus=ex.get("ops_plus"),
        park=_park(store, year, nick, notes, team_id, abbr,
                   side={"L": "L", "R": "R"}.get(info["bats"], ""), role="hitter"),
        sprint_speed=sprint, xbt_pct=ex.get("xbt"),
        xstats={k: v for k, v in xstats.items() if v is not None},
        fielding=fielding, salary=_salary(mlbam, year, ex, notes), notes=notes)


def pitcher(mlbam, year, store=None):
    if fixtures_mode():
        _, _, ps = fixtures.load(year)
        for p in ps:
            r = players.search(p.name)
            if r and r[0]["mlbam"] == str(mlbam):
                return p
        raise NoData("not in the test data")
    from .sources import mlb_statsapi as mlb, bref, savant
    store = store or EmptyStore()
    notes = []
    ids = players.by_mlbam(mlbam) or {}
    splits = mlb.season_splits(mlbam, year, "pitching")
    if not splits:
        raise NoData(f"no {year} pitching stats")
    total = ([s for s in splits if "team" not in s] or splits)[0]["stat"]
    line = mlb.batting_line(total, pitching=True)
    info = mlb.person(mlbam, year)
    abbr, nick, team_id = _team(splits, _try(notes, "MLB teams", mlb.teams, year) or {})

    fg = store.fg_player(year, mlbam) or {}
    mix, xstats = None, {}
    if year >= 2015:
        bb = (_try(notes, "Savant batted balls", savant.batted_ball, year, "pitcher") or {}).get(mlbam)
        if bb:
            mix = {k: bb[k] for k in DEFAULT_MIX}
        xstats = (_try(notes, "Savant expected stats", savant.expected_stats, year, "pitcher") or {}).get(mlbam, {})
    if not mix:
        from .sources.fangraphs_csv import batted_ball_from_fg
        mix = batted_ball_from_fg(fg)
        up_adv, has_adv = _uploaded(store, year, "pit_advanced", ids, info["name"])
        if not mix and up_adv:
            mix = _uploaded_mix(up_adv, hitter=False)
            if mix:
                notes.append("batted-ball mix from Baseball Reference")
        if (not mix and not has_adv and C.BREF_ENABLED and ids.get("bbref")
                and year >= C.BREF_BATTED_BALL_FIRST_YEAR):
            bref_bb = (_try(notes, "B-Ref batted balls", bref.season_batted_ball, year, "pitcher")
                       or {}).get(ids["bbref"])
            if bref_bb:
                mix = {k: bref_bb[k] for k in DEFAULT_MIX}
                notes.append("batted-ball mix from Baseball Reference")
        if not mix:
            mix = dict(DEFAULT_MIX)
            notes.append("batted-ball mix estimated from league average")

    up_val, has_val = _uploaded(store, year, "pit_value", ids, info["name"])
    season_uploaded = has_val or any(
        getattr(store, "bref_has", lambda *a: False)(year, t) for t in ("bat_baserunning", "pit_advanced"))
    if season_uploaded:                          # uploaded season tables: no per-player pages
        ex = {"salary": (up_val or {}).get("Salary")}
    else:
        ex = _try(notes, "Baseball Reference", bref.pitcher_extras, ids["bbref"], year) if C.BREF_ENABLED and ids.get("bbref") else None
        ex = ex or {}
    era_minus = fg.get("era_minus")
    if era_minus is None and ex.get("era_plus"):
        era_minus = 10000 / ex["era_plus"]
    ip = float(str(total.get("inningsPitched", "0")).replace(".1", ".333").replace(".2", ".667"))
    G, GS = total.get("gamesPlayed", 0), total.get("gamesStarted", 0)
    start_ip = relief_ip = None
    if 0 < GS < G:                               # a swingman: split his innings by starts and relief
        split = _try(notes, "MLB game logs", mlb.start_relief_innings, mlbam, year)
        if split:
            start_ip, relief_ip = split
        else:
            notes.append("innings per start estimated (no game logs): each relief outing taken as at most 3 innings")
    return PitcherSeason(
        name=info["name"], year=year, team=abbr, throws=info["throws"], allowed=line,
        batted_ball=BattedBall(**mix), fip_minus=fg.get("fip_minus"), era_minus=era_minus,
        park=_park(store, year, nick, notes, team_id, abbr, role="pitcher"), G=G,
        GS=GS, IP=ip, start_IP=start_ip, relief_IP=relief_ip,
        sb_against=total.get("stolenBases"), cs_against=total.get("caughtStealing"),
        pickoffs=total.get("pickoffs"),
        xstats={k: v for k, v in xstats.items() if v is not None},
        salary=_salary(mlbam, year, ex, notes), notes=notes)


def _salary(mlbam, year, extras, notes):
    """Lahman database first (1995-2016), then Baseball Reference if it is on."""
    s = salaries.salary(mlbam, year)
    if s is None:
        s = extras.get("salary")
    if s is None and year > salaries.LAST_FREE_YEAR:
        notes.append("salary not available yet for seasons after 2016")
    return s


def seasons_for(row):
    """Season list for a register row (newest first)."""
    a, b = int(row["first_year"] or 0), int(row["last_year"] or 0)
    return list(range(b, a - 1, -1)) if a and b else []
