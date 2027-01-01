"""Gameplay card-face data for the Split + Flat Name layout."""
from __future__ import annotations

import os
from functools import lru_cache

from showdown import config as C
from showdown.chart import ranges, tier_range, _num
from showdown.sources.http import get

# Official MLB club IDs, darker banner primaries, and secondary accents.
# `primary` tints the medallion stroke and bottom-panel border.
TEAMS = {
    "ARI": {"id": 109, "name": "Arizona Diamondbacks", "primary": "#A71930", "banner": "#A71930", "accent": "#E3D4AD"},
    "AZ": {"id": 109, "name": "Arizona Diamondbacks", "primary": "#A71930", "banner": "#A71930", "accent": "#E3D4AD"},
    "ATL": {"id": 144, "name": "Atlanta Braves", "primary": "#CE1141", "banner": "#13274F", "accent": "#CE1141"},
    "BAL": {"id": 110, "name": "Baltimore Orioles", "primary": "#DF4601", "banner": "#141416", "accent": "#DF4601"},
    "BOS": {"id": 111, "name": "Boston Red Sox", "primary": "#BD3039", "banner": "#0C2340", "accent": "#BD3039"},
    "CHC": {"id": 112, "name": "Chicago Cubs", "primary": "#CC3433", "banner": "#0E3386", "accent": "#CC3433"},
    "CWS": {"id": 145, "name": "Chicago White Sox", "primary": "#C4CED4", "banner": "#27251F", "accent": "#C4CED4"},
    "CHW": {"id": 145, "name": "Chicago White Sox", "primary": "#C4CED4", "banner": "#27251F", "accent": "#C4CED4"},
    "CIN": {"id": 113, "name": "Cincinnati Reds", "primary": "#C6011F", "banner": "#C6011F", "accent": "#000000"},
    "CLE": {"id": 114, "name": "Cleveland Guardians", "primary": "#E31937", "banner": "#0C2340", "accent": "#E31937"},
    "COL": {"id": 115, "name": "Colorado Rockies", "primary": "#C4CED4", "banner": "#33006F", "accent": "#C4CED4"},
    "DET": {"id": 116, "name": "Detroit Tigers", "primary": "#FA4616", "banner": "#0C2340", "accent": "#FA4616"},
    "HOU": {"id": 117, "name": "Houston Astros", "primary": "#EB6E1F", "banner": "#002D62", "accent": "#EB6E1F"},
    "KC": {"id": 118, "name": "Kansas City Royals", "primary": "#BD9B60", "banner": "#004687", "accent": "#BD9B60"},
    "KCR": {"id": 118, "name": "Kansas City Royals", "primary": "#BD9B60", "banner": "#004687", "accent": "#BD9B60"},
    "LAA": {"id": 108, "name": "Los Angeles Angels", "primary": "#BA0021", "banner": "#BA0021", "accent": "#003263"},
    "ANA": {"id": 108, "name": "Los Angeles Angels", "primary": "#BA0021", "banner": "#BA0021", "accent": "#003263"},
    "CAL": {"id": 108, "name": "California Angels", "primary": "#BA0021", "banner": "#BA0021", "accent": "#003263"},
    "LAD": {"id": 119, "name": "Los Angeles Dodgers", "primary": "#EF3E42", "banner": "#002F6C", "accent": "#EF3E42"},
    "LA": {"id": 119, "name": "Los Angeles Dodgers", "primary": "#EF3E42", "banner": "#002F6C", "accent": "#EF3E42"},
    "MIA": {"id": 146, "name": "Miami Marlins", "primary": "#00A3E0", "banner": "#111318", "accent": "#00A3E0"},
    "FLA": {"id": 146, "name": "Florida Marlins", "primary": "#00A3E0", "banner": "#111318", "accent": "#00A3E0"},
    "MIL": {"id": 158, "name": "Milwaukee Brewers", "primary": "#FFC52F", "banner": "#12284B", "accent": "#FFC52F"},
    "MIN": {"id": 142, "name": "Minnesota Twins", "primary": "#D31145", "banner": "#002B5C", "accent": "#D31145"},
    "NYM": {"id": 121, "name": "New York Mets", "primary": "#FF5910", "banner": "#002D72", "accent": "#FF5910"},
    "NYY": {"id": 147, "name": "New York Yankees", "primary": "#C4CED4", "banner": "#0C2340", "accent": "#C4CED4"},
    "ATH": {"id": 133, "name": "Athletics", "primary": "#EFB21E", "banner": "#003831", "accent": "#EFB21E"},
    "OAK": {"id": 133, "name": "Oakland Athletics", "primary": "#EFB21E", "banner": "#003831", "accent": "#EFB21E"},
    "PHI": {"id": 143, "name": "Philadelphia Phillies", "primary": "#E81828", "banner": "#E81828", "accent": "#002D72"},
    "PIT": {"id": 134, "name": "Pittsburgh Pirates", "primary": "#FDB827", "banner": "#27251F", "accent": "#FDB827"},
    "SD": {"id": 135, "name": "San Diego Padres", "primary": "#FFC425", "banner": "#2F241D", "accent": "#FFC425"},
    "SDP": {"id": 135, "name": "San Diego Padres", "primary": "#FFC425", "banner": "#2F241D", "accent": "#FFC425"},
    "SF": {"id": 137, "name": "San Francisco Giants", "primary": "#FD5A1E", "banner": "#27251F", "accent": "#FD5A1E"},
    "SFG": {"id": 137, "name": "San Francisco Giants", "primary": "#FD5A1E", "banner": "#27251F", "accent": "#FD5A1E"},
    "SEA": {"id": 136, "name": "Seattle Mariners", "primary": "#005C5C", "banner": "#0C2C56", "accent": "#005C5C"},
    "STL": {"id": 138, "name": "St. Louis Cardinals", "primary": "#C41E3A", "banner": "#C41E3A", "accent": "#0C2340"},
    "TB": {"id": 139, "name": "Tampa Bay Rays", "primary": "#8FBCE6", "banner": "#092C5C", "accent": "#8FBCE6"},
    "TBR": {"id": 139, "name": "Tampa Bay Rays", "primary": "#8FBCE6", "banner": "#092C5C", "accent": "#8FBCE6"},
    "TBD": {"id": 139, "name": "Tampa Bay Devil Rays", "primary": "#8FBCE6", "banner": "#092C5C", "accent": "#8FBCE6"},
    "TEX": {"id": 140, "name": "Texas Rangers", "primary": "#C0111F", "banner": "#003278", "accent": "#C0111F"},
    "TOR": {"id": 141, "name": "Toronto Blue Jays", "primary": "#134A8E", "banner": "#134A8E", "accent": "#E8291C"},
    "WSH": {"id": 120, "name": "Washington Nationals", "primary": "#AB0003", "banner": "#AB0003", "accent": "#14225A"},
    "WSN": {"id": 120, "name": "Washington Nationals", "primary": "#AB0003", "banner": "#AB0003", "accent": "#14225A"},
    "WAS": {"id": 120, "name": "Washington Nationals", "primary": "#AB0003", "banner": "#AB0003", "accent": "#14225A"},
    # Old identities. Their era colors come from CARD_COLOR_ERAS; these are for when no season is known.
    "MON": {"id": 120, "name": "Montreal Expos", "primary": "#E4002B", "banner": "#003DA5", "accent": "#E4002B"},
    "SEP": {"id": 158, "name": "Seattle Pilots", "primary": "#FFC72C", "banner": "#003087", "accent": "#FFC72C"},
    "MLN": {"id": 144, "name": "Milwaukee Braves", "primary": "#CE1141", "banner": "#13274F", "accent": "#CE1141"},
    "BSN": {"id": 144, "name": "Boston Braves", "primary": "#CE1141", "banner": "#13274F", "accent": "#CE1141"},
    "BRO": {"id": 119, "name": "Brooklyn Dodgers", "primary": "#EF3E42", "banner": "#005A9C", "accent": "#EF3E42"},
    "NYG": {"id": 137, "name": "New York Giants", "primary": "#FD5A1E", "banner": "#27251F", "accent": "#FD5A1E"},
    "SLB": {"id": 110, "name": "St. Louis Browns", "primary": "#F26722", "banner": "#4A2C1E", "accent": "#F26722"},
    "PHA": {"id": 133, "name": "Philadelphia Athletics", "primary": "#C4CED4", "banner": "#0C2C6B", "accent": "#C4CED4"},
    "KCA": {"id": 133, "name": "Kansas City Athletics", "primary": "#EFB21E", "banner": "#003831", "accent": "#EFB21E"},
    "WS1": {"id": 142, "name": "Washington Senators", "primary": "#C8102E", "banner": "#13294B", "accent": "#C8102E"},
    "WSA": {"id": 140, "name": "Washington Senators", "primary": "#C8102E", "banner": "#13294B", "accent": "#C8102E"},
    "WS2": {"id": 140, "name": "Washington Senators", "primary": "#C8102E", "banner": "#13294B", "accent": "#C8102E"},
}

# Codes that meant a different club in some seasons (the franchise moved, and
# another club later took the code).
def _season_code(key, year):
    if year:
        if key == "MIL" and 1953 <= year <= 1965:
            return "MLN"                         # Milwaukee Braves, not the Brewers
        if key in ("WSH", "WAS", "WSN") and year <= 1960:
            return "WS1"                         # first Senators (became the Twins)
        if key in ("WSH", "WAS", "WSN") and 1961 <= year <= 1971:
            return "WSA"                         # second Senators (became the Rangers)
        if key == "SEA" and year == 1969:
            return "SEP"                         # Seattle Pilots (became the Brewers)
        if key in ("KC", "KCR") and 1955 <= year <= 1967:
            return "KCA"                         # Kansas City Athletics
    return key

FALLBACK_TEAM = {
    "id": None, "name": "Unknown club", "primary": "#334155",
    "banner": "#141416", "accent": "#94A3B8",
}

LABELS = {
    "SO": "K", "PU out": "PU", "LD out": "LD", "FB out (shallow)": "FB",
    "GB out": "GB", "FB out (medium)": "FBm", "FB out (deep)": "FBd", "GB*": "GB*", "LD*": "LD*",
    "FB*": "FB*", "3-2": "3-2", "E": "E", "BB": "BB", "HBP": "HBP",
    "1B": "1B", "2B": "2B", "3B": "3B", "HR": "HR",
}
OUTS = {"SO", "PU out", "LD out", "FB out (shallow)", "FB out (medium)", "GB out"}
TOSS = {"GB*", "LD*", "FB*", "3-2", "FB out (deep)"}   # a deep fly can still leave the park

TRAIT_FULL = {
    "CMD": "COMMAND", "WILD": "WILD", "CON": "CONTACT", "WHF": "WHIFF",
    "SLG": "SLUGGER", "SLAP": "SLAP", "FB": "FLYBALL", "GB": "GROUNDBALL",
}
TRAIT_FAMILY = {
    "CMD": "command", "WILD": "command", "CON": "approach", "WHF": "approach",
    "SLG": "power", "SLAP": "power", "FB": "power", "GB": "power",
}
ICON_NAMES = {
    "S": "Silver Slugger", "AS": "All-Star", "CY": "Cy Young", "K": "Top 2 in strikeouts",
    "G": "Gold Glove", "MVP": "MVP", "SB": "Top 2 in stolen bases", "20": "20+ wins",
    "RY": "Rookie of the Year", "300": "300", "CL": "Clutch", "ACE": "Ace",
}
AWARD_ICONS = (
    ("Most Valuable Player", "MVP"),
    ("Cy Young", "CY"),
    ("Rookie of the Year", "RY"),
    ("Silver Slugger", "S"),
    ("Gold Glove", "G"),
    ("All-Star", "AS"),
)
FIELD_ORDER = ["LF", "LC", "CF", "RC", "RF"]
POS_TOKEN = {"C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "RP", "P"}

# 3-Tone Yellow, matching the approved studio palette.
TONE = {"out": "#111111", "toss": "#BFBFBF", "reach": "#FFFFFF"}
CREAM = "#FBF6EA"
INK = "#111827"


# Card colors, top to bottom: name bar, position/traits strip, chart section.
# Edit freely: any hex color works. Strip text turns black or white by itself,
# whichever reads better. Historical clubs use their franchise's row.
CARD_COLORS = {
    #        name bar   strip      chart
    "ARI": ("#A71930", "#E3D4AD", "#A71930"),   # Diamondbacks: Sedona red / sand
    "ATL": ("#152B56", "#CE1141", "#152B56"),   # Braves: navy / red
    "BAL": ("#DF4601", "#141416", "#DF4601"),   # Orioles: orange / black / orange (flipped)
    "BOS": ("#BD3039", "#0C2340", "#BD3039"),   # Red Sox: red / navy / red (flipped)
    "CHC": ("#0E3386", "#CC3433", "#0E3386"),   # Cubs: blue / red
    "CWS": ("#27251F", "#C4CED4", "#3D3B36"),   # White Sox: black / silver / charcoal
    "CIN": ("#C6011F", "#000000", "#C6011F"),   # Reds: red / black / red (flipped)
    "CLE": ("#112D4B", "#E31937", "#112D4B"),   # Guardians: navy / red
    "COL": ("#33006F", "#C4CED4", "#33006F"),   # Rockies: purple / silver
    "DET": ("#12294C", "#FA4616", "#12294C"),   # Tigers: navy / orange
    "HOU": ("#EB6E1F", "#002D62", "#EB6E1F"),   # Astros: orange / navy / orange (flipped)
    "KC":  ("#004687", "#BD9B60", "#004687"),   # Royals: royal blue / gold
    "LAA": ("#BA0021", "#003263", "#BA0021"),   # Angels: red / navy / red (flipped)
    "LAD": ("#002F6C", "#EF3E42", "#002F6C"),   # Dodgers: blue / red
    "MIA": ("#111318", "#00A3E0", "#3D3B36"),   # Marlins: black / Miami blue / charcoal
    "MIL": ("#12284B", "#FFC52F", "#12284B"),   # Brewers: navy (original) / gold
    "MIN": ("#0F3157", "#D31145", "#0F3157"),   # Twins: navy / red
    "NYM": ("#002D72", "#FF5910", "#002D72"),   # Mets: blue / orange
    "NYY": ("#0C2340", "#C4CED4", "#0C2340"),   # Yankees: navy (original) / silver
    "ATH": ("#003831", "#EFB21E", "#003831"),   # Athletics: green / gold
    "PHI": ("#E81828", "#002D72", "#E81828"),   # Phillies: red / blue / red (flipped)
    "PIT": ("#27251F", "#FDB827", "#3D3B36"),   # Pirates: black / gold / charcoal
    "SD":  ("#2F241D", "#FFC425", "#3D3B36"),   # Padres: brown / gold / charcoal
    "SF":  ("#27251F", "#FD5A1E", "#3D3B36"),   # Giants: black / orange / charcoal
    "SEA": ("#123057", "#005C5C", "#123057"),   # Mariners: navy / teal
    "STL": ("#C41E3A", "#FEDB00", "#C41E3A"),   # Cardinals: red / yellow / red
    "TB":  ("#112F5A", "#8FBCE6", "#112F5A"),   # Rays: navy / Columbia blue
    "TEX": ("#003278", "#C0111F", "#003278"),   # Rangers: blue / red
    "TOR": ("#134A8E", "#E8291C", "#134A8E"),   # Blue Jays: blue / red
    "WSH": ("#172769", "#AB0003", "#172769"),   # Nationals: navy / red
}
_CARD_COLORS_BY_ID = {}


# Team looks by era, so a card wears its club's colors from that season.
# Each row: team (its CARD_COLORS key), first season, last season, the team's
# name then, and the card colors: name bar, strip, chart. A season no row
# covers uses the team's CARD_COLORS row and today's name. Edit freely; keep
# name bars dark enough for white lettering (a test checks).
CARD_COLOR_ERAS = [
    # team   from  to    team name then                    name bar   strip      chart
    ("ARI", 1998, 2006, "Arizona Diamondbacks",          "#5F259F", "#00A3AD", "#5F259F"),  # purple / teal
    ("ATH", 1901, 1954, "Philadelphia Athletics",        "#0C2C6B", "#E8E8E8", "#0C2C6B"),  # blue / white
    ("ATH", 1955, 1962, "Kansas City Athletics",         "#13294B", "#C8102E", "#13294B"),  # navy / red
    ("ATH", 1963, 1967, "Kansas City Athletics",         "#003831", "#EFB21E", "#003831"),  # Finley's green / gold
    ("ATH", 1968, 2024, "Oakland Athletics",             "#003831", "#EFB21E", "#003831"),  # green / gold
    ("ATL", 1901, 1952, "Boston Braves",                 "#13274F", "#CE1141", "#13274F"),  # navy / red
    ("ATL", 1953, 1965, "Milwaukee Braves",              "#13274F", "#CE1141", "#13274F"),  # navy / red
    ("ATL", 1972, 1986, "Atlanta Braves",                "#0047BB", "#CE1141", "#0047BB"),  # royal blue / red
    ("BAL", 1902, 1953, "St. Louis Browns",              "#4A2C1E", "#F26722", "#4A2C1E"),  # brown / orange
    ("CLE", 1915, 2021, "Cleveland Indians",             "#112D4B", "#E31937", "#112D4B"),  # navy / red
    ("CWS", 1901, 1970, "Chicago White Sox",             "#13294B", "#C8102E", "#13294B"),  # navy / red
    ("CWS", 1971, 1975, "Chicago White Sox",             "#C8102E", "#13294B", "#C8102E"),  # red pinstripe years
    ("CWS", 1976, 1990, "Chicago White Sox",             "#13294B", "#C8102E", "#13294B"),  # navy / red
    ("HOU", 1962, 1964, "Houston Colt .45s",             "#0C2340", "#F26722", "#0C2340"),  # navy / orange
    ("HOU", 1965, 1974, "Houston Astros",                "#0C2340", "#F26722", "#0C2340"),  # Astrodome navy / orange
    ("HOU", 1975, 1993, "Houston Astros",                "#C2501A", "#FDB827", "#C2501A"),  # rainbow orange / gold
    ("HOU", 1994, 1999, "Houston Astros",                "#0C2340", "#BFA15F", "#0C2340"),  # navy / metallic gold
    ("HOU", 2000, 2012, "Houston Astros",                "#9A3324", "#D9C8A3", "#3D3B36"),  # brick red / sand / black
    ("LAA", 1961, 1964, "Los Angeles Angels",            "#13274F", "#BA0021", "#13274F"),  # navy / red
    ("LAA", 1965, 1996, "California Angels",             "#0C2340", "#BA0021", "#0C2340"),  # navy / red
    ("LAA", 1997, 2001, "Anaheim Angels",                "#1B365D", "#8DAFDC", "#1B365D"),  # navy / periwinkle
    ("LAA", 2002, 2004, "Anaheim Angels",                "#BA0021", "#003263", "#BA0021"),  # red / navy
    ("LAA", 2005, 2015, "Los Angeles Angels of Anaheim", "#BA0021", "#003263", "#BA0021"),  # red / navy
    ("LAD", 1901, 1957, "Brooklyn Dodgers",              "#005A9C", "#EF3E42", "#005A9C"),  # blue / red
    ("MIA", 1993, 2011, "Florida Marlins",               "#1A1A1A", "#00A6A6", "#00797A"),  # black / teal
    ("MIA", 2012, 2018, "Miami Marlins",                 "#1A1A1A", "#F26522", "#3D3B36"),  # black / orange
    ("MIL", 1969, 1969, "Seattle Pilots",                "#003087", "#FFC72C", "#003087"),  # royal blue / gold
    ("MIL", 1970, 1993, "Milwaukee Brewers",             "#0046AD", "#FFC52F", "#0046AD"),  # royal blue / gold (ball-and-glove)
    ("MIL", 1994, 1999, "Milwaukee Brewers",             "#0A2351", "#1F6F4A", "#0A2351"),  # navy / green
    ("MIL", 2000, 2019, "Milwaukee Brewers",             "#12284B", "#B6922E", "#12284B"),  # navy / metallic gold
    ("MIN", 1901, 1960, "Washington Senators",           "#13294B", "#C8102E", "#13294B"),  # navy / red
    ("NYY", 1903, 1912, "New York Highlanders",          "#0C2340", "#C4CED4", "#0C2340"),  # navy / silver
    ("PHI", 1970, 1991, "Philadelphia Phillies",         "#6F263D", "#8DB9CA", "#6F263D"),  # maroon / powder blue
    ("PIT", 1901, 1947, "Pittsburgh Pirates",            "#13294B", "#C8102E", "#13294B"),  # navy / red, before black and gold
    ("SD",  1969, 1984, "San Diego Padres",              "#4F3321", "#FFC425", "#4F3321"),  # brown / gold
    ("SD",  1985, 1990, "San Diego Padres",              "#3E2312", "#F26722", "#3E2312"),  # brown / orange
    ("SD",  1991, 2003, "San Diego Padres",              "#002D62", "#F26722", "#002D62"),  # navy / orange
    ("SD",  2004, 2011, "San Diego Padres",              "#002D62", "#C9B183", "#002D62"),  # navy / sand
    ("SD",  2012, 2019, "San Diego Padres",              "#0C2340", "#D6D6D6", "#0C2340"),  # navy / white
    ("SEA", 1977, 1992, "Seattle Mariners",              "#0033A0", "#FFC72C", "#0033A0"),  # royal blue / gold
    ("SF",  1901, 1957, "New York Giants",               "#27251F", "#FD5A1E", "#3D3B36"),  # black / orange
    ("TB",  1998, 2000, "Tampa Bay Devil Rays",          "#3F2A7A", "#00A3AD", "#3F2A7A"),  # purple / teal
    ("TB",  2001, 2007, "Tampa Bay Devil Rays",          "#1A1A1A", "#2E8540", "#1F4D36"),  # black / green
    ("TEX", 1961, 1971, "Washington Senators",           "#13294B", "#C8102E", "#13294B"),  # navy / red
    ("TOR", 1977, 1996, "Toronto Blue Jays",             "#134A8E", "#9BC4E2", "#134A8E"),  # royal / powder blue
    ("TOR", 1997, 2003, "Toronto Blue Jays",             "#0E2C5E", "#C6011F", "#0E2C5E"),  # navy / red
    ("TOR", 2004, 2011, "Toronto Blue Jays",             "#1A1A1A", "#A5ACAF", "#1B3F7A"),  # black / silver / blue
    ("WSH", 1969, 2004, "Montreal Expos",                "#003DA5", "#E4002B", "#003DA5"),  # royal blue / red
    ("WSH", 2005, 2010, "Washington Nationals",          "#AB0003", "#C9A464", "#AB0003"),  # red / gold
]
_ERAS_BY_ID = {}


def _era(team_id, year):
    """The era row covering a club's season, or None."""
    if not team_id or not year:
        return None
    if not _ERAS_BY_ID:
        for row in CARD_COLOR_ERAS:
            tid = TEAMS.get(row[0], {}).get("id")
            if tid:
                _ERAS_BY_ID.setdefault(tid, []).append(row)
    try:
        year = int(year)
    except (TypeError, ValueError):
        return None
    for row in _ERAS_BY_ID.get(team_id, []):
        if row[1] <= year <= (row[2] or 9999):
            return row
    return None


def _luminance(h):
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def card_colors(team, year=None):
    """{"namebar", "strip", "chart", "strip_light"} for a team in a season: its era row,
    else its CARD_COLORS row, else worked out from the team's own colors."""
    if not _CARD_COLORS_BY_ID:
        for ab, cols in CARD_COLORS.items():
            if ab in TEAMS:
                _CARD_COLORS_BY_ID[TEAMS[ab]["id"]] = cols
    era = _era(team.get("id"), year)
    cols = era[4:7] if era else _CARD_COLORS_BY_ID.get(team.get("id"))
    if not cols:                         # unknown team: darkest color / lightest color
        found = sorted({(team.get(k) or "#1F2937").upper() for k in ("primary", "banner", "accent")}, key=_luminance)
        cols = (found[0], found[-1], found[0])
    namebar, strip, chart = cols
    return {"namebar": namebar, "strip": strip, "chart": chart,
            "strip_light": _contrast(strip, "#111827") > _contrast(strip, "#FFFFFF")}


def chart_color(team, year=None):
    return card_colors(team, year)["chart"]


def strip_color(team, year=None):
    return card_colors(team, year)["strip"]


def team_info(abbr, year=None):
    """A club by its code. With a season: the club as it was then (name and trim colors)."""
    key = (abbr or "").strip().upper()
    try:
        year = int(year) if year else None
    except (TypeError, ValueError):
        year = None
    key = _season_code(key, year)
    info = TEAMS.get(key, {**FALLBACK_TEAM, "name": key or FALLBACK_TEAM["name"]})
    era = _era(info.get("id"), year)
    if era:
        name, namebar, strip = era[3], era[4], era[5]
        info = {**info, "name": name, "banner": namebar, "primary": strip, "accent": strip}
    return info


def logo_url(team, year=None, code=""):
    """The corner logo for a club's season, served by this site (see logos.py)."""
    from .logos import url
    return url(team.get("id"), year, code)


def photo_urls(mlbam, year=None, kind=None, stamp=None, team=None):
    """Card photos are served through /photo so auto lookup and custom picks match."""
    if not mlbam or not year or not kind:
        return "", ""
    from .photos import photo_src
    return photo_src(mlbam, year, kind, stamp, team), ""


def fmt_rating(n):
    n = 0 if n is None else int(n)
    return f"+{n}" if n >= 0 else f"\u2212{abs(n)}"


def _mod(tier):
    return tier["mult"] if "mult" in tier else {"add": tier["add"]}


def _range_text(chart, key, mod):
    r = tier_range(chart, key, mod)
    if r is None:
        return "NONE"
    a, b = r
    return _num(a) if a == b else f"{_num(a)}\u2013{_num(b)}"


def chart_cells(card):
    cells = []
    for label, result, _n, lo, hi in ranges(card["chart"]):
        role = "out" if result in OUTS else "toss" if result in TOSS else "reach"
        rng = _num(lo) if lo == hi else f"{_num(lo)}\u2013{_num(hi)}"
        cells.append({
            "label": LABELS.get(result, result),
            "range": rng,
            "role": role,
            "hr": result == "HR",
            "key": result,
        })
    return cells


def chart_rows(card):
    """Strict 01–00 order. Hitters stay ≤6 columns; pitchers use 2 compact rows
    (3 rows like hitters once the chart has 15+ results: pitcher cards have no spray row)."""
    cells = chart_cells(card)
    n = len(cells)
    if card["kind"] == "pitcher" and n <= 14:
        first = min(7, (n + 1) // 2)
        sizes = [first, n - first]
    elif card["kind"] == "pitcher":
        third = n // 3
        sizes = [n - 2 * third - (n - 3 * third) // 2, third + (n - 3 * third) // 2, third]
    elif n >= 16:
        sizes = [6, 5, n - 11]
    elif n == 15:
        sizes = [5, 5, 5]
    elif n == 14:
        sizes = [5, 5, 4]
    else:
        sizes = [min(6, n)]
    rows, i = [], 0
    for s in sizes:
        if s > 0:
            rows.append(cells[i:i + s])
        i += s
    if i < n:
        rows.append(cells[i:])
    return rows


def tier_lookups(card):
    chart = card["chart"]
    if card["kind"] == "hitter":
        groups = [("BB", "BB", C.COMMAND_TIERS), ("HR", "HR", C.GBFB_TIERS)]
    else:
        groups = [("K", "SO", C.APPROACH_TIERS), ("HR", "HR", C.POWER_TIERS)]
    rows = []
    for tag, key, tiers in groups:
        entries = []
        for name, t in tiers.items():
            if "abbr" not in t:
                continue
            entries.append({
                "code": t["abbr"],
                "range": _range_text(chart, key, _mod(t)),
                "family": TRAIT_FAMILY[t["abbr"]],
            })
        if entries:
            rows.append({"tag": tag, "entries": entries})
    return rows


def _traits(card):
    names = ((card.get("approach"), card.get("power")) if card["kind"] == "hitter"
             else (card.get("command"), card.get("gbfb")))
    out = []
    for name in names:
        code = C.TRAIT_TAGS.get(name or "", "")
        if code:
            out.append({"code": code, "name": TRAIT_FULL[code], "family": TRAIT_FAMILY[code]})
    return out


def _attr_item(text, group):
    return {"text": text, "pos": text in POS_TOKEN, "group": group}


def _attr_tokens(card):
    """Rating-line tokens tagged as defense, baserunning, handedness, or year."""
    items = []
    if card["kind"] == "hitter":
        defense = card.get("defense") or []
        if not defense:
            items.append(_attr_item("DH", "def"))
        for d in defense:
            items.append(_attr_item(d["pos"], "def"))
            if "framing" in d:
                items += [_attr_item(f"FRM {fmt_rating(d.get('framing'))}", "def"),
                          _attr_item(f"ARM {fmt_rating(d.get('run_game'))}", "def")]
            if "range" in d:
                items.append(_attr_item(f"RNG {fmt_rating(d.get('range'))}", "def"))
            if "turn" in d:
                items.append(_attr_item(f"TRN {fmt_rating(d.get('turn'))}", "def"))
            if "arm" in d:
                items.append(_attr_item(f"ARM {fmt_rating(d.get('arm'))}", "def"))
        items += [_attr_item(f"STL {fmt_rating(card.get('steal'))}", "run"),
                  _attr_item(f"RUN {fmt_rating(card.get('running'))}", "run")]
        if card.get("green_light"):
            items.append(_attr_item("GREEN LIGHT", "run"))
        if card.get("bats"):
            items.append(_attr_item(card.get("bats"), "bat"))
    else:
        items.append(_attr_item(card.get("role") or "P", "pit"))
        if card.get("ip") is not None:
            items.append(_attr_item(f"{card['ip']} IP", "pit"))
        items.append(_attr_item(f"HLD {fmt_rating(card.get('hold'))}", "pit"))
        if card.get("throws"):
            items.append(_attr_item(card.get("throws"), "bat"))
    year = card.get("year")
    if year:
        items.append(_attr_item(f"'{str(year)[-2:]}", "year"))
    return [it for it in items if it["text"]]


def attr_groups(card):
    groups = []
    for item in _attr_tokens(card):
        if not groups or groups[-1]["id"] != item["group"]:
            groups.append({"id": item["group"], "items": [item]})
        else:
            groups[-1]["items"].append(item)
    return groups


def spray_fields(card):
    zones = card.get("spray") or []
    ordered = list(reversed(zones)) if card.get("bats") == "L" else list(zones)
    out = []
    for i, field in enumerate(FIELD_ORDER):
        if i < len(ordered):
            _z, lo, hi = ordered[i]
            rng = str(lo) if lo == hi else f"{lo}\u2013{hi}"
        else:
            rng = ""
        out.append({"field": field, "range": rng})
    return out


def name_size(name, width=320):
    avail = width - 16 - 16
    per = (0.58 + 0.14) * 1.12
    return max(9, min(13, int((avail - 2) / (max(len(name), 1) * per))))


def _award_icon(name):
    if "Minor League" in name or "MiLB" in name or "Futures" in name:
        return None
    if "All-Star" in name and "Game" not in name:
        return "AS"
    for needle, icon in AWARD_ICONS:
        if needle in name:
            return icon
    return None


@lru_cache(maxsize=256)
def season_icons(mlbam, year):
    """Gold-coin award codes for this player-season. Empty on fixture/offline builds."""
    if not mlbam or os.environ.get("DATA_MODE") == "fixtures":
        return ()
    try:
        data = get(f"https://statsapi.mlb.com/api/v1/people/{int(mlbam)}?hydrate=awards",
                   as_json=True)
        awards = (data.get("people") or [{}])[0].get("awards") or []
    except Exception:
        return ()
    found = []
    for a in awards:
        if str(a.get("season")) != str(year):
            continue
        icon = _award_icon(a.get("name") or "")
        if icon and icon not in found:
            found.append(icon)
    return tuple(found[:4])


def _logos(card):
    """Logo for each team he played for that season (most time first, at most two)."""
    abbrs = [a for a in (card.get("teams") or []) if a][:2] or [card.get("team") or ""]
    out = []
    for a in abbrs:
        t = team_info(a, card.get("year"))
        out.append({"abbr": (a or "MLB")[:3], "url": logo_url(t, card.get("year"), a), "name": t.get("name", a)})
    return out


def card_face(card, mlbam=None):
    team = team_info(card.get("team"), card.get("year"))
    name = (card.get("name") or "").upper()
    year, kind = card.get("year"), card.get("kind")
    stamp, focus = None, "auto"
    framing = {"mode": "auto", "focus_x": 50.0, "focus_y": 18.0, "zoom": 1.0}
    photo_style = ""
    if mlbam and year and kind:
        from . import db
        from .photos import card_framing, css_photo_style
        row = db.get_card_photo(mlbam, year, kind) or {}
        framing = card_framing(mlbam, year, kind, card.get("team"))
        focus = framing.get("mode") or "auto"
        photo_style = css_photo_style(framing)
        if row.get("updated") and hasattr(row["updated"], "timestamp"):
            stamp = str(int(row["updated"].timestamp()))
        if not stamp:                          # library photo: new pick = new address
            lib = db.library_best(mlbam, year, card.get("team"))
            if lib:
                stamp = f"lib{lib['id']}"
    photo, photo_fallback = photo_urls(mlbam, year, kind, stamp, card.get("team"))
    icons = list(card.get("icons") or season_icons(mlbam, card.get("year")))
    return {
        "hitter": card["kind"] == "hitter",
        "name": name,
        "name_size": name_size(name),
        "rating": card.get("onbase") if card["kind"] == "hitter" else card.get("control"),
        "salary": card.get("salary") or "",
        "photo": photo,
        "photo_fallback": photo_fallback,
        "photo_trusted": bool(stamp),          # picked/uploaded/library: a real photo, skip placeholder checks
        "photo_mlbam": mlbam or "",
        "photo_year": year or "",
        "photo_kind": kind or "",
        "photo_team": (card.get("team") or ""),
        "photo_focus": focus,
        "photo_focus_x": framing.get("focus_x", 50.0),
        "photo_focus_y": framing.get("focus_y", 18.0),
        "photo_zoom": framing.get("zoom", 1.0),
        "photo_style": photo_style,
        "logo": logo_url(team, year, card.get("team")),
        "team": team,
        "colors": card_colors(team, year),
        "chart_color": chart_color(team, year),
        "strip_color": strip_color(team, year),
        "logos": _logos(card),
        "attrs": _attr_tokens(card),
        "attr_groups": attr_groups(card),
        "traits": _traits(card),
        "rows": chart_rows(card),
        "dense": card["kind"] == "pitcher",
        "tiers": tier_lookups(card),
        "spray": spray_fields(card) if card["kind"] == "hitter" else [],
        "icons": [{"code": ic, "name": ICON_NAMES.get(ic, ic)} for ic in icons],
        "tone": TONE,
        "cream": CREAM,
        "ink": INK,
    }
