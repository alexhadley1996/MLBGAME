"""Baseball Reference player pages: OPS+, ERA+, reached on error, salaries,
historical lines and fielding.

Many Baseball Reference tables ship inside HTML comments and are revealed by
JavaScript, which is why a plain page read can miss them (the Baserunning &
Misc. table with ROE is one). This parser un-comments the page and reads every
table, then looks columns up by their data-stat names.

STATUS: not yet run live (this build environment can't reach
baseball-reference.com). Requests are spaced 4+ seconds apart and cached.
"""
import re
from bs4 import BeautifulSoup, Comment
from .http import get

SITE = "https://www.baseball-reference.com"


def player_url(bref_id, kind="bat"):
    """kind: '' main page, 'bat' batting detail, 'pitch' pitching detail, 'field' fielding."""
    suffix = f"-{kind}" if kind else ""
    return f"{SITE}/players/{bref_id[0]}/{bref_id}{suffix}.shtml"


def tables(html):
    """{table_id: [row dicts keyed by data-stat]} including commented-out tables."""
    soup = BeautifulSoup(html, "html.parser")
    for c in soup.find_all(string=lambda s: isinstance(s, Comment) and "<table" in s):
        c.replace_with(BeautifulSoup(c, "html.parser"))
    out = {}
    for t in soup.find_all("table"):
        rows = []
        for tr in t.select("tbody tr"):
            if "thead" in (tr.get("class") or []):
                continue
            cells = {td.get("data-stat"): td.get_text(strip=True)
                     for td in tr.find_all(["th", "td"]) if td.get("data-stat")}
            if cells:
                rows.append(cells)
        if t.get("id"):
            out[t["id"]] = rows
    return out


def _year(row):
    v = row.get("year_ID") or row.get("year_id") or row.get("year") or ""
    m = re.match(r"(\d{4})", v)
    return int(m.group(1)) if m else None


def find(tbls, year, *stats, team_total=True):
    """First matching value for `year` across all tables, trying each stat name.

    For traded players the season-total row (team '2TM'/'TOT' etc.) is preferred.
    """
    for name in stats:
        for rows in tbls.values():
            hits = [r for r in rows if _year(r) == year and r.get(name) not in (None, "")]
            if not hits:
                continue
            if team_total:
                tot = [r for r in hits if re.match(r"(TOT|\dTM)", r.get("team_ID", r.get("team_name_abbr", "")))]
                if tot:
                    hits = tot
            return hits[0][name]
    return None


def num(v):
    try:
        return float(str(v).replace(",", "").replace("$", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


def hitter_extras(bref_id, year):
    """OPS+, ROE, salary for a batter-season."""
    t = tables(get(player_url(bref_id, "bat")))
    t.update(tables(get(player_url(bref_id, ""))))
    xbt = num(find(t, year, "extra_bases_taken_perc", "XBT_perc", "b_extra_bases_taken_perc"))
    return {
        "ops_plus": num(find(t, year, "onbase_plus_slugging_plus", "b_onbase_plus_slugging_plus")),
        "roe": num(find(t, year, "ROE", "roe", "b_roe")),
        "xbt": xbt / 100 if xbt and xbt > 1 else xbt,
        "salary": num(find(t, year, "Salary", "salary")),
    }


def fielding(bref_id, year):
    """[{position, innings, runs, sb, cs}] for one season (one row per position)."""
    t = tables(get(player_url(bref_id, "field")))
    out = []
    for rows in t.values():
        for r in rows:
            if _year(r) != year:
                continue
            pos = r.get("pos") or r.get("f_position") or r.get("position")
            inn = num(r.get("Inn_def") or r.get("f_innings") or r.get("innings"))
            if not pos or not inn or pos in ("P", "DH", "OF", "TOT"):
                continue
            runs = num(r.get("bis_runs_total") or r.get("f_drs_total") or r.get("tz_runs_total")
                       or r.get("f_tz_runs_total"))
            out.append({"position": pos, "innings": inn, "runs": runs,
                        "sb": num(r.get("SB") or r.get("f_sb")), "cs": num(r.get("CS") or r.get("f_cs"))})
    # one row per position (keep the largest, e.g. a season-total row over team rows)
    best = {}
    for f in out:
        if f["position"] not in best or f["innings"] > best[f["position"]]["innings"]:
            best[f["position"]] = f
    return list(best.values())


def league_baserunning(year):
    """League ROE per PA, XBT% and SB% from the team baserunning table."""
    t = tables(get(f"{SITE}/leagues/majors/{year}-baserunning-batting.shtml"))
    roe = pa = sb = cs = 0
    xbts = []
    for rows in t.values():
        for r in rows:
            name = r.get("team_name") or r.get("team_ID") or ""
            if not name or "Average" in name:
                continue
            roe += num(r.get("ROE") or r.get("roe")) or 0
            sb += num(r.get("SB") or r.get("sb")) or 0
            cs += num(r.get("CS") or r.get("cs")) or 0
            x = num(r.get("extra_bases_taken_perc") or r.get("XBT_perc"))
            if x is not None:
                xbts.append(x / 100 if x > 1 else x)
    return {"roe": roe, "sb_pct": sb / (sb + cs) if sb + cs else None,
            "xbt": sum(xbts) / len(xbts) if xbts else None}


def pitcher_extras(bref_id, year):
    t = tables(get(player_url(bref_id, "pitch")))
    t.update(tables(get(player_url(bref_id, ""))))
    return {
        "era_plus": num(find(t, year, "earned_run_avg_plus", "p_earned_run_avg_plus")),
        "fip": num(find(t, year, "fip", "p_fip")),
        "salary": num(find(t, year, "Salary", "salary")),
    }
