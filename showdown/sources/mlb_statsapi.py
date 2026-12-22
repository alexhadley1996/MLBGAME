"""MLB Stats API (statsapi.mlb.com): player search and season lines.

Includes doubles and triples allowed by pitchers, which Baseball Reference's
player pages don't show.

STATUS: written against the public API's documented shape; not yet run live
(this build environment can't reach statsapi.mlb.com).
"""
from urllib.parse import quote
from .http import get
from ..models import BattingLine

API = "https://statsapi.mlb.com/api/v1"


def search(name):
    d = get(f"{API}/people/search?names={quote(name)}&sportIds=1", as_json=True)
    return [{"id": p["id"], "name": p["fullName"], "active": p.get("active"),
             "debut": p.get("mlbDebutDate")} for p in d.get("people", [])]


def person(person_id):
    d = get(f"{API}/people/{person_id}", as_json=True)
    p = d["people"][0]
    return {"name": p["fullName"], "bats": p.get("batSide", {}).get("code", "R"),
            "throws": p.get("pitchHand", {}).get("code", "R")}


def teams(year):
    """{team_id: {abbr, nickname}} for a season."""
    d = get(f"{API}/teams?season={year}&sportId=1", as_json=True)
    return {t["id"]: {"abbr": t.get("abbreviation", ""), "nickname": t.get("teamName", "")}
            for t in d.get("teams", [])}


def season_splits(person_id, year, group):
    """All splits for a season: one per team, plus a total row when traded."""
    d = get(f"{API}/people/{person_id}/stats?stats=season&season={year}&group={group}",
            as_json=True)
    return d["stats"][0]["splits"] if d.get("stats") else []


def season_stats(person_id, year, group):
    """group = 'hitting' or 'pitching'. Returns the raw stat dict (combined teams)."""
    d = get(f"{API}/people/{person_id}/stats?stats=season&season={year}&group={group}",
            as_json=True)
    splits = d["stats"][0]["splits"] if d.get("stats") else []
    if not splits:
        return None
    # When a player changed teams the API lists each team and (usually) a total;
    # the total has no "team" key.
    total = [s for s in splits if "team" not in s]
    return (total or splits)[0]["stat"]


def batting_line(stat, pitching=False):
    return BattingLine(
        PA=stat["battersFaced"] if pitching else stat["plateAppearances"],
        H=stat["hits"], D=stat["doubles"], T=stat["triples"], HR=stat["homeRuns"],
        BB=stat["baseOnBalls"], SO=stat["strikeOuts"], HBP=stat.get("hitByPitch", 0),
        SF=stat.get("sacFlies", 0), SH=stat.get("sacBunts", 0),
        SB=stat.get("stolenBases", 0), CS=stat.get("caughtStealing", 0))


def league_runs(year):
    d = get(f"{API}/teams/stats?season={year}&group=hitting&stats=season&sportIds=1",
            as_json=True)
    return sum(int(s["stat"].get("runs", 0)) for s in d["stats"][0]["splits"])


def league_totals(year):
    """Sum every team's season batting line into a league line."""
    d = get(f"{API}/teams/stats?season={year}&group=hitting&stats=season&sportIds=1",
            as_json=True)
    keys = ["plateAppearances", "hits", "doubles", "triples", "homeRuns", "baseOnBalls",
            "strikeOuts", "hitByPitch", "sacFlies", "sacBunts", "stolenBases", "caughtStealing"]
    tot = {k: 0 for k in keys}
    for s in d["stats"][0]["splits"]:
        for k in keys:
            tot[k] += int(s["stat"].get(k, 0))
    return batting_line(tot)
