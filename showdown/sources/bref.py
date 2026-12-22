"""Baseball Reference player pages: OPS+, ERA+, reached on error, salaries,
historical lines and fielding.

Many Baseball Reference tables ship inside HTML comments and are revealed by
JavaScript, which is why a plain page read can miss them (the Baserunning &
Misc. table with ROE is one). This parser un-comments the page and reads every
table, then looks columns up by their data-stat names.

Season advanced batting/pitching tables also carry LD%, GB%, FB% (and Pull /
Cent / Oppo for hitters) from 1988 on. One cached league page covers every
player that year, which is the pre-2015 batted-ball fallback.

Requests go through curl_cffi Chrome impersonation, spaced 4+ seconds
apart and cached. Set BREF_ENABLED=0 to skip Baseball Reference.
"""
import re
from bs4 import BeautifulSoup, Comment
from .http import get

SITE = "https://www.baseball-reference.com"
# Site default mix: PU is 0.07 of BIP and FB is 0.26, so PU is this share of FB+PU
# when a source folds pop-ups into FB% (FanGraphs-style). B-Ref FB% already
# excludes pop-ups, so that path uses the leftover BIP share instead.
PU_SHARE_OF_AIR = 0.07 / (0.26 + 0.07)
_TEAM_TOTAL = re.compile(r"(TOT|\dTM)$")
_SEASON_BB = {}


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
            cells = {}
            for td in tr.find_all(["th", "td"]):
                stat = td.get("data-stat")
                if not stat:
                    continue
                cells[stat] = td.get_text(strip=True)
                pid = td.get("data-append-csv")
                if not pid:
                    href = (td.find("a") or {}).get("href") or ""
                    m = re.search(r"/players/[a-z]/([a-z0-9]+)\.shtml", href)
                    pid = m.group(1) if m else None
                if pid:
                    cells["_bref_id"] = pid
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


def pct(v):
    """B-Ref batted-ball rates are 0-100, with or without a % sign."""
    x = num(v)
    return None if x is None else x / 100.0


def mix_from_rates(ld, gb, fb, pu=None):
    """Turn LD/GB/FB(/PU) shares into a {GB, LD, FB, PU} mix that sums to 1.

    Baseball Reference FB% excludes pop-ups and GB% excludes bunts, so LD+GB+FB
    is usually ~0.90 and the leftover is treated as PU. If a table already
    folds pop-ups into FB% (the three rates sum to ~1) and has no PU column,
    split PU out of FB with the league popup share, then normalize.
    """
    if None in (ld, gb, fb):
        return None
    if ld + gb + fb <= 0:
        return None
    if pu is None:
        if ld + gb + fb >= 0.98:
            pu = fb * PU_SHARE_OF_AIR
            fb = fb - pu
        else:
            pu = max(0.0, 1.0 - ld - gb - fb)
    total = ld + gb + fb + pu
    if total <= 0:
        return None
    return {"GB": gb / total, "LD": ld / total, "FB": fb / total, "PU": pu / total}


def _team_code(row):
    return row.get("team_name_abbr") or row.get("team_ID") or row.get("team_name") or ""


def _is_team_total(row):
    return bool(_TEAM_TOTAL.match(_team_code(row).strip()))


def _pick_player_row(rows):
    """Prefer the combined TOT/2TM/3TM row when a player was traded."""
    totals = [r for r in rows if _is_team_total(r)]
    pool = totals or rows
    def weight(r):
        return num(r.get("b_pa") or r.get("p_ip") or r.get("PA") or 0) or 0
    return max(pool, key=weight)


def _row_mix(row, kind):
    prefix = "b_" if kind == "batter" else "p_"
    mix = mix_from_rates(
        pct(row.get(f"{prefix}ld_perc") or row.get("ld_perc") or row.get("LD%")),
        pct(row.get(f"{prefix}gb_perc") or row.get("gb_perc") or row.get("GB%")),
        pct(row.get(f"{prefix}fb_perc") or row.get("fb_perc") or row.get("FB%")),
        pct(row.get(f"{prefix}pu_perc") or row.get("pu_perc") or row.get("PU%")),
    )
    if not mix:
        return None
    if kind == "batter":
        pull = pct(row.get("b_pull_perc") or row.get("pull_perc") or row.get("Pull%"))
        center = pct(row.get("b_center_perc") or row.get("b_cent_perc")
                     or row.get("center_perc") or row.get("Cent%"))
        oppo = pct(row.get("b_oppo_perc") or row.get("oppo_perc") or row.get("Oppo%"))
        if None not in (pull, center, oppo) and (pull + center + oppo) > 0:
            mix["pull"], mix["center"], mix["oppo"] = pull, center, oppo
    return mix


def parse_season_batted_ball(html, kind="batter"):
    """{bref_id: {GB, LD, FB, PU, pull?, center?, oppo?}} from a league advanced page."""
    table_id = ("players_advanced_batting" if kind == "batter"
                else "players_advanced_pitching")
    rows = tables(html).get(table_id) or []
    grouped = {}
    for row in rows:
        pid = row.get("_bref_id")
        if not pid:
            continue
        grouped.setdefault(pid, []).append(row)
    out = {}
    for pid, group in grouped.items():
        mix = _row_mix(_pick_player_row(group), kind)
        if mix:
            out[pid] = mix
    return out


def parse_league_batted_ball(html, kind="batter"):
    """League {GB, LD, FB, PU} from the advanced team table's League Average row."""
    table_id = ("teams_advanced_batting" if kind == "batter"
                else "teams_advanced_pitching")
    prefix = "adv_bat_" if kind == "batter" else "adv_pitch_"
    rows = tables(html).get(table_id) or []
    chosen = None
    for row in rows:
        name = row.get("team_name") or ""
        if "League Average" in name or name.strip() == "Average":
            chosen = row
            break
    if chosen is None and rows:
        # Fall back to an unweighted mean of team rows that have the rates.
        vals = []
        for row in rows:
            mix = mix_from_rates(pct(row.get(f"{prefix}ld_perc")),
                                 pct(row.get(f"{prefix}gb_perc")),
                                 pct(row.get(f"{prefix}fb_perc")),
                                 pct(row.get(f"{prefix}pu_perc")))
            if mix:
                vals.append(mix)
        if not vals:
            return None
        return {k: sum(v[k] for v in vals) / len(vals) for k in ("GB", "LD", "FB", "PU")}
    if not chosen:
        return None
    return mix_from_rates(pct(chosen.get(f"{prefix}ld_perc")),
                          pct(chosen.get(f"{prefix}gb_perc")),
                          pct(chosen.get(f"{prefix}fb_perc")),
                          pct(chosen.get(f"{prefix}pu_perc")))


def league_advanced_url(year, kind="batter"):
    side = "batting" if kind == "batter" else "pitching"
    return f"{SITE}/leagues/majors/{year}-advanced-{side}.shtml"


def season_batted_ball(year, kind="batter"):
    """Cached season map. One league page covers every player that year."""
    key = (int(year), kind)
    if key not in _SEASON_BB:
        html = get(league_advanced_url(year, kind))
        _SEASON_BB[key] = parse_season_batted_ball(html, kind)
    return _SEASON_BB[key]


def league_batted_ball(year, kind="batter"):
    html = get(league_advanced_url(year, kind))
    parsed = parse_league_batted_ball(html, kind)
    if parsed:
        return parsed
    players = parse_season_batted_ball(html, kind)
    if not players:
        return None
    n = len(players)
    return {k: sum(v[k] for v in players.values()) / n for k in ("GB", "LD", "FB", "PU")}
