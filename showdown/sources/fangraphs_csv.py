"""Import FanGraphs exports (member one-click CSV downloads).

FanGraphs doesn't allow automated downloads, so these files are uploaded by
hand on the site's Uploads page. The kind of file is detected from its columns:

  players    any Batting or Pitching leaderboard (wRC+, FIP-, ERA-, batted balls, IFH)
  parks      Guts -> Park Factors (one season or many)
  constants  Guts -> wOBA and FIP constants
"""
import csv
import io

PLAYER_COLUMNS = {
    "wrc_plus": ["wRC+"], "fip_minus": ["FIP-"], "era_minus": ["ERA-"],
    "GB": ["GB%"], "LD": ["LD%"], "FB": ["FB%"], "IFFB": ["IFFB%"],
    "pull": ["Pull%"], "center": ["Cent%"], "oppo": ["Oppo%"],
    "IFH": ["IFH"], "PA": ["PA"], "TBF": ["TBF"],
}
PARK_COLUMNS = {"single": "1B", "double": "2B", "triple": "3B", "HR": "HR", "SO": "SO",
                "BB": "BB", "GB": "GB", "FB": "FB", "LD": "LD"}
CONSTANT_COLUMNS = ["wOBA", "wOBAScale", "wBB", "wHBP", "w1B", "w2B", "w3B", "wHR",
                    "runSB", "runCS", "R/PA", "R/W", "cFIP"]


def _num(v):
    v = (v or "").strip().replace("%", "").strip()
    return float(v) if v not in ("", "-") else None


def _pct(v):
    x = _num(v)
    if x is None:
        return None
    return x / 100 if x > 1 else x


def kind_of(headers):
    h = set(headers)
    if {"wOBAScale", "wBB"} <= h:
        return "constants"
    if {"Basic (5yr)", "1B", "HR"} <= h or {"Basic", "1B", "HR"} <= h:
        return "parks"
    if "Name" in h or "NameASCII" in h:
        return "players"
    return None


def read(text):
    """Returns (kind, rows). Player rows: {season, fg_id, mlb_id, name, fields...}."""
    text = text.lstrip("\ufeff")
    first = text.split("\n", 1)[0]
    reader = csv.DictReader(io.StringIO(text), delimiter="\t" if first.count("\t") > first.count(",") else ",")
    kind = kind_of(reader.fieldnames or [])
    rows = []
    for r in reader:
        season = int(float(r["Season"])) if r.get("Season") else None
        if kind == "constants":
            rows.append({"season": season,
                         **{k: _num(r.get(k)) for k in CONSTANT_COLUMNS if r.get(k)}})
        elif kind == "parks":
            rows.append({"season": season, "team": r.get("Team"),
                         **{k: _num(r.get(c)) for k, c in PARK_COLUMNS.items()}})
        elif kind == "players":
            rec = {"season": season, "name": r.get("Name") or r.get("NameASCII"),
                   "fg_id": r.get("PlayerId"),
                   "mlb_id": int(float(r["MLBAMID"])) if r.get("MLBAMID") else None}
            for field, names in PLAYER_COLUMNS.items():
                for n in names:
                    if r.get(n) not in (None, ""):
                        rec[field] = _pct(r[n]) if n.endswith("%") else _num(r[n])
                        break
            rows.append(rec)
    return kind, rows


def batted_ball_from_fg(rec):
    """FanGraphs reports IFFB% as a share of fly balls; split popups out of FB."""
    if not all(rec.get(k) is not None for k in ("GB", "LD", "FB")):
        return None
    pu = rec["FB"] * (rec.get("IFFB") or 0.0)
    return {"GB": rec["GB"], "LD": rec["LD"], "FB": rec["FB"] - pu, "PU": pu}
