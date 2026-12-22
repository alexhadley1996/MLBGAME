"""Import FanGraphs leaderboard exports (member one-click CSV downloads).

FanGraphs doesn't allow automated downloads, so these files are uploaded by
hand. Any export works as long as it includes the columns you want; this
reader matches columns by name and ignores the rest.

Useful exports:
  Batting  -> Standard, Advanced (wRC+), Batted Ball (GB%, LD%, FB%, IFFB%,
              Pull%, Cent%, Oppo%, IFH)
  Pitching -> Advanced (FIP-, ERA-), Batted Ball
  Guts     -> park factors and wOBA constants
"""
import csv
import io

COLUMNS = {
    "wrc_plus": ["wRC+"], "fip_minus": ["FIP-"], "era_minus": ["ERA-"],
    "GB": ["GB%"], "LD": ["LD%"], "FB": ["FB%"], "IFFB": ["IFFB%"],
    "pull": ["Pull%"], "center": ["Cent%"], "oppo": ["Oppo%"],
    "IFH": ["IFH"], "PA": ["PA"], "TBF": ["TBF"],
}


def _pct(v):
    v = (v or "").strip().replace("%", "").strip()
    if not v:
        return None
    x = float(v)
    return x / 100 if x > 1 else x


def read(text):
    """{(name, season): {field: value}} from one export's CSV text."""
    rows = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    out = {}
    for r in rows:
        name = r.get("Name") or r.get("NameASCII")
        season = r.get("Season")
        if not name:
            continue
        rec = {}
        for field, names in COLUMNS.items():
            for n in names:
                if n in r and r[n] not in ("", None):
                    if n.endswith("%") and n not in ("FIP-", "ERA-"):
                        rec[field] = _pct(r[n])
                    else:
                        rec[field] = float(r[n])
                    break
        if "PlayerId" in r:
            rec["fg_id"] = r["PlayerId"]
        if "MLBAMID" in r and r["MLBAMID"]:
            rec["mlb_id"] = int(float(r["MLBAMID"]))
        out[(name, int(season) if season else None)] = rec
    return out


def batted_ball_from_fg(rec):
    """FanGraphs reports IFFB% as a share of fly balls; split popups out of FB."""
    if not all(k in rec for k in ("GB", "LD", "FB")):
        return None
    pu = rec["FB"] * rec.get("IFFB", 0.0)
    return {"GB": rec["GB"], "LD": rec["LD"], "FB": rec["FB"] - pu, "PU": pu}
