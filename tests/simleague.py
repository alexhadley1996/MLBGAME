"""A small made-up league for sim tests, built from the fixture cards."""
import copy

from showdown import fixtures
from showdown.baseline import build_baseline
from showdown.engine import build_hitter_card, build_pitcher_card
from showdown import sims

POS = ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"]


def template_cards():
    league, hitters, pitchers = fixtures.load(2026)
    B = build_baseline(league)
    return [build_hitter_card(h, B) for h in hitters], build_pitcher_card(pitchers[0], B)


def team_cards(abbr, base, hitters, pitcher, year=2026):
    """{(kind, mlbam): card} for one team: 13 hitters and 12 pitchers."""
    out = {}
    for i, pos in enumerate(POS + ["DH", "C", "SS", "CF", "1B"]):
        c = copy.deepcopy(hitters[i % len(hitters)])
        c.update(name=f"{abbr} Hitter{i}", team=abbr, year=year, onbase=c["onbase"] - (i % 3))
        c["defense"] = [] if pos == "DH" else [{"pos": pos, "innings": 1250 if i < 9 else 250, "range": 0,
                                                "arm": 0, "turn": 0, "framing": 0, "run_game": 0}]
        out[("hitter", base + i)] = c
    for i in range(12):
        c = copy.deepcopy(pitcher)
        sp = i < 5
        c.update(name=f"{abbr} Pitcher{i}", team=abbr, year=year, role="SP" if sp else "RP",
                 ip=6 if sp else 1, control=c["control"] - (i % 2))
        out[("pitcher", base + 50 + i)] = c
    return out


def make_teams(n=4, year=2026):
    hitters, pitcher = template_cards()
    divs = ["AL East", "AL West", "NL East", "NL West"]
    teams, cards = [], {}
    for k in range(n):
        abbr = f"T{k}"
        tc = team_cards(abbr, 1000 * (k + 1), hitters, pitcher, year)
        cards.update(tc)
        d = divs[k % len(divs)]
        t = sims.Team(abbr, year, f"Team {k}", d[:2], d, games=162)
        for (kind, m), c in tc.items():
            if kind == "hitter":
                pos = c["defense"][0]["pos"] if c["defense"] else "DH"
                t.hitters[m] = {"card": c, "starts": {pos: 140 if c["defense"] and c["defense"][0]["innings"] > 1000 or pos == "DH" else 22}}
            else:
                sp = c["role"] == "SP"
                t.pitchers[m] = {"card": c, "gs": 32 if sp else 0, "relief": 0 if sp else 60,
                                 "sv": 30 if m % 100 == 61 else 0, "hld": 15 if m % 100 in (59, 60) else 0}
        teams.append(t)
    return teams, cards
