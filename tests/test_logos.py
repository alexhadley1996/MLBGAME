"""Corner logos match the card's season: era logo, today's logo, or a badge; never today's logo on an old card."""
import pytest

from webapp import logos, db
from webapp.cardface import CARD_COLOR_ERAS, TEAMS, team_info, card_face

FAKE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'


def tid(abbr, year=None):
    return team_info(abbr, year)["id"]


@pytest.fixture
def offline(monkeypatch):
    """Record fetches instead of going online; a clean cache each test."""
    calls = []

    def commons(title):
        calls.append(("commons", title))
        return FAKE.replace("rect", f"rect id='{title[:10]}'"), "Wikimedia Commons, Public domain", True

    def mlb(team_id):
        calls.append(("mlb", team_id))
        return FAKE, "MLB's current logo", True
    monkeypatch.setattr(logos, "_fetch_commons", commons)
    monkeypatch.setattr(logos, "_fetch_mlb", mlb)
    logos._MEM.clear()
    db.forget_logos()
    yield calls
    logos._MEM.clear()
    db.forget_logos()


def test_each_sample_card_gets_the_right_kind_of_logo():
    assert logos.source(tid("MON", 1994), 1994) == ("commons", ("Montreal Expos Cap Logo (1992 to 2004).svg",))
    assert logos.source(tid("WSH", 1994), 1994)[0] == "commons"          # same club under today's code
    assert logos.source(tid("HOU", 1986), 1986) == ("badge", None)
    assert logos.source(tid("TB", 1998), 1998) == ("badge", None)
    assert logos.source(tid("BRO", 1955), 1955) == ("commons", ("Brooklyn Dodgers Cap Logo (1949 to 1957).svg",))
    assert logos.source(tid("HOU", 2019), 2019) == ("mlb", TEAMS["HOU"]["id"])
    assert logos.source(tid("SEA", 1969), 1969) == ("commons", ("Seattle Pilots Cap Logo.svg",))
    assert logos.source(tid("MIL", 1957), 1957) == ("commons", ("Milwaukee Braves Cap Logo.svg",))
    assert logos.source(tid("CAL", 1986), 1986) == ("commons", ("California Angels logo (1972-1988).svg",))
    assert logos.source(tid("MON", 1985), 1985) == ("commons", ("Montreal Expos Logo.svg", "Montreal Expos logo 150x100.gif"))
    assert logos.source(tid("HOU"), None)[0] == "mlb"                    # no season: today's look


def test_no_old_card_gets_todays_logo():
    """Only eras marked as still wearing today's logo get it."""
    today = {(t, y) for t, a, b, logo in logos.CARD_LOGO_ERAS if logo == logos.TODAY for y in range(a, b + 1)}
    for team, start, end, *_ in CARD_COLOR_ERAS:
        for year in range(start, (end or 2026) + 1):
            if (team, year) not in today:
                assert logos.source(TEAMS[team]["id"], year)[0] != "mlb", f"{team} {year} would show today's logo"


def test_eras_that_still_wear_todays_logo():
    for abbr, year in (("ANA", 2003), ("LAA", 2010), ("OAK", 2001), ("MIL", 1982), ("WSH", 2008)):
        assert logos.source(tid(abbr, year), year) == ("mlb", tid(abbr, year)), (abbr, year)
    for abbr, year in (("ANA", 2000), ("OAK", 1990), ("MIL", 1975), ("MIL", 1996), ("HOU", 1986), ("MON", 1985), ("CAL", 1965)):
        assert logos.source(tid(abbr, year), year)[0] != "mlb", (abbr, year)


def test_logo_eras_are_tidy():
    seen = {}
    for team, start, end, title in logos.CARD_LOGO_ERAS:
        files = () if title == logos.TODAY else (title,) if isinstance(title, str) else title
        assert team in TEAMS and start <= end and all(f.endswith((".svg", ".png", ".gif")) for f in files)
        for s2, e2 in seen.get(team, []):
            assert end < s2 or start > e2, f"{team} {start}-{end} overlaps {s2}-{e2}"
        seen.setdefault(team, []).append((start, end))


def test_badge_uses_era_colors_and_code():
    svg = logos.badge_svg(tid("HOU", 1986), 1986, "HOU")
    assert "#C2501A" in svg and "#FDB827" in svg and ">HOU<" in svg          # rainbow orange / gold
    assert ">MON<" in logos.badge_svg(tid("WSH", 1985), 1985, "WSH")        # Expos, not WSH
    assert ">TB<" in logos.badge_svg(tid("TB", 1998), 1998, "TB")
    assert "<script" not in logos.badge_svg(0, 1990, "<script>")


def test_fetched_once_then_kept(offline):
    one = logos.logo_svg(tid("MON", 1994), 1994, "MON")
    two = logos.logo_svg(tid("MON", 1994), 1994, "MON")
    assert one == two and one[1] == "commons"
    assert offline == [("commons", "Montreal Expos Cap Logo (1992 to 2004).svg")]
    logos._MEM.clear()                                           # a fresh process: from the database
    assert logos.logo_svg(tid("MON", 1994), 1994, "MON")[1] == "commons" and len(offline) == 1
    assert logos.logo_svg(tid("HOU", 2019), 2019, "HOU")[1] == "mlb"
    assert logos.logo_svg(tid("HOU", 1986), 1986, "HOU")[1] == "badge"    # badges never fetch
    assert len(offline) == 2


def test_refused_or_unsafe_logos_fall_back_to_the_badge(monkeypatch, offline):
    monkeypatch.setattr(logos, "_fetch_commons", lambda t: (None, "license not free: Fair use", False))
    svg, kind = logos.logo_svg(tid("BRO", 1955), 1955, "BRO")
    assert kind == "badge" and ">BRO<" in svg
    assert db.get_logo("commons:Brooklyn Dodgers Cap Logo (1949 to 1957).svg")["note"].startswith("license")
    logos._MEM.clear()
    db.forget_logos()
    monkeypatch.setattr(logos, "_fetch_mlb", lambda i: ('<svg onload="alert(1)"></svg>', "MLB", True))
    assert logos.logo_svg(tid("HOU", 2019), 2019, "HOU")[1] == "badge"
    assert db.get_logo(f"mlb:{TEAMS['HOU']['id']}")["note"] == "unsafe or too large"

    def boom(i):
        raise TimeoutError
    logos._MEM.clear()
    db.forget_logos()
    monkeypatch.setattr(logos, "_fetch_mlb", boom)
    assert logos.logo_svg(tid("NYY", 2019), 2019, "NYY")[1] == "badge"     # offline: badge, try again later


def test_card_face_points_at_the_era_logo():
    card = {"kind": "hitter", "name": "Test", "team": "MON", "year": 1994, "onbase": 10,
            "chart": {"SO": 20, "BB": 10, "1B": 20, "2B": 5, "3B": 1, "HR": 4, "GB out": 20, "PU out": 5,
                      "LD out": 5, "FB out (shallow)": 5, "FB out (medium)": 3, "FB out (deep)": 2},
            "mods": {}, "defense": [], "icons": []}
    face = card_face(card)
    assert face["logos"][0]["url"] == f"/logo/{TEAMS['MON']['id']}/1994.svg?t=MON"
    assert "mlbstatic" not in face["logo"]


def test_tries_each_candidate_and_wraps_gifs(monkeypatch, offline):
    """The Expos 1969-91 era lists two files: the first isn't usable, the second (a GIF) is."""
    tried = []

    def commons(title):
        tried.append(title)
        if title.endswith(".svg"):
            return None, "not on Commons", False
        return logos._wrap_raster(b"GIF89a-fake", "image/gif", 150, 100), "Wikimedia Commons, Public domain", True
    monkeypatch.setattr(logos, "_fetch_commons", commons)
    svg, kind = logos.logo_svg(tid("MON", 1985), 1985, "MON")
    assert kind == "commons" and tried == ["Montreal Expos Logo.svg", "Montreal Expos logo 150x100.gif"]
    assert 'viewBox="0 0 150 100"' in svg and "data:image/gif;base64," in svg and logos._safe(svg)
    logos.logo_svg(tid("MON", 1985), 1985, "MON")
    assert len(tried) == 2                                        # both answers kept
