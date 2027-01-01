"""Cards wear their club's colors and name from the card's season."""
import re

from webapp.cardface import (CARD_COLOR_ERAS, CARD_COLORS, TEAMS, card_colors, team_info, card_face,
                             _contrast)


def look(abbr, year=None):
    t = team_info(abbr, year)
    return t["name"], card_colors(t, year)


def test_astros_1986_and_2019_look_different():
    name86, c86 = look("HOU", 1986)
    name19, c19 = look("HOU", 2019)
    assert (c86["namebar"], c86["strip"], c86["chart"]) != (c19["namebar"], c19["strip"], c19["chart"])
    assert (c19["namebar"], c19["strip"], c19["chart"]) == CARD_COLORS["HOU"]      # 2013 on: today's colors
    assert look("HOU", 1963)[0] == "Houston Colt .45s"
    assert look("HOU", 1996)[1]["namebar"] != look("HOU", 2005)[1]["namebar"]     # navy/gold vs brick red


def test_old_identities():
    assert look("CAL", 1986)[0] == "California Angels"
    assert look("ANA", 2000)[0] == "Anaheim Angels"
    assert look("LAA", 2023)[0] == "Los Angeles Angels"
    assert look("MON", 1994)[0] == "Montreal Expos"
    assert look("WSH", 1994)[0] == "Montreal Expos"          # same club, whatever code the data uses
    assert look("FLA", 1997)[0] == "Florida Marlins"
    assert look("TB", 2004)[0] == "Tampa Bay Devil Rays"
    assert look("TB", 2004)[1]["namebar"] != look("TB", 2019)[1]["namebar"]
    assert look("CLE", 2016)[0] == "Cleveland Indians" and look("CLE", 2024)[0] == "Cleveland Guardians"


def test_codes_that_meant_other_clubs():
    assert team_info("MIL", 1957)["id"] == TEAMS["ATL"]["id"] and look("MIL", 1957)[0] == "Milwaukee Braves"
    assert team_info("MIL", 1982)["id"] == TEAMS["MIL"]["id"]
    assert look("SEA", 1969)[0] == "Seattle Pilots" and team_info("SEA", 1969)["id"] == TEAMS["MIL"]["id"]
    assert team_info("WSH", 1955)["id"] == TEAMS["MIN"]["id"]
    assert team_info("WSH", 1965)["id"] == TEAMS["TEX"]["id"]


def test_no_season_means_todays_look():
    for abbr, cols in CARD_COLORS.items():
        c = card_colors(team_info(abbr))
        assert (c["namebar"], c["strip"], c["chart"]) == cols


def test_era_table_is_tidy():
    hexcolor = re.compile(r"^#[0-9A-Fa-f]{6}$")
    seen = {}
    for team, start, end, name, namebar, strip, chart in CARD_COLOR_ERAS:
        assert team in CARD_COLORS and name
        assert start <= (end or 9999)
        assert all(hexcolor.match(c) for c in (namebar, strip, chart))
        assert _contrast(namebar, "#FFFFFF") >= 3, f"{team} {start}: name bar too light for white lettering"
        for s2, e2 in seen.get(team, []):                      # eras of one club never overlap
            assert (end or 9999) < s2 or start > (e2 or 9999), f"{team} {start}-{end} overlaps {s2}-{e2}"
        seen.setdefault(team, []).append((start, end))


def test_card_face_uses_the_cards_season():
    card = {"kind": "hitter", "name": "Test Player", "team": "HOU", "year": 1986, "onbase": 10,
            "chart": {"SO": 20, "BB": 10, "1B": 20, "2B": 5, "3B": 1, "HR": 4, "GB out": 20, "PU out": 5,
                      "LD out": 5, "FB out (shallow)": 5, "FB out (medium)": 3, "FB out (deep)": 2},
            "mods": {}, "defense": [], "icons": []}
    face = card_face(card)
    assert face["colors"]["namebar"] == look("HOU", 1986)[1]["namebar"]
    assert face["team"]["name"] == "Houston Astros"
    face19 = card_face(dict(card, year=2019))
    assert face19["colors"]["namebar"] == CARD_COLORS["HOU"][0]
