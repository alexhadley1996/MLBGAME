"""Baseball Reference season tables exported by hand (Share & Export -> Get
table as CSV, or the table copied and pasted), so cards don't have to fetch
two Baseball Reference pages per player while someone waits.

Recognized player tables, by their columns:
  bat_baserunning  Baserunning (batting): ROE, XBT%, SB, CS
  bat_advanced     Advanced batting: LD%, GB%, FB%, Pull%, Cent%, Oppo%, XBT%
  pit_advanced     Advanced pitching: LD%, GB%, FB%
(The Value tables have no Salary column, so they aren't used. A table that
does carry Salary is still read, as bat_value / pit_value.)

Exports with a group-header row above the real headers (the Advanced tables)
are handled: a blank real header takes the group row's label, which is where
Baseball Reference puts the "-additional" player-id column.

Each parsed row is keyed by the player's Baseball Reference id when the
export carries it (the "-additional" column), otherwise by "n:" + his
normalized name. Traded players use the combined row (TOT, 2TM, 3TM ...).
"""
import csv
import io
import re
import unicodedata

TABLES = {      # what the uploads page asks for
    "bat_baserunning": "Baserunning (batting)",
    "bat_advanced": "Advanced batting",
    "pit_advanced": "Advanced pitching",
}
LABELS = {**TABLES, "bat_value": "Salaries (batting)", "pit_value": "Salaries (pitching)"}
PAGES = {   # the Baseball Reference page each table comes from, for a season
    "bat_baserunning": "https://www.baseball-reference.com/leagues/majors/{year}-baserunning-batting.shtml",
    "bat_advanced": "https://www.baseball-reference.com/leagues/majors/{year}-advanced-batting.shtml",
    "pit_advanced": "https://www.baseball-reference.com/leagues/majors/{year}-advanced-pitching.shtml",
}
_ID = re.compile(r"^[a-z][a-z.'_\-]{0,7}\d{2}$")
_TOTAL = re.compile(r"^(TOT|\d+TM)$", re.I)
_SUMMARY = re.compile(r"average|lgavg|league totals?|^totals?$", re.I)   # MLB Average, LgAvg per 600 PA ...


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
    # the real header row is the one naming the Player column; anything above
    # it is a note or a group-header row
    start = next((i for i, l in enumerate(lines) if re.search(r"(^|[,\t])(Player|Name)([,\t]|$)", l)), 0)
    first = lines[start] if lines else ""
    delim = "\t" if first.count("\t") > first.count(",") else ","
    parsed = list(csv.reader(io.StringIO("\n".join(lines[max(0, start - 1):])), delimiter=delim))
    if start > 0:
        group, header, data = parsed[0], parsed[1], parsed[2:]
    else:
        group, header, data = [], parsed[0] if parsed else [], parsed[1:]
    header = [h.strip() for h in header]
    for j, h in enumerate(header):            # blank header under a labeled group cell
        if not h and j < len(group) and group[j].strip():
            header[j] = group[j].strip()
    if group and len(group) > len(header):    # group row carries a column the header row lacks
        header += [g.strip() for g in group[len(header):]]
    width = max([len(header)] + [len(c) for c in data[:50]])
    header += [""] * (width - len(header))
    for j, h in enumerate(header):            # still blank (no group label): keep it, named, so
        if not h:                             # a trailing player-id column isn't thrown away
            header[j] = f"_blank{j}"
    out = []
    for cells in data:
        r = {header[j]: (cells[j] or "").strip() for j in range(min(len(header), len(cells))) if header[j]}
        name = r.get("Player") or r.get("Name") or ""
        if not name or name in ("Player", "Name") or _SUMMARY.search(name):
            continue                           # repeated headers and summary rows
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
    for k, v in r.items():                    # unlabeled trailing column holding the id
        if k.startswith("_blank") and _ID.match(v or ""):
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
