"""The corner logo on a card, matched to the card's season.

Where a club's logo comes from for a season:
  1. CARD_LOGO_ERAS: a Wikimedia Commons file drawn for that era. The first time
     it's needed the site asks Commons for its license and keeps it only if it's
     public domain or Creative Commons; after that it's served from the database.
  2. Seasons the color table treats as today's look (no CARD_COLOR_ERAS row): the
     club's current MLB logo, also fetched once and kept.
  3. Anything else: a plain badge with the club's code in its era colors. Never
     today's logo on an old card.
Nothing outside is called when a card is shown, only the first time a logo is
needed (or a day after a failed try).
"""
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from html import escape

TODAY = "MLB"     # in CARD_LOGO_ERAS: the club still uses this era's logo, so show today's MLB logo

# Logos by era. team = the club's CARD_COLORS key; the years are the seasons the
# logo was worn (a file covering scattered years gets a row per span). The last
# column is a Wikimedia Commons file, or TODAY where the club's logo then is
# the one it uses now (only the name or trim colors changed).
CARD_LOGO_ERAS = [
    # team   from  to    logo
    ("ATH", 1993, 2024, TODAY),           # Oakland: today's A's logo dates from 1993
    ("LAA", 2002, 2015, TODAY),           # Anaheim / of Anaheim: the halo A, still used
    ("MIL", 1978, 1993, TODAY),           # ball-and-glove, brought back in 2020
    ("WSH", 2005, 2010, TODAY),           # the curly W, worn since 2005
    ("ATH", 1951, 1953, "Philadelphia Athletics Cap Logo (1951 to 1953).svg"),
    ("ATH", 1955, 1959, "Kansas City Athletics Cap Logo (1955 to 1959).svg"),
    ("ATH", 1965, 1967, "Kansas City Athletics Cap Logo (1965 to 1967).svg"),
    ("ATL", 1946, 1952, "Boston Braves Cap Logo (1946 to 1952).svg"),
    ("ATL", 1953, 1965, "Milwaukee Braves Cap Logo.svg"),
    ("BAL", 1950, 1951, "St. Louis Browns Cap Logo (1950 to 1951).svg"),
    ("LAD", 1934, 1936, "Brooklyn Dodgers Cap Logo (1934 to 1936, 1938 to 1955).svg"),
    ("LAD", 1938, 1948, "Brooklyn Dodgers Cap Logo (1934 to 1936, 1938 to 1955).svg"),
    ("LAD", 1949, 1957, "Brooklyn Dodgers Cap Logo (1949 to 1957).svg"),
    ("MIL", 1969, 1969, "Seattle Pilots Cap Logo.svg"),
    ("MIN", 1916, 1925, "Washington Senators Cap Logo (1916 to 1925, 1928 to 1932, 1935, 1938 to 1948).svg"),
    ("MIN", 1928, 1932, "Washington Senators Cap Logo (1916 to 1925, 1928 to 1932, 1935, 1938 to 1948).svg"),
    ("MIN", 1935, 1935, "Washington Senators Cap Logo (1916 to 1925, 1928 to 1932, 1935, 1938 to 1948).svg"),
    ("MIN", 1938, 1948, "Washington Senators Cap Logo (1916 to 1925, 1928 to 1932, 1935, 1938 to 1948).svg"),
    ("SF",  1917, 1922, "New York Giants MLB Cap Logo (1917 to 1922, 1928 to 1929).svg"),
    ("SF",  1928, 1929, "New York Giants MLB Cap Logo (1917 to 1922, 1928 to 1929).svg"),
    ("SF",  1949, 1957, "New York Giants MLB Cap Logo (1949 to 1957).svg"),
    ("TEX", 1968, 1971, "Washington Senators Cap Logo (1968 to 1971).svg"),
    ("WSH", 1992, 2004, "Montreal Expos Cap Logo (1992 to 2004).svg"),
]

MLB_LOGO = "https://www.mlbstatic.com/team-logos/{id}.svg"
FREE_LICENSE = re.compile(r"^(pd|cc0|cc-|cc\s|public domain)", re.I)
UNSAFE = re.compile(r"<script|javascript:|<foreignObject|\son[a-z]+\s*=|<iframe|<embed|<object", re.I)
MAX_BYTES = 400_000
RETRY_FAILED = timedelta(days=1)          # network trouble: try again tomorrow
RETRY_REFUSED = timedelta(days=30)        # not a free license (or unsafe): look again in a month
TIMEOUT = 5.0
_MEM = {}                                 # key -> (svg or None, checked at)
_LOCKS = {}
_LOCKS_LOCK = threading.Lock()


def _rows_by_id():
    from .cardface import TEAMS
    out = {}
    for team, start, end, title in CARD_LOGO_ERAS:
        tid = TEAMS.get(team, {}).get("id")
        if tid:
            out.setdefault(tid, []).append((start, end, title))
    return out


def source(team_id, year):
    """("commons", file) | ("mlb", team id) | ("badge", None) for a club's season."""
    from .cardface import _era
    if not team_id:
        return "badge", None
    try:
        year = int(year) if year else None
    except (TypeError, ValueError):
        year = None
    if year:
        for start, end, title in _rows_by_id().get(team_id, []):
            if start <= year <= end:
                return ("mlb", team_id) if title == TODAY else ("commons", title)
        if _era(team_id, year):           # an old look with no free era logo
            return "badge", None
    return "mlb", team_id


# ---------------------------------------------------------------- badge ---
# Badge codes where the club's data code would read oddly.
BADGE_CODES = {"Tampa Bay Devil Rays": "TB", "Seattle Pilots": "SEA", "Milwaukee Braves": "MIL",
               "Boston Braves": "BOS", "Washington Senators": "WAS", "Kansas City Athletics": "KC"}


def badge_code(team_id, year, code=""):
    """The club's code for that season (MON for the Expos, not WSH)."""
    from .cardface import TEAMS, team_info
    key = next((k for k, t in TEAMS.items() if t.get("id") == team_id), None)
    name = team_info(key, year).get("name") if key else ""
    if name in BADGE_CODES:
        return BADGE_CODES[name]
    by_name = next((k for k, t in TEAMS.items() if t.get("name") == name and len(k) == 3), None)
    return (by_name or (code or "").upper()[:3] or key or "MLB")[:3]


def badge_svg(team_id, year, code=""):
    """A plain round badge: the club's code in its era colors."""
    from .cardface import TEAMS, team_info, card_colors, _contrast
    key = next((k for k, t in TEAMS.items() if t.get("id") == team_id), None)
    team = team_info(key or code, year)
    cols = card_colors(team, year)
    bg, ring = cols["namebar"], cols["strip"]
    fg = "#FFFFFF" if _contrast(bg, "#FFFFFF") >= _contrast(bg, "#111827") else "#111827"
    text = escape(badge_code(team_id, year, code))
    size = 34 if len(text) <= 2 else 27
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" role="img" '
            f'aria-label="{escape(team.get("name") or text)}">'
            f'<circle cx="50" cy="50" r="46" fill="{bg}" stroke="{ring}" stroke-width="7"/>'
            f'<text x="50" y="50" dy="0.35em" text-anchor="middle" fill="{fg}" '
            f'font-family="Arial, Helvetica, sans-serif" font-weight="800" font-size="{size}" '
            f'letter-spacing="1">{text}</text></svg>')


# ------------------------------------------------------ fetch and keep ---
def _safe(svg):
    return bool(svg) and "<svg" in svg[:2000].lower() and len(svg) <= MAX_BYTES and not UNSAFE.search(svg)


def _fetch_mlb(team_id):
    import requests
    from .photos import USER_AGENT
    r = requests.get(MLB_LOGO.format(id=int(team_id)), timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    if r.status_code != 200:
        return None, f"MLB answered {r.status_code}", False
    return r.text, "MLB's current logo", True


def _fetch_commons(title):
    """(svg, note, ok) for a Commons file: only public domain or Creative Commons."""
    import requests
    from .photos import _wiki_get, USER_AGENT
    data = _wiki_get({"action": "query", "titles": f"File:{title}", "prop": "imageinfo",
                      "iiprop": "url|mime|extmetadata",
                      "iiextmetadatafilter": "License|LicenseShortName|UsageTerms"}, retries=1, timeout=TIMEOUT)
    pages = list(((data.get("query") or {}).get("pages") or {}).values())
    if not pages or "missing" in pages[0] or not pages[0].get("imageinfo"):
        return None, "not on Commons", False
    info = pages[0]["imageinfo"][0]
    meta = info.get("extmetadata") or {}
    lic = (meta.get("License") or {}).get("value", "")
    short = (meta.get("LicenseShortName") or {}).get("value", "")
    if not (FREE_LICENSE.search(lic) or FREE_LICENSE.search(short)):
        return None, f"license not free: {short or lic or 'unknown'}", False
    if info.get("mime") != "image/svg+xml":
        return None, f"not an SVG ({info.get('mime')})", False
    r = requests.get(info["url"], timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    if r.status_code != 200:
        return None, f"download failed ({r.status_code})", False
    return r.text, f"Wikimedia Commons, {short or lic}", True


def _lock(key):
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(key, threading.Lock())


def _due(row):
    if not row or row.get("ok"):
        return False
    when = row.get("fetched")
    if when is None:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    wait = RETRY_REFUSED if (row.get("note") or "").startswith(("license", "not on", "unsafe", "not an")) else RETRY_FAILED
    return datetime.now(timezone.utc) - when > wait


def cached(kind, ref):
    """The logo's SVG, from memory, the database, or (first time only) its source."""
    from . import db
    key = f"{kind}:{ref}"
    hit = _MEM.get(key)
    if hit and (hit[0] or time.time() - hit[1] < 3600):
        return hit[0]
    with _lock(key):
        row = db.get_logo(key)
        if row and (row["ok"] or not _due(row)):
            svg = row["svg"] if row["ok"] else None
            _MEM[key] = (svg, time.time())
            return svg
        try:
            svg, note, ok = _fetch_commons(ref) if kind == "commons" else _fetch_mlb(ref)
            if ok and not _safe(svg):
                svg, note, ok = None, "unsafe or too large", False
        except Exception as e:                      # offline, timeout, Commons busy
            svg, note, ok = None, f"fetch failed: {type(e).__name__}", False
        db.put_logo(key, svg if ok else None, ok, note)
        _MEM[key] = (svg if ok else None, time.time())
        return svg if ok else None


def logo_svg(team_id, year, code=""):
    """(svg, where it came from) for a club's season; a badge when nothing else fits."""
    kind, ref = source(team_id, year)
    if kind != "badge":
        svg = cached(kind, ref)
        if svg:
            return svg, kind
    return badge_svg(team_id, year, code), "badge"


def url(team_id, year, code=""):
    """The card's logo address on this site."""
    y = int(year) if str(year or "").isdigit() else 0
    c = re.sub(r"[^A-Za-z]", "", code or "")[:3].upper()
    return f"/logo/{int(team_id or 0)}/{y}.svg" + (f"?t={c}" if c else "")


# ---------------------------------------------------------- for review ---
def review():
    """Every era for the admin page: what the card shows and why."""
    from .cardface import CARD_COLOR_ERAS, TEAMS
    from . import db
    notes = {r["key"]: r for r in db.list_logos()}
    out = []
    for team, start, end, name, *_ in CARD_COLOR_ERAS:
        tid = TEAMS.get(team, {}).get("id")
        spans = []
        y = start
        while y <= (end or start):
            kind, ref = source(tid, y)
            z = y
            while z + 1 <= (end or start) and source(tid, z + 1) == (kind, ref):
                z += 1
            row = notes.get(f"{kind}:{ref}") if kind != "badge" else None
            status = ("badge (no free logo for this era)" if kind == "badge" else
                      "not checked yet" if not row else
                      "ok" if row["ok"] else row["note"])
            spans.append({"from": y, "to": z, "kind": kind, "ref": ref, "status": status,
                          "url": url(tid, y, team)})
            y = z + 1
        out.append({"team": team, "name": name, "from": start, "to": end, "spans": spans})
    return out


def badge_eras():
    """[(team name, first season, last season)] that show the badge by design."""
    out = []
    for era in review():
        for s in era["spans"]:
            if s["kind"] == "badge":
                out.append((era["name"], s["from"], s["to"]))
    return out
