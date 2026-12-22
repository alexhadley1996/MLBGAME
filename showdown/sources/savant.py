"""Baseball Savant CSV leaderboards (2015+): batted balls, spray, sprint speed,
outs above average, arm strength.

STATUS: URLs follow Savant's leaderboard pages with csv=true; not yet run live
(this build environment can't reach baseballsavant.mlb.com). Column names are
checked loosely so small renames don't break the import.
"""
import csv
import io
from .http import get

BASE = "https://baseballsavant.mlb.com/leaderboard"


def _rows(url):
    text = get(url).lstrip("\ufeff")
    return list(csv.DictReader(io.StringIO(text)))


def _num(row, *names):
    for n in names:
        v = row.get(n)
        if v not in (None, "", "null"):
            return float(v)
    return None


def by_player(rows, id_field="player_id"):
    return {int(r[id_field]): r for r in rows if r.get(id_field)}


def batted_ball(year, kind="batter"):
    """{mlb_id: {GB, LD, FB, PU, pull, center, oppo}} — shares as fractions."""
    rows = _rows(f"{BASE}/batted-ball?year={year}&type={kind}&min=1&csv=true")
    out = {}
    for r in rows:
        pid = r.get("id") or r.get("player_id")
        if not pid:
            continue
        pct = lambda *n: (_num(r, *n) or 0) / (100 if (_num(r, *n) or 0) > 1 else 1)
        out[int(pid)] = {
            "GB": pct("gb_rate", "groundballs_percent"), "LD": pct("ld_rate", "linedrives_percent"),
            "FB": pct("fb_rate", "flyballs_percent"), "PU": pct("pu_rate", "popups_percent"),
            "pull": pct("pull_rate", "pull_percent"), "center": pct("straight_rate", "straightaway_percent"),
            "oppo": pct("oppo_rate", "opposite_percent"),
        }
    return out


def sprint_speed(year):
    rows = _rows(f"{BASE}/sprint_speed?year={year}&position=&team=&min=1&csv=true")
    return {int(r["player_id"]): _num(r, "sprint_speed") for r in rows if r.get("player_id")}


def outs_above_average(year):
    """{mlb_id: [{position, oaa}]} (one row per position when Savant splits them)."""
    rows = _rows(f"{BASE}/outs_above_average?type=Fielder&year={year}&team=&range=year"
                 f"&min=1&pos=&roles=&viz=hide&csv=true")
    out = {}
    for r in rows:
        pid = r.get("player_id")
        if not pid:
            continue
        out.setdefault(int(pid), []).append({
            "position": r.get("primary_pos_formatted") or r.get("position"),
            "oaa": _num(r, "outs_above_average"),
        })
    return out


def arm_strength(year):
    rows = _rows(f"{BASE}/arm-strength?type=player&year={year}&minThrows=1&pos=&team=&csv=true")
    return {int(r["player_id"]): _num(r, "arm_overall", "max_arm_strength")
            for r in rows if r.get("player_id")}


def expected_stats(year, kind="batter"):
    """{mlb_id: {xBA, xSLG, xwOBA}} (2015+)."""
    rows = _rows(f"{BASE}/expected_statistics?type={kind}&year={year}&position=&team="
                 f"&min=1&csv=true")
    out = {}
    for r in rows:
        if r.get("player_id"):
            out[int(r["player_id"])] = {"xBA": _num(r, "est_ba"), "xSLG": _num(r, "est_slg"),
                                        "xwOBA": _num(r, "est_woba")}
    return out


def _catcher_rows(path, year):
    return _rows(f"{BASE}/{path}?game_type=Regular&n=1&season_end={year}&season_start={year}"
                 f"&split=no&team=&type=Cat&with_team_only=1&csv=true")


def _pid(r):
    v = r.get("player_id") or r.get("id") or r.get("catcher_id")
    return int(float(v)) if v else None


def catcher_framing(year):
    """{mlb_id: framing runs} (2015+)."""
    rows = _rows(f"https://baseballsavant.mlb.com/catcher_framing?year={year}&team=&min=1"
                 f"&type=catcher&sort=4,1&csv=true")
    out = {}
    for r in rows:
        pid, v = _pid(r), _num(r, "runs_extra_strikes", "rv_tot", "framing_runs")
        if pid and v is not None:
            out[pid] = v
    return out


def catcher_blocking(year):
    """{mlb_id: blocking runs} (2018+)."""
    out = {}
    for r in _catcher_rows("catcher-blocking", year):
        pid, v = _pid(r), _num(r, "catcher_blocking_runs", "blocking_runs")
        if pid and v is not None:
            out[pid] = v
    return out


def catcher_throwing(year):
    """{mlb_id: throwing runs} (2016+), caught-stealing runs above average."""
    out = {}
    for r in _catcher_rows("catcher-throwing", year):
        pid, v = _pid(r), _num(r, "catcher_stealing_runs", "cs_runs", "throwing_runs")
        if pid and v is not None:
            out[pid] = v
    return out
