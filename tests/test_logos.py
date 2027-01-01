"""Corner logos match the card's season: its own era logo, else the closest logo the club has."""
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
        return FAKE, "Wikimedia Commons, Public domain", True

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


def test_each_sample_card_gets_the_right_logo():
    assert logos.source(tid("MON", 1994), 1994) == ("commons", "Montreal Expos Cap Logo (1992 to 2004).svg")
    assert logos.source(tid("WSH", 1994), 1994)[0] == "commons"          # same club under today's code
    assert logos.source(tid("BRO", 1955), 1955) == ("commons", "Brooklyn Dodgers Cap Logo (1949 to 1957).svg")
    assert logos.source(tid("HOU", 2019), 2019) == ("mlb", TEAMS["HOU"]["id"])
    assert logos.source(tid("SEA", 1969), 1969) == ("commons", "Seattle Pilots Cap Logo.svg")
    assert logos.source(tid("MIL", 1957), 1957) == ("commons", "Milwaukee Braves Cap Logo.svg")
    assert logos.source(tid("CAL", 1986), 1986) == ("commons", "California Angels logo (1972-1988).svg")
    # no logo of their own: the closest one the club has
    assert logos.source(tid("HOU", 1986), 1986) == ("mlb", TEAMS["HOU"]["id"])     # the only Astros logo
    assert logos.source(tid("TB", 1998), 1998)[0] == "mlb"
    assert logos.source(tid("HOU"), None)[0] == "mlb"                            # no season: today's look


def test_closest_logo_rules():
    # one from the same color era first
    assert logos.source(tid("KCA", 1961), 1961) == ("commons", "Kansas City Athletics Cap Logo (1955 to 1959).svg")
    assert logos.source(tid("KCA", 1963), 1963) == ("commons", "Kansas City Athletics Cap Logo (1965 to 1967).svg")
    assert logos.source(tid("SEA", 1988), 1988) == ("commons", "Seattle Mariners cap insignia 1977.gif")
    assert logos.source(tid("MIL", 1975), 1975) == ("mlb", TEAMS["MIL"]["id"])        # ball-and-glove, same era
    # within an era, the nearest season's logo
    assert logos.source(tid("CAL", 1965), 1965) == ("commons", "California Angels logo (1966-1970).svg")
    # else the nearest era, judged over the whole era (no switching mid-era)
    assert logos.source(tid("LAA", 1962), 1962) == ("commons", "California Angels logo (1966-1970).svg")
    padres_90s = {logos.source(tid("SD", y), y) for y in range(1991, 2004)}
    assert padres_90s == {("commons", "San Diego Padres Cap (1974 - 1984).svg")}
    assert logos.source(tid("SD", 2008), 2008)[0] == "mlb"
    assert not logos.is_own(tid("SD", 1995), 1995) and logos.is_own(tid("SD", 1980), 1980)


def test_every_era_season_gets_a_real_logo_choice():
    for team, start, end, *_ in CARD_COLOR_ERAS:
        for year in range(start, (end or 2026) + 1):
            c = logos.choices(TEAMS[team]["id"], year)
            assert c and ("mlb", TEAMS[team]["id"]) in c, f"{team} {year}"


def test_logo_eras_are_tidy():
    seen = {}
    for team, start, end, title in logos.CARD_LOGO_ERAS:
        files = () if title == logos.TODAY else (title,) if isinstance(title, str) else title
        assert team in TEAMS and start <= end and all(f.endswith((".svg", ".png", ".gif")) for f in files)
        for s2, e2 in seen.get(team, []):
            assert end < s2 or start > e2, f"{team} {start}-{end} overlaps {s2}-{e2}"
        seen.setdefault(team, []).append((start, end))
    assert set(logos.FOUNDED) <= set(TEAMS)


def test_badge_is_only_the_last_resort():
    svg = logos.badge_svg(tid("HOU", 1986), 1986, "HOU")
    assert "#C2501A" in svg and "#FDB827" in svg and ">HOU<" in svg          # era colors if ever needed
    assert ">MON<" in logos.badge_svg(tid("WSH", 1985), 1985, "WSH")
    assert "<script" not in logos.badge_svg(0, 1990, "<script>")
    assert logos.choices(None, 1990) == []                                  # unknown club: nothing to try


def test_fetched_once_then_kept(offline):
    one = logos.logo_svg(tid("MON", 1994), 1994, "MON")
    two = logos.logo_svg(tid("MON", 1994), 1994, "MON")
    assert one == two and one[1] == "commons"
    assert offline == [("commons", "Montreal Expos Cap Logo (1992 to 2004).svg")]
    logos._MEM.clear()                                           # a fresh process: from the database
    assert logos.logo_svg(tid("MON", 1994), 1994, "MON")[1] == "commons" and len(offline) == 1
    assert logos.logo_svg(tid("HOU", 1986), 1986, "HOU")[1] == "mlb"
    assert logos.logo_svg(tid("HOU", 2019), 2019, "HOU")[1] == "mlb"
    assert len(offline) == 2                                      # one Astros logo fetch for both


def test_refused_or_unsafe_logos_fall_through_to_the_next(monkeypatch, offline):
    monkeypatch.setattr(logos, "_fetch_commons", lambda t: (None, "license not free: Fair use", False))
    svg, kind = logos.logo_svg(tid("BRO", 1955), 1955, "BRO")
    assert kind == "mlb"                                         # both Brooklyn files refused: today's logo
    assert db.get_logo("commons:Brooklyn Dodgers Cap Logo (1949 to 1957).svg")["note"].startswith("license")
    logos._MEM.clear()
    db.forget_logos()
    monkeypatch.setattr(logos, "_fetch_mlb", lambda i: ('<svg onload="alert(1)"></svg>', "MLB", True))
    assert logos.logo_svg(tid("HOU", 2019), 2019, "HOU")[1] == "badge"    # nothing usable at all
    assert db.get_logo(f"mlb:{TEAMS['HOU']['id']}")["note"] == "unsafe or too large"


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


def test_card_face_points_at_the_era_logo():
    card = {"kind": "hitter", "name": "Test", "team": "MON", "year": 1994, "onbase": 10,
            "chart": {"SO": 20, "BB": 10, "1B": 20, "2B": 5, "3B": 1, "HR": 4, "GB out": 20, "PU out": 5,
                      "LD out": 5, "FB out (shallow)": 5, "FB out (medium)": 3, "FB out (deep)": 2},
            "mods": {}, "defense": [], "icons": []}
    face = card_face(card)
    assert face["logos"][0]["url"] == f"/logo/{TEAMS['MON']['id']}/1994.svg?t=MON"
    assert "mlbstatic" not in face["logo"]
