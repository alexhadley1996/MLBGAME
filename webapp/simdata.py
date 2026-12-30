"""Real team-seasons for the sims: who played for each team and how much,
joined to the ready-made cards.

Playing time comes from MLB's season tables (the same ones the cards are built
from, already saved in the database): starts at each position for hitters,
games started, relief games, saves and holds for pitchers, all per team, so a
traded player counts for each team he played for. If those tables can't be had
(test mode, or MLB is down), teams are made from the cards alone: each card's
main team, starts from its fielding innings, starters and relievers by role.
"""
import json
import os
import time
from collections import defaultdict

from showdown.sims import Team, POSITIONS, PA_PER_START
from . import db

# 2013-on alignment, for when MLB's team list isn't available.
DIVISIONS = {
    "AL East": ["BAL", "BOS", "NYY", "TB", "TOR"], "AL Central": ["CWS", "CLE", "DET", "KC", "MIN"],
    "AL West": ["ATH", "OAK", "HOU", "LAA", "SEA", "TEX"], "NL East": ["ATL", "MIA", "NYM", "PHI", "WSH"],
    "NL Central": ["CHC", "CIN", "MIL", "PIT", "STL"], "NL West": ["ARI", "AZ", "COL", "LAD", "SD", "SF"],
}
_CACHE = {}                 # (year, regression, version) -> (time, teams, cards, notes)
CACHE_SECONDS = 600


KEEP = ("kind", "name", "year", "team", "bats", "throws", "chart", "onbase", "control", "mods", "spray",
        "steal", "running", "green_light", "defense", "ip", "role", "hold", "salary")


def slim(card):
    """Just what a game needs from a card (saves memory over a whole league)."""
    out = {k: card[k] for k in KEEP if k in card}
    real = (card.get("validation") or {}).get("real") or {}
    out["validation"] = {"real": {"wOBA": real.get("wOBA")}}
    return out


def _fixtures():
    return os.environ.get("DATA_MODE", "").lower() == "fixtures"


def _short(name):
    """'American League East' -> 'AL East'."""
    name = name or ""
    for long, short in (("American League", "AL"), ("National League", "NL")):
        name = name.replace(long, short)
    return name.strip()


def _ip(text):
    try:
        whole, _, part = str(text or "0").partition(".")
        return int(whole) + int(part or 0) / 3
    except ValueError:
        return 0.0


def _mlb_tables(year):
    """(teams by id, hitting rows, fielding rows, pitching rows) from MLB, or None."""
    from showdown.sources import mlb_statsapi as mlb
    from showdown.sources.http import get, season_age
    age = season_age(year)
    t = get(f"{mlb.API}/teams?season={year}&sportId=1", max_age_days=age, as_json=True)
    teams = {}
    for x in t.get("teams", []):
        teams[x["id"]] = {"abbr": x.get("abbreviation", ""), "name": x.get("teamName") or x.get("name", ""),
                          "league": _short((x.get("league") or {}).get("name")),
                          "division": _short((x.get("division") or {}).get("name"))}
    hitting = mlb._season_table(year, "hitting")
    fielding = mlb._season_table(year, "fielding")
    fields = "stats,splits,player,id,team,stat,gamesStarted,gamesPitched,gamesPlayed,saves,holds,inningsPitched"
    p = get(f"{mlb.API}/stats?stats=season&group=pitching&season={year}&sportId=1&playerPool=ALL"
            f"&limit=10000&fields={fields}", max_age_days=age, as_json=True)
    pitching = defaultdict(list)
    for sp in (p.get("stats") or [{}])[0].get("splits", []):
        pid = (sp.get("player") or {}).get("id")
        if pid and "team" in sp:
            pitching[int(pid)].append(sp)
    if not teams or not hitting or not fielding or not pitching:
        return None
    return teams, hitting, fielding, pitching


def _from_mlb(year, cards, tables, notes):
    teams_by_id, hitting, fielding, pitching = tables
    teams = {}

    def team(tid):
        info = teams_by_id.get(tid)
        if not info or not info["abbr"]:
            return None
        if tid not in teams:
            teams[tid] = Team(info["abbr"], year, info["name"], info["league"], info["division"])
        return teams[tid]

    missing = defaultdict(int)
    starts = defaultdict(lambda: defaultdict(float))      # (tid, mlbam) -> pos -> starts
    for pid, rows in fielding.items():
        for r in rows:
            tid = (r.get("team") or {}).get("id")
            pos = ((r.get("stat") or {}).get("position") or {}).get("abbreviation")
            if tid and pos in POSITIONS + ["DH"]:
                starts[(tid, pid)][pos] += float(r["stat"].get("gamesStarted") or 0)
    for pid, rows in hitting.items():
        for r in rows:
            tid = (r.get("team") or {}).get("id")
            pa = float((r.get("stat") or {}).get("plateAppearances") or 0)
            t = team(tid) if tid else None
            if not t or pa <= 0:
                continue
            card = cards.get(("hitter", pid))
            if not card:
                if ("pitcher", pid) not in cards:      # a pitcher who batted isn't missing
                    missing[t.abbr] += 1
                continue
            st = dict(starts.get((tid, pid), {}))
            if "DH" not in st:                     # starts he didn't make in the field were at DH
                dh = round(pa / PA_PER_START) - sum(st.values())
                if dh > 0:
                    st["DH"] = dh
            t.hitters[pid] = {"card": card, "starts": st}
    for pid, rows in pitching.items():
        for r in rows:
            tid = (r.get("team") or {}).get("id")
            t = team(tid)
            stat = r.get("stat") or {}
            if not t or _ip(stat.get("inningsPitched")) <= 0:
                continue
            card = cards.get(("pitcher", pid))
            if not card:
                if ("hitter", pid) not in cards:       # a position player who pitched isn't missing
                    missing[t.abbr] += 1
                continue
            g = int(stat.get("gamesPitched") or stat.get("gamesPlayed") or 0)
            gs = int(stat.get("gamesStarted") or 0)
            t.pitchers[pid] = {"card": card, "gs": gs, "relief": max(0, g - gs),
                               "sv": int(stat.get("saves") or 0), "hld": int(stat.get("holds") or 0)}
    for t in teams.values():
        t.games = sum(p["gs"] for p in t.pitchers.values()) or 162
        # scale DH starts so the team's DH starts add up to its games
        dh = sum(h["starts"].get("DH", 0) for h in t.hitters.values())
        if dh:
            for h in t.hitters.values():
                if "DH" in h["starts"]:
                    h["starts"]["DH"] *= t.games / dh
        if missing[t.abbr]:
            t.notes.append(f"{missing[t.abbr]} player{'s' if missing[t.abbr] != 1 else ''} with no card yet")
    return list(teams.values())


def _from_cards(year, cards, notes):
    """Teams from the cards alone (no MLB tables)."""
    teams = {}
    div_of = {abbr: d for d, abbrs in DIVISIONS.items() for abbr in abbrs}
    for (kind, mlbam), card in cards.items():
        abbr = card.get("team") or ""
        if not abbr or len(abbr) > 4:
            continue
        if abbr not in teams:
            d = div_of.get(abbr, "")
            teams[abbr] = Team(abbr, year, abbr, d[:2], d)
        t = teams[abbr]
        if kind == "hitter":
            st = {d["pos"]: (d.get("innings") or 0) / 8.7 for d in card.get("defense") or [] if d.get("pos") in POSITIONS}
            if not st:
                st = {"DH": 100.0}
            t.hitters[mlbam] = {"card": card, "starts": st}
        else:
            sp = (card.get("role") == "SP") or (card.get("ip") or 0) > 2
            t.pitchers[mlbam] = {"card": card, "gs": 30 if sp else 0, "relief": 0 if sp else 55,
                                 "sv": 0, "hld": 0}
    notes.append("Playing time estimated from the cards (MLB's season tables weren't available).")
    return list(teams.values())


def season_teams(year, regression, version, tables=None):
    """(teams that can field a side, cards {(kind, mlbam): card}, notes). Cached a few minutes."""
    key = (int(year), regression, version)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS and tables is None:
        return hit[1], hit[2], hit[3]
    cards = {(kind, int(m)): slim(json.loads(text)) for m, kind, text in db.iter_built(year, regression, version)}
    notes = []
    teams = None
    if tables is None and not _fixtures():
        try:
            tables = _mlb_tables(year)
        except Exception as e:                       # MLB down or changed: fall back to the cards
            notes.append(f"MLB's season tables weren't available ({type(e).__name__}).")
            tables = None
    if tables:
        teams = _from_mlb(year, cards, tables, notes)
    if not teams:
        teams = _from_cards(year, cards, notes)
    ready = []
    for t in teams:
        if len(t.hitters) >= 9 and t.pitchers:
            ready.append(t)
        elif t.hitters or t.pitchers:
            notes.append(f"{t.abbr}: not enough cards yet ({len(t.hitters)} hitters, {len(t.pitchers)} pitchers)")
    ready.sort(key=lambda t: (t.league, t.division, t.name))
    _CACHE[key] = (time.time(), ready, cards, notes)
    return ready, cards, notes


def forget(year=None):
    for k in [k for k in _CACHE if year is None or k[0] == int(year)]:
        del _CACHE[k]
