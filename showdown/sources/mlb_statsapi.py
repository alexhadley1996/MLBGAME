"""MLB Stats API (statsapi.mlb.com): player search and season lines.

Includes doubles and triples allowed by pitchers, which Baseball Reference's
player pages don't show.

STATUS: written against the public API's documented shape; not yet run live
(this build environment can't reach statsapi.mlb.com).
"""
from urllib.parse import quote
from .http import get, season_age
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
    d = get(f"{API}/teams?season={year}&sportId=1", max_age_days=season_age(year), as_json=True)
    return {t["id"]: {"abbr": t.get("abbreviation", ""), "nickname": t.get("teamName", "")}
            for t in d.get("teams", [])}


def season_splits(person_id, year, group):
    """All splits for a season: one per team, plus a total row when traded."""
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
