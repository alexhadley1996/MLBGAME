"""Baseball Savant CSV leaderboards (2015+): batted balls, spray, sprint speed,
outs above average, arm strength.

STATUS: URLs follow Savant's leaderboard pages with csv=true; not yet run live
(this build environment can't reach baseballsavant.mlb.com). Column names are
checked loosely so small renames don't break the import.
"""
import csv
import io
from .http import get
from .. import config as C

BASE = "https://baseballsavant.mlb.com/leaderboard"


import re as _re
import threading as _threading
import time as _time
from functools import wraps as _wraps
from .http import season_age

_MEMO = {}
_MEMO_LOCK = _threading.Lock()
MEMO_SECONDS = 6 * 3600
MEMO_MAX = 24             # about two seasons' worth of Savant tables


def _season_memo(fn):
    """Keep a parsed season table in memory, so each card doesn't re-read and
    re-parse the same whole-season download (they run to hundreds of KB)."""
    @_wraps(fn)
    def wrapper(*args, **kw):
        key = (fn.__name__, args, tuple(sorted(kw.items())))
        hit = _MEMO.get(key)
        if hit and _time.time() - hit[0] < MEMO_SECONDS:
            return hit[1]
        value = fn(*args, **kw)
        with _MEMO_LOCK:
            _MEMO[key] = (_time.time(), value)
            if len(_MEMO) > MEMO_MAX:            # oldest out: memory on the free plan is tight
                for k, _v in sorted(_MEMO.items(), key=lambda kv: kv[1][0])[:len(_MEMO) - MEMO_MAX]:
                    del _MEMO[k]
        return value
    return wrapper


def _url_year(url):
    m = _re.search(r"(?:[?&]year|season_end)=(\d{4})", url)
    return int(m.group(1)) if m else None


def _rows(url):
    text = get(url, max_age_days=season_age(_url_year(url))).lstrip("\ufeff")
    return list(csv.DictReader(io.StringIO(text)))


def _num(row, *names):
    for n in names:
        v = row.get(n)
        if v not in (None, "", "null"):
            return float(v)
    return None


def by_player(rows, id_field="player_id"):
    return {int(r[id_field]): r for r in rows if r.get(id_field)}


@_season_memo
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


@_season_memo
def sprint_speed(year):
    rows = _rows(f"{BASE}/sprint_speed?year={year}&position=&team=&min=1&csv=true")
    return {int(r["player_id"]): _num(r, "sprint_speed") for r in rows if r.get("player_id")}


@_season_memo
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


@_season_memo
def arm_strength(year):
    rows = _rows(f"{BASE}/arm-strength?type=player&year={year}&minThrows=1&pos=&team=&csv=true")
    return {int(r["player_id"]): _num(r, "arm_overall", "max_arm_strength")
            for r in rows if r.get("player_id")}


@_season_memo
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


@_season_memo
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


@_season_memo
def catcher_blocking(year):
    """{mlb_id: blocking runs} (2018+)."""
    out = {}
    for r in _catcher_rows("catcher-blocking", year):
        pid, v = _pid(r), _num(r, "catcher_blocking_runs", "blocking_runs")
        if pid and v is not None:
            out[pid] = v
    return out


@_season_memo
def catcher_throwing(year):
    """{mlb_id: throwing runs} (2016+), caught-stealing runs above average."""
    out = {}
    for r in _catcher_rows("catcher-throwing", year):
        pid, v = _pid(r), _num(r, "catcher_stealing_runs", "cs_runs", "throwing_runs")
        if pid and v is not None:
            out[pid] = v
    return out


def _first(row, *names):
    for n in names:
        if n in row and row[n] not in (None, "", "null"):
            try:
                return float(row[n])
            except (TypeError, ValueError):
                pass
    return None


@_season_memo
def park_factors(year, side=""):
    """{key: {team_id, team, venue, 1B, 2B, 3B, HR, BB, SO}} for each venue (2015+).

    side: "L", "R" or "" (all batters). Keys are the MLB team id (as a string)
    and the lower-case team / venue names, so callers can match either.
    The leaderboard's rows are read from its CSV if offered, otherwise from the
    data embedded in the page.
    """
    import json, re
    url = (f"{BASE}/statcast-park-factors?type=year&year={year}&batSide={side}"
           f"&stat=index_wOBA&condition=All&rolling={C.SAVANT_PF_ROLLING}")
    rows = []
    try:
        text = get(url + "&csv=true", max_age_days=season_age(year)).lstrip("\ufeff")
        if "venue" in text.split("\n", 1)[0].lower():
            rows = list(csv.DictReader(io.StringIO(text)))
    except Exception:
        rows = []
    if not rows:
        html = get(url, max_age_days=season_age(year))
        m = re.search(r"var\s+data\s*=\s*(\[.*?\]);", html, re.S)
        if not m:
            raise ValueError("park factor rows not found on the Savant page")
        rows = json.loads(m.group(1))
    out = {}
    for r in rows:
        rec = {"team_id": str(r.get("main_team_id") or r.get("team_id") or "").split(".")[0],
               "team": r.get("name_display_club") or r.get("team_name") or r.get("team") or "",
               "venue": r.get("venue_name") or r.get("venue") or ""}
        for k in ("1b", "2b", "3b", "hr", "bb", "so"):
            rec[k.upper()] = _first(r, f"index_{k}", f"{k}_index", k)
        for key in (rec["team_id"], rec["team"].lower(), rec["venue"].lower()):
            if key:
                out[key] = rec
    return out
