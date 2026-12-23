"""Baseball Reference season tables exported by hand (Share & Export -> Get
table as CSV, or the table copied and pasted), so cards don't have to fetch
two Baseball Reference pages per player while someone waits.

Recognized player tables, by their columns:
  bat_baserunning  Baserunning (batting): ROE, XBT%, SB, CS
  bat_value        Value batting: Salary
  bat_advanced     Advanced batting: LD%, GB%, FB%, Pull%, Cent%, Oppo%, XBT%
  pit_value        Value pitching: Salary
  pit_advanced     Advanced pitching: LD%, GB%, FB%

Each parsed row is keyed by the player's Baseball Reference id when the
export carries it (the "-additional" column), otherwise by "n:" + his
normalized name. Traded players use the combined row (TOT, 2TM, 3TM ...).
"""
import csv
import io
import re
import unicodedata

TABLES = {
    "bat_baserunning": "Baserunning (batting)",
    "bat_value": "Value batting",
    "bat_advanced": "Advanced batting",
    "pit_value": "Value pitching",
    "pit_advanced": "Advanced pitching",
}
PAGES = {   # the Baseball Reference page each table comes from, for a season
    "bat_baserunning": "https://www.baseball-reference.com/leagues/majors/{year}-baserunning-batting.shtml",
    "bat_value": "https://www.baseball-reference.com/leagues/majors/{year}-value-batting.shtml",
    "bat_advanced": "https://www.baseball-reference.com/leagues/majors/{year}-advanced-batting.shtml",
    "pit_value": "https://www.baseball-reference.com/leagues/majors/{year}-value-pitching.shtml",
    "pit_advanced": "https://www.baseball-reference.com/leagues/majors/{year}-advanced-pitching.shtml",
}
_ID = re.compile(r"^[a-z][a-z.'\-]{0,7}\d{2}$")
_TOTAL = re.compile(r"^(TOT|\d+TM)$", re.I)


def name_key(name):
    s = "".join(c for c in unicodedata.normalize("NFKD", name or "") if not unicodedata.combining(c))
    s = re.sub(r"[*#+?]", "", s).lower()
    s = re.sub(r"[.'`’]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    words = [w for w in s.split() if w not in {"jr", "sr", "ii", "iii", "iv"}]
    return "n:" + " ".join(words)


def _num(v):
    if v in (None, ""):
        return None
    s = str(v).strip().replace("$", "").replace(",", "").replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None


def _pct(v):
    x = _num(v)
    if x is None:
        return None
    return x / 100 if x > 1 else x


def _rows(text):
    text = (text or "").lstrip("\ufeff").strip()
    lines = [l for l in text.splitlines() if l.strip()]
    # B-Ref's CSV view sometimes starts with a note line; find the header
    start = next((i for i, l in enumerate(lines) if re.search(r"(^|[,\t])(Player|Name)([,\t]|$)", l)), 0)
    body = "\n".join(lines[start:])
    first = lines[start] if lines else ""
    delim = "\t" if first.count("\t") > first.count(",") else ","
    rows = list(csv.DictReader(io.StringIO(body), delimiter=delim))
    out = []
    for r in rows:
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items() if k is not None}
        name = r.get("Player") or r.get("Name") or ""
        if not name or name in ("Player", "Name") or "League Average" in name or "Average" == name:
            continue                                   # repeated headers / summary rows
        out.append(r)
    return out


def detect(cols):
    cols = set(cols)
    pitching = "IP" in cols
    if not pitching and "ROE" in cols and "XBT%" in cols:
        return "bat_baserunning"
    if "Salary" in cols:
        return "pit_value" if pitching else "bat_value"
    if "LD%" in cols or "GB%" in cols:
        return "pit_advanced" if pitching else "bat_advanced"
    return None


def _player_id(r):
    for k, v in r.items():
        if k.endswith("-additional") and _ID.match(v or ""):
            return v
    return None


def _fields(table, r):
    if table == "bat_baserunning":
        return {"PA": _num(r.get("PA")), "ROE": _num(r.get("ROE")), "XBT": _pct(r.get("XBT%")),
                "SB": _num(r.get("SB")), "CS": _num(r.get("CS"))}
    if table in ("bat_value", "pit_value"):
        return {"Salary": _num(r.get("Salary"))}
    out = {"LD": _pct(r.get("LD%")), "GB": _pct(r.get("GB%")), "FB": _pct(r.get("FB%"))}
    if table == "bat_advanced":
        out.update({"pull": _pct(r.get("Pull%")), "center": _pct(r.get("Cent%")),
                    "oppo": _pct(r.get("Oppo%")), "XBT": _pct(r.get("XBT%")), "PA": _num(r.get("PA"))})
    return out


def read(text):
    """(table, {key: fields}) for one exported table; table is None if unrecognized."""
    rows = _rows(text)
    if not rows:
        return None, {}
    table = detect(rows[0].keys())
    if not table:
        return None, {}
    chosen = {}
    for r in rows:
        key = _player_id(r) or name_key(r.get("Player") or r.get("Name"))
        team = r.get("Team") or r.get("Tm") or ""
        is_total = bool(_TOTAL.match(team))
        prev = chosen.get(key)
        if prev is None or (is_total and not prev[0]):
            chosen[key] = (is_total, _fields(table, r), name_key(r.get("Player") or r.get("Name")))
    out = {}
    for key, (_, fields, nk) in chosen.items():
        fields = {k: v for k, v in fields.items() if v is not None}
        if not fields:
            continue
        out[key] = fields
        if not key.startswith("n:"):
            out.setdefault(nk, dict(fields, id=key))   # name lookup too, for safety
    return table, out


def league_baserunning(rows):
    """League totals from a season's player baserunning table, in the shape
    showdown.sources.bref.league_baserunning returns."""
    seen = {k: v for k, v in rows.items() if not k.startswith("n:")} or rows
    roe = sum(v.get("ROE") or 0 for v in seen.values())
    sb = sum(v.get("SB") or 0 for v in seen.values())
    cs = sum(v.get("CS") or 0 for v in seen.values())
    pa_x = [(v.get("PA") or 0, v["XBT"]) for v in seen.values() if v.get("XBT") is not None]
    w = sum(p for p, _ in pa_x)
    return {"roe": roe or None, "sb_pct": sb / (sb + cs) if sb + cs else None,
            "xbt": sum(p * x for p, x in pa_x) / w if w else None}
