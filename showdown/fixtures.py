"""Load hand-entered test seasons from data/fixtures/*.json."""
import json
from pathlib import Path
from .models import (BattingLine, BattedBall, Spray, ParkFactors, League,
                     Fielding, HitterSeason, PitcherSeason)

ROOT = Path(__file__).resolve().parent.parent / "data" / "fixtures"


def load(year):
    d = json.loads((ROOT / f"{year}.json").read_text())
    lg = d["league"]
    league = League(year=lg["year"], line=BattingLine(**lg["line"]),
                    batted_ball=BattedBall(**lg["batted_ball"]),
                    woba_weights=lg["woba_weights"], roe_rate=lg.get("roe_rate"),
                    sb_pct=lg.get("sb_pct"))
    league.baserunning = lg.get("baserunning", {})
    parks = {k: ParkFactors(**v) for k, v in d.get("parks", {}).items()}
    hitters = []
    for h in d.get("hitters", []):
        hitters.append(HitterSeason(
            name=h["name"], year=h["year"], team=h["team"], bats=h["bats"],
            line=BattingLine(**h["line"]), batted_ball=BattedBall(**h["batted_ball"]),
            spray=Spray(**h["spray"]) if h.get("spray") else None,
            wrc_plus=h.get("wrc_plus"), ops_plus=h.get("ops_plus"),
            park=parks.get(h["team"], ParkFactors()), sprint_speed=h.get("sprint_speed"),
            xbt_pct=h.get("xbt_pct"), xstats=h.get("xstats", {}),
            fielding=[Fielding(**f) for f in h.get("fielding", [])],
            salary=h.get("salary"), notes=list(h.get("notes", []))))
    pitchers = []
    for p in d.get("pitchers", []):
        pitchers.append(PitcherSeason(
            name=p["name"], year=p["year"], team=p["team"], throws=p["throws"],
            allowed=BattingLine(**p["allowed"]), batted_ball=BattedBall(**p["batted_ball"]),
            fip_minus=p.get("fip_minus"), era_minus=p.get("era_minus"),
            park=parks.get(p["team"], ParkFactors()), G=p.get("G", 0), GS=p.get("GS", 0),
            IP=p.get("IP", 0.0), salary=p.get("salary"), xstats=p.get("xstats", {}), notes=list(p.get("notes", []))))
    return league, hitters, pitchers
