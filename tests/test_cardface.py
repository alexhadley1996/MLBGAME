import os
os.environ.setdefault("DATA_MODE", "fixtures")
os.environ.setdefault("DATABASE_URL", "sqlite:///data/test_cardface.sqlite")

from showdown import fixtures
from showdown.baseline import build_baseline
from showdown.engine import build_hitter_card, build_pitcher_card
from webapp import db
from webapp.cardface import card_face, chart_rows, team_info, fmt_rating

db.init()


def _cards():
    league, hitters, pitchers = fixtures.load(2026)
    B = build_baseline(league)
    return {
        "h": build_hitter_card(hitters[0], B),
        "k": build_hitter_card(hitters[1], B),
        "p": build_pitcher_card(pitchers[0], B),
    }


def test_team_map_covers_thirty_clubs():
    ids = {team_info(a)["id"] for a in
           ["ARI", "ATL", "BAL", "BOS", "CHC", "CWS", "CIN", "CLE", "COL", "DET",
            "HOU", "KC", "LAA", "LAD", "MIA", "MIL", "MIN", "NYM", "NYY", "ATH",
            "PHI", "PIT", "SD", "SF", "SEA", "STL", "TB", "TEX", "TOR", "WSH"]}
    assert None not in ids and len(ids) == 30
    unk = team_info("XYZ")                      # a code no club ever used
    assert unk["id"] is None and unk["banner"]
    assert team_info("MON")["name"] == "Montreal Expos"


def test_hitter_face_layout():
    face = card_face(_cards()["h"], 683002)
    assert face["hitter"] and face["name"] == "GUNNAR HENDERSON"
    assert face["logo"] == "/logo/110/2026.svg?t=BAL"           # served by the site, matched to the season
    assert face["photo"].startswith("/photo/683002/2026/hitter")
    assert face["photo_focus"] in ("auto", "top", "center")
    assert "photo_style" in face
    assert all(len(row) <= 6 for row in face["rows"])
    labels = [c["label"] for row in face["rows"] for c in row]
    assert labels[0] == "BB" and labels[-1] == "HR"
    assert [z["field"] for z in face["spray"]] == ["LF", "LC", "CF", "RC", "RF"]
    left = [a["text"] for a in face["attrs"]]
    assert "SS" in left and any(t.startswith("RNG ") for t in left)
    assert any(t.startswith("STL ") for t in left)
    assert "+0" in " ".join(left) or any(t.endswith("+0") or "+0" in t for t in left)
    assert fmt_rating(0) == "+0"


def test_pitcher_face_has_compact_chart_rows_and_no_spray():
    face = card_face(_cards()["p"], 645261)
    assert not face["hitter"]
    assert face["spray"] == []
    assert len(face["rows"]) in (2, 3)
    assert all(len(row) <= 7 for row in face["rows"])
    assert sum(len(r) for r in face["rows"]) == len([v for v in _cards()["p"]["chart"].values() if v])
    assert any(t["name"] == "COMMAND" for t in face["traits"])
    left = [a["text"] for a in face["attrs"]]
    assert left[0] in ("SP", "RP", "P")
    assert any(x.startswith("HLD ") for x in left)


def test_kwan_lists_both_outfield_spots():
    face = card_face(_cards()["k"], 680757)
    left = [a["text"] for a in face["attrs"]]
    assert left.count("LF") == 1 and left.count("CF") == 1
    assert {t["name"] for t in face["traits"]} == {"CONTACT", "SLAP"}


def test_chart_rows_keep_roll_order():
    rows = chart_rows(_cards()["h"])
    flat = [c["range"] for row in rows for c in row]
    starts = [r.split("–")[0] for r in flat]
    assert starts == sorted(starts, key=lambda s: 100 if s == "00" else int(s))
