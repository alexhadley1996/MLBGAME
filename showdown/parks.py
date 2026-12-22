"""Park factors when no FanGraphs park file was uploaded.

1. Baseball Savant (2015+): component factors (1B, 2B, 3B, HR, BB, SO) for
   each venue, 3-year rolling, by the batter's side of the plate. Savant's
   numbers describe the ballpark itself (all games there), so they are halved
   here to cover a season that is half home games, like FanGraphs' factors.
2. Lahman database (1871-2025): one overall factor per team-season (BPF for
   hitters, PPF for pitchers), already for a full season. It is a run factor,
   so hits and homers get 60% of it each (boosting every hit by x% moves runs
   by about 1.6x%); strikeouts and walks are left neutral.
"""
import csv
from functools import lru_cache
from pathlib import Path

from . import config as C
from .models import ParkFactors

LAHMAN_PATH = Path(__file__).resolve().parent.parent / "data" / "lahman_parks.csv"


@lru_cache(maxsize=1)
def _lahman():
    out = {}
    try:
        with open(LAHMAN_PATH, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out.setdefault(int(r["yearID"]), []).append(r)
    except FileNotFoundError:
        pass
    return out


def _nick_match(full_name, nickname):
    a, b = (full_name or "").lower(), (nickname or "").lower()
    return bool(b) and (a == b or a.endswith(" " + b) or a.endswith(b))


def lahman(year, nickname, abbr="", role="hitter"):
    """ParkFactors from Lahman BPF/PPF, or None if the team isn't found."""
    rows = _lahman().get(int(year), [])
    row = next((r for r in rows if _nick_match(r["name"], nickname)), None)
    if row is None and abbr:
        row = next((r for r in rows if r["teamID"].upper() == abbr.upper()), None)
    if row is None:
        return None
    pf = float(row["PPF"] if role == "pitcher" else row["BPF"])
    hit = 100 + (pf - 100) * C.LAHMAN_HIT_SHARE
    return ParkFactors(single=hit, double=hit, triple=hit, HR=hit)


def from_savant(row):
    """ParkFactors from one Savant venue row (halved to a season's worth)."""
    half = lambda v: 100 + (v - 100) * C.SAVANT_PF_SEASON_SHARE if v is not None else 100
    return ParkFactors(single=half(row.get("1B")), double=half(row.get("2B")),
                       triple=half(row.get("3B")), HR=half(row.get("HR")),
                       SO=half(row.get("SO")), BB=half(row.get("BB")))
