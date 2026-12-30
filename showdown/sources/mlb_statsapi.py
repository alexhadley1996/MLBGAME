"""MLB Stats API (statsapi.mlb.com): player search and season lines.

Includes doubles and triples allowed by pitchers, which Baseball Reference's
player pages don't show.

STATUS: written against the public API's documented shape; not yet run live
(this build environment can't reach statsapi.mlb.com).
"""
import gc
import threading
import time
from urllib.parse import quote
from .http import get, season_age
from ..models import BattingLine

API = "https://statsapi.mlb.com/api/v1"

# ------------------------------------------------------ whole-season tables ---
# One request per group covers every player in a season, so building a card
# doesn't ask MLB about each player separately. Per-player requests remain the
# fallback (a player missing from the table, or a traded player whose table
# rows don't include a combined line).
BULK_MEMO_SECONDS = 6 * 3600
BULK_MEMO_SEASONS = 2          # Render's free plan has 512 MB: keep only recent seasons in memory
_bulk = {}
_bulk_lock = threading.Lock()
_bulk_off = False      # tests and fixtures can switch the bulk path off

# Only the stats cards use, so the season download stays small (MLB's "fields"
# filter) and so what's kept in memory is small even if the filter is ignored.
STAT_KEYS = {
    "hitting": ["plateAppearances", "atBats", "hits", "doubles", "triples", "homeRuns",
                "baseOnBalls", "intentionalWalks", "strikeOuts", "hitByPitch", "sacFlies",
                "sacBunts", "stolenBases", "caughtStealing", "groundIntoDoublePlay"],
    "pitching": ["battersFaced", "inningsPitched", "gamesPlayed", "gamesPitched", "gamesStarted",
                 "hits", "doubles", "triples", "homeRuns", "baseOnBalls", "strikeOuts",
                 "hitByPitch", "sacFlies", "sacBunts", "stolenBases", "caughtStealing", "pickoffs"],
    "fielding": ["innings", "games", "gamesStarted", "stolenBases", "caughtStealing"],
}
_MUST = {"hitting": "plateAppearances", "pitching": "battersFaced", "fielding": "innings"}


def _remember(key, value):
    with _bulk_lock:
        _bulk[key] = (time.time(), value)
        seasons = sorted({k[0] for k in _bulk}, key=lambda y: max(t for (yy, _), (t, _v) in _bulk.items() if yy == y))
        for old in seasons[:-BULK_MEMO_SEASONS]:
            for k in [k for k in _bulk if k[0] == old]:
                del _bulk[k]


def _compact(sp, group):
    stat = sp.get("stat") or {}
    out = {"stat": {k: stat[k] for k in STAT_KEYS[group] if k in stat}}
    pos = stat.get("position") or sp.get("position")
    if pos:
        out["stat"]["position"] = {"abbreviation": pos.get("abbreviation")}
    if "team" in sp:
        out["team"] = {"id": (sp.get("team") or {}).get("id")}
    return out


def _season_table(year, group):
    """{player_id: [splits]} for a season and group, or None if unavailable."""
    if _bulk_off:
        return None
    key = (int(year), group)
    hit = _bulk.get(key)
    if hit and time.time() - hit[0] < BULK_MEMO_SECONDS:
        return hit[1]
    fields = ",".join(["stats", "splits", "player", "id", "team", "stat", "position",
                       "abbreviation"] + STAT_KEYS[group])
    table = None
    try:
        d = get(f"{API}/stats?stats=season&group={group}&season={year}&sportId=1"
                f"&playerPool=ALL&limit=10000&fields={fields}",
                max_age_days=season_age(year), as_json=True)
        splits = (d.get("stats") or [{}])[0].get("splits", [])
        del d
        table = {}
        for sp in splits:
            pid = (sp.get("player") or {}).get("id")
            if pid:
                table.setdefault(int(pid), []).append(_compact(sp, group))
        del splits
        sample = next(iter(table.values()), [{}])[0].get("stat", {})
        if not table or _MUST[group] not in sample:
            table = None            # empty or missing what cards need: ask player by player
    except Exception:
        table = None
    gc.collect()
    _remember(key, table)
    return table


def _season_people(year):
    """{player_id: {name, bats, throws}} for everyone who played that season."""
    if _bulk_off:
        return None
    key = (int(year), "people")
    hit = _bulk.get(key)
    if hit and time.time() - hit[0] < BULK_MEMO_SECONDS:
        return hit[1]
    people = None
    try:
        d = get(f"{API}/sports/1/players?season={year}"
                f"&fields=people,id,fullName,batSide,pitchHand,code",
                max_age_days=season_age(year), as_json=True)
        people = {int(p["id"]): {"name": p.get("fullName", ""),
                                 "bats": (p.get("batSide") or {}).get("code", "R"),
                                 "throws": (p.get("pitchHand") or {}).get("code", "R")}
                  for p in d.get("people", []) if p.get("id")}
        del d
        people = people or None
    except Exception:
        people = None
    gc.collect()
    _remember(key, people)
    return people


def _bulk_splits(person_id, year, group):
    table = _season_table(year, group)
    if not table:
        return None
    rows = table.get(int(person_id))
    if not rows:
        return None
    with_team = [r for r in rows if "team" in r]
    if group != "fielding" and len(with_team) > 1 and len(with_team) == len(rows):
        return None          # traded, no combined line in the table: ask about him directly
    return rows


def warm_season(year):
    """Download a season's tables ahead of time (the builder calls this)."""
    for g in ("hitting", "pitching", "fielding"):
        _season_table(year, g)
    _season_people(year)


def search(name):
    d = get(f"{API}/people/search?names={quote(name)}&sportIds=1", as_json=True)
    return [{"id": p["id"], "name": p["fullName"], "active": p.get("active"),
             "debut": p.get("mlbDebutDate")} for p in d.get("people", [])]


def person(person_id, year=None):
    if year is not None:
        hit = (_season_people(year) or {}).get(int(person_id))
        if hit:
            return dict(hit)
    d = get(f"{API}/people/{person_id}", as_json=True)
    p = d["people"][0]
    return {"name": p["fullName"], "bats": p.get("batSide", {}).get("code", "R"),
            "throws": p.get("pitchHand", {}).get("code", "R")}


def teams(year):
    """{team_id: {abbr, nickname}} for a season."""
    d = get(f"{API}/teams?season={year}&sportId=1", max_age_days=season_age(year), as_json=True)
    return {t["id"]: {"abbr": t.get("abbreviation", ""), "nickname": t.get("teamName", "")}
            for t in d.get("teams", [])}


def season_splits(person_id, year, group):
    """All splits for a season: one per team, plus a total row when traded."""
    bulk = _bulk_splits(person_id, year, group)
    if bulk is not None:
        return bulk
    d = get(f"{API}/people/{person_id}/stats?stats=season&season={year}&group={group}",
            max_age_days=season_age(year), as_json=True)
    return d["stats"][0]["splits"] if d.get("stats") else []


def season_stats(person_id, year, group):
    """group = 'hitting' or 'pitching'. Returns the raw stat dict (combined teams)."""
    d = get(f"{API}/people/{person_id}/stats?stats=season&season={year}&group={group}",
            max_age_days=season_age(year), as_json=True)
    splits = d["stats"][0]["splits"] if d.get("stats") else []
    if not splits:
        return None
    # When a player changed teams the API lists each team and (usually) a total;
    # the total has no "team" key.
    total = [s for s in splits if "team" not in s]
    return (total or splits)[0]["stat"]


def start_relief_innings(person_id, year):
    """(innings in starts, innings in relief) for one season, from his game logs."""
    d = get(f"{API}/people/{person_id}/stats?stats=gameLog&group=pitching&season={year}&sportId=1",
            max_age_days=season_age(year), as_json=True)
    start = relief = 0.0
    games = 0
    for sp in (d.get("stats") or [{}])[0].get("splits", []):
        st = sp.get("stat") or {}
        ip = _innings(st.get("inningsPitched"))
        games += 1
        if int(st.get("gamesStarted") or 0):
            start += ip
        else:
            relief += ip
    if not games:
        return None
    return start, relief


def batting_line(stat, pitching=False):
    return BattingLine(
        PA=stat["battersFaced"] if pitching else stat["plateAppearances"],
        H=stat["hits"], D=stat["doubles"], T=stat["triples"], HR=stat["homeRuns"],
        BB=stat["baseOnBalls"], SO=stat["strikeOuts"], HBP=stat.get("hitByPitch", 0),
        SF=stat.get("sacFlies", 0), SH=stat.get("sacBunts", 0),
        SB=stat.get("stolenBases", 0), CS=stat.get("caughtStealing", 0))


def league_runs(year):
    d = get(f"{API}/teams/stats?season={year}&group=hitting&stats=season&sportIds=1",
            max_age_days=season_age(year), as_json=True)
    return sum(int(s["stat"].get("runs", 0)) for s in d["stats"][0]["splits"])


def league_totals(year):
    """Sum every team's season batting line into a league line."""
    d = get(f"{API}/teams/stats?season={year}&group=hitting&stats=season&sportIds=1",
            max_age_days=season_age(year), as_json=True)
    keys = ["plateAppearances", "hits", "doubles", "triples", "homeRuns", "baseOnBalls",
            "strikeOuts", "hitByPitch", "sacFlies", "sacBunts", "stolenBases", "caughtStealing"]
    tot = {k: 0 for k in keys}
    for s in d["stats"][0]["splits"]:
        for k in keys:
            tot[k] += int(s["stat"].get(k, 0))
    return batting_line(tot)


def _innings(v):
    """'1234.1' (outs as tenths) -> 1234.333."""
    s = str(v or "0")
    whole, _, outs = s.partition(".")
    return int(whole or 0) + (int(outs or 0) / 3)


def fielding(person_id, year):
    """[{position, innings, sb, cs}] for one season, one row per position.

    Replaces Baseball Reference for positions played. Fielding runs come from
    Savant (OAA, 2016+); catchers' steals against come from here.
    """
    splits = season_splits(person_id, year, "fielding")
    by_pos = {}
    for s in splits:
        st = s.get("stat", {})
        pos = ((st.get("position") or s.get("position") or {}).get("abbreviation") or "").upper()
        if not pos or pos in ("P", "DH", "PH", "PR", "OF", "TWP"):
            continue
        row = by_pos.setdefault(pos, {"position": pos, "innings": 0.0, "sb": 0, "cs": 0,
                                      "total": [], "teams": []})
        part = {"innings": _innings(st.get("innings")),
                "sb": int(st.get("stolenBases") or 0), "cs": int(st.get("caughtStealing") or 0)}
        # a traded player can get per-team rows and a combined row (no "team" key)
        (row["teams"] if "team" in s else row["total"]).append(part)
    out = []
    for pos, row in by_pos.items():
        parts = row["total"] or row["teams"]
        out.append({"position": pos, "runs": None,
                    "innings": round(sum(p["innings"] for p in parts), 1),
                    "sb": sum(p["sb"] for p in parts), "cs": sum(p["cs"] for p in parts)})
    return sorted(out, key=lambda r: -r["innings"])
