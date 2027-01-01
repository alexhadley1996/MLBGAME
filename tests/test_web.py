import json
import os
os.environ["DATA_MODE"] = "fixtures"
os.environ["SETUP_CODE"] = "batter-up"
os.environ["DATABASE_URL"] = "sqlite:///data/test_web.sqlite"
if os.path.exists("data/test_web.sqlite"):
    os.remove("data/test_web.sqlite")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from webapp import db
# Other test modules may import db first with the default SQLite URL.
db.URL = os.environ["DATABASE_URL"]
db.engine = create_engine(db.URL, pool_pre_ping=True, future=True)
from webapp.app import app
db.init()

c = TestClient(app)


def test_flow():
    assert c.get("/", follow_redirects=False).headers["location"] == "/login"
    assert c.get("/login", follow_redirects=False).headers["location"] == "/setup"
    bad = c.post("/setup", data={"code": "nope", "username": "a", "password": "password123"})
    assert "match SETUP_CODE" in bad.text
    r = c.post("/setup", data={"code": "batter-up", "username": "Alex", "password": "password123"},
               follow_redirects=False)
    assert r.headers["location"] == "/"
    assert "Gunnar Henderson" in c.get("/?q=gunnar").text
    card = c.get("/card?mlbam=683002&year=2026&kind=hitter")
    assert card.status_code == 200 and "On-Base" in card.text and "How this card plays" in card.text
    assert "GUNNAR HENDERSON" in card.text and "sd-namebar" in card.text and "sd-spray" in card.text
    pit = c.get("/card?mlbam=645261&year=2026&kind=pitcher")
    assert "Control" in pit.text and "SANDY ALCANTARA" in pit.text and "COMMAND" in pit.text
    assert "sd-spray" not in pit.text
    # no card type given: the site works it out, and the switcher is on the page
    auto = c.get("/card?mlbam=645261&year=2026").text
    assert "CONTROL" in auto.upper() and 'id="sw-year"' in auto and 'value="pitcher" selected' in auto
    assert 'value="hitter" selected' in c.get("/card?mlbam=683002&year=2026").text
    # built cards are saved and reused; a card-math change retires them
    from webapp import db, cardstore
    assert db.get_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION)
    assert db.built_kinds(645261, 2026, "small_sample", cardstore.VERSION) == ["pitcher"]
    assert db.get_built("hitter", 683002, 2026, "small_sample", "other") is None
    admin = c.get("/admin").text
    assert "Ready-made cards" in admin and "Build cards for this season" in admin and "Everyone who played" in admin
    assert "No card" in c.get("/card?mlbam=683002&year=1990&kind=hitter").text
    r = c.post("/collection", data={"mlbam": 683002, "year": 2026, "kind": "hitter",
                                    "regression": "small_sample"}, follow_redirects=False)
    saved = c.get(r.headers["location"])
    assert "Saved by alex" in saved.text
    assert "Gunnar Henderson" in c.get("/collection").text
    assert "Added brother" in c.post("/admin/users", data={"username": "Brother",
                                                           "password": "brother123"}).text
    csv = "Name,Season,PA,wRC+,PlayerId,MLBAMID\nGunnar Henderson,2026,702,101,26289,683002\n"
    assert "1 players rows saved" in c.post("/uploads", files={"files": ("fg.csv", csv, "text/csv")}).text
    c.post("/logout")
    assert c.get("/collection", follow_redirects=False).status_code == 303
    assert "wrong" in c.post("/login", data={"username": "brother", "password": "x"}).text
    assert c.post("/login", data={"username": "brother", "password": "brother123"},
                  follow_redirects=False).status_code == 303


def test_search_forgives_typos():
    from showdown import players
    assert players.search("Rustchman")[0]["last"] == "Rutschman"
    assert players.search("jd martinez")[0]["last"] == "Martinez"
    assert players.search("henderson")[0]["first"]




def test_regulars_list():
    from webapp import cardstore
    def fake(url):
        if "group=hitting" in url:
            return {"stats": [{"splits": [
                {"player": {"id": 1, "fullName": "Star"}, "stat": {"plateAppearances": 650}, "team": {"id": 1}},
                {"player": {"id": 2, "fullName": "Bench"}, "stat": {"plateAppearances": 120}, "team": {"id": 1}},
                # traded: two team rows add up past 300
                {"player": {"id": 3, "fullName": "Traded"}, "stat": {"plateAppearances": 200}, "team": {"id": 1}},
                {"player": {"id": 3, "fullName": "Traded"}, "stat": {"plateAppearances": 150}, "team": {"id": 2}},
            ]}]}
        return {"stats": [{"splits": [
            {"player": {"id": 9, "fullName": "Ace"}, "stat": {"inningsPitched": "190.1"}, "team": {"id": 1}},
            {"player": {"id": 8, "fullName": "Mop"}, "stat": {"inningsPitched": "40.0"}, "team": {"id": 1}},
            {"player": {"id": 7, "fullName": "Closer"}, "team": {"id": 1},
             "stat": {"inningsPitched": "62.2", "gamesStarted": 0, "gamesPitched": 65}},
            {"player": {"id": 6, "fullName": "Spot Starter"}, "team": {"id": 1},
             "stat": {"inningsPitched": "60.0", "gamesStarted": 12, "gamesPitched": 14}},
        ]}]}
    got = cardstore.regulars(2026, 300, 80, fetch=fake)
    assert got == [("hitter", 1, "Star"), ("hitter", 3, "Traded"), ("pitcher", 9, "Ace"),
                   ("pitcher", 7, "Closer")]
    # Everyone who played: every hitter with a PA and every pitcher with an out,
    # biggest workloads first; position players who pitched are left out.
    def fake_all(url):
        d = fake(url)
        rows = d["stats"][0]["splits"]
        if "group=pitching" in url:
            rows.append({"player": {"id": 3, "fullName": "Traded"}, "stat": {"inningsPitched": "1.0"},
                         "team": {"id": 1}, "position": {"abbreviation": "SS"}})
            rows.append({"player": {"id": 5, "fullName": "Cup of Coffee"}, "stat": {"inningsPitched": "0.1"},
                         "team": {"id": 1}, "position": {"abbreviation": "P"}})
        return d
    every = cardstore.regulars(2026, 300, 80, fetch=fake_all, everyone=True)
    assert [x[1] for x in every if x[0] == "hitter"] == [1, 3, 2]
    # Pitchers who batted get hitting cards only when asked for, in any season.
    def fake_2001(url):
        d = fake_all(url)
        if "group=hitting" in url:
            d["stats"][0]["splits"].append({"player": {"id": 9, "fullName": "Ace"}, "team": {"id": 1},
                                            "stat": {"plateAppearances": 70}, "position": {"abbreviation": "P"}})
        return d
    assert ("hitter", 9, "Ace") not in cardstore.regulars(2001, 300, 80, fetch=fake_2001, everyone=True)
    assert ("hitter", 9, "Ace") in cardstore.regulars(2001, 300, 80, fetch=fake_2001, everyone=True,
                                                     pitchers_hitting=True)
    assert [x[1] for x in every if x[0] == "pitcher"] == [9, 7, 6, 8, 5]


def test_prebuild_runs_in_background(monkeypatch):
    import time
    from webapp import cardstore, db
    monkeypatch.setattr(cardstore, "regulars", lambda *a, **k: [
        ("hitter", 683002, "Gunnar Henderson"), ("pitcher", 645261, "Sandy Alcantara"),
        ("hitter", 1, "Nobody")])
    db.clear_built()
    assert c.post("/admin/prebuild", data={"year": 2026}).status_code == 403   # not the admin
    c.post("/logout")
    c.post("/login", data={"username": "alex", "password": "password123"})
    r = c.post("/admin/prebuild", data={"year": 2026}, follow_redirects=False)
    assert r.status_code == 303
    for _ in range(100):
        if not cardstore.STATE["running"]:
            break
        time.sleep(0.05)
    st = cardstore.STATE
    assert (st["total"], st["built"], len(st["failed"])) == (3, 2, 1)
    assert st["photos"] + st["no_photo"] == 0          # no automatic photo search any more
    assert db.get_job("prebuild") is None               # finished: nothing to resume
    assert db.built_count(2026, cardstore.VERSION) == 2
    assert "2 built" in c.get("/admin").text
    # a restart in the middle of a run picks it back up, skipping finished cards
    db.set_job("prebuild", {"year": 2026})
    from webapp import app as appmod
    appmod.RESUME_DELAY_SECONDS = 0
    before = cardstore.STATE["finished"]
    appmod.resume_prebuild()
    for _ in range(200):
        if cardstore.STATE["finished"] != before and not cardstore.STATE["running"]:
            break
        time.sleep(0.05)
    assert (cardstore.STATE["skipped"], cardstore.STATE["built"]) == (2, 0)
    assert db.get_job("prebuild") is None
    assert "0 built, 2 already ready" in c.get("/admin").text


def test_prebuild_queue(monkeypatch):
    import time
    from webapp import cardstore, db
    from webapp import app as appmod
    c.post("/login", data={"username": "alex", "password": "password123"})
    seen = []

    def slow_list(year, *a, **k):
        seen.append(year)
        time.sleep(0.4)
        return [("hitter", 683002, "Gunnar Henderson")]
    monkeypatch.setattr(cardstore, "regulars", slow_list)
    for _ in range(100):
        if not cardstore.STATE["running"]:
            break
        time.sleep(0.05)
    assert c.post("/admin/prebuild", data={"year": 2026, "who": "everyone"}, follow_redirects=False).status_code == 303
    r = c.post("/admin/prebuild", data={"year": 2001, "who": "everyone"})       # busy: queued
    assert "2001 is queued" in r.text and "Up next:" in r.text
    assert [x["year"] for x in appmod._queue()] == [2001]
    for _ in range(200):
        if seen == [2026, 2001] and not cardstore.STATE["running"]:
            break
        time.sleep(0.05)
    assert seen == [2026, 2001] and cardstore.STATE["year"] == 2001 and cardstore.STATE["everyone"]
    assert appmod._queue() == []


def _jpeg_bytes():
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (80, 120), (20, 80, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def test_card_photos_persist_on_card_and_collection():
    c.post("/login", data={"username": "alex", "password": "password123"})
    card = c.get("/card?mlbam=683002&year=2026&kind=hitter")
    assert card.status_code == 200
    assert "Change photo" in card.text
    assert "/photo/683002/2026/hitter" in card.text
    assert "team=BAL" in card.text

    bad = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "url",
        "url": "javascript:alert(1)", "next": "/card?mlbam=683002&year=2026&kind=hitter",
    }, follow_redirects=True)
    assert "http://" in bad.text or "https://" in bad.text

    saved = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "url",
        "url": "https://example.com/gunnar.jpg",
        "next": "/card?mlbam=683002&year=2026&kind=hitter",
    }, follow_redirects=False)
    assert saved.status_code == 303
    page = c.get("/card?mlbam=683002&year=2026&kind=hitter")
    assert "Remove this photo" in page.text
    photo = c.get("/photo/683002/2026/hitter", follow_redirects=False)
    assert photo.status_code == 302
    assert photo.headers["location"] == "https://example.com/gunnar.jpg"

    up = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "upload",
        "next": "/card?mlbam=683002&year=2026&kind=hitter",
    }, files={"file": ("shot.jpg", _jpeg_bytes(), "image/jpeg")},
       follow_redirects=False)
    assert up.status_code == 303
    served = c.get("/photo/683002/2026/hitter")
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("image/")
    assert served.content[:3] == b"\xff\xd8\xff"

    r = c.post("/collection", data={"mlbam": 683002, "year": 2026, "kind": "hitter",
                                    "regression": "small_sample"}, follow_redirects=False)
    cid = r.headers["location"].split("/collection/")[1].split("?")[0]
    saved_page = c.get(f"/collection/{cid}")
    assert "/photo/683002/2026/hitter" in saved_page.text
    grid = c.get("/collection")
    assert "/photo/683002/2026/hitter" in grid.text
    assert "sd-photo" in grid.text

    reset = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "reset",
        "next": f"/collection/{cid}",
    }, follow_redirects=True)
    assert "Change photo" in reset.text
    missing = c.get("/photo/683002/2026/hitter", follow_redirects=False)
    # no photo: a clean silhouette, never a guess
    assert missing.status_code == 200 and missing.headers["content-type"].startswith("image/svg")

    focus = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "focus",
        "focus": "center", "next": "/card?mlbam=683002&year=2026&kind=hitter",
    }, follow_redirects=True)
    assert "sd-photo-center" in focus.text
    auto = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "focus",
        "focus": "auto", "next": "/card?mlbam=683002&year=2026&kind=hitter",
    }, follow_redirects=True)
    assert "sd-photo-auto" in auto.text
    framed = c.get("/card/photo/framing?mlbam=683002&year=2026&kind=hitter&team=BAL")
    assert framed.status_code == 200
    assert framed.json()["mode"] in ("auto", "top", "center")


def test_card_html_does_not_run_photo_lookup(monkeypatch):
    from webapp import photos
    c.post("/login", data={"username": "alex", "password": "password123"})
    calls = []

    orig = photos.lookup

    def wrapped(*a, **k):
        calls.append((a, k))
        if k.get("fetch", True):
            raise AssertionError("card HTML render ran a blocking photo lookup")
        return orig(*a, **k)

    monkeypatch.setattr(photos, "lookup", wrapped)
    card = c.get("/card?mlbam=683002&year=2026&kind=hitter")
    assert card.status_code == 200
    assert "Change photo" in card.text
    grid = c.get("/collection")
    assert grid.status_code == 200
    assert calls == []            # automatic photo search is off: no lookups at all
    photo = c.get("/photo/683002/2026/hitter?team=BAL", follow_redirects=False)
    assert photo.headers["content-type"].startswith("image/svg") and calls == []


def test_photo_candidates_endpoint_stays_offline_in_fixtures():
    c.post("/login", data={"username": "alex", "password": "password123"})
    r = c.get("/card/photo/candidates?mlbam=683002&year=2026&kind=hitter&team=BAL")
    assert r.status_code == 200
    data = r.json()
    assert data["offline"] is True
    assert data["candidates"] == []
    missing = c.get("/photo/683002/2026/hitter?team=BAL", follow_redirects=False)
    assert missing.status_code == 200 and missing.headers["content-type"].startswith("image/svg")


def test_bad_photo_upload_is_rejected():
    c.post("/login", data={"username": "alex", "password": "password123"})
    r = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "upload",
        "next": "/card?mlbam=683002&year=2026&kind=hitter",
    }, files={"file": ("notes.txt", b"not-an-image", "text/plain")},
       follow_redirects=True)
    assert "JPEG" in r.text or "photo" in r.text.lower()




def test_season_page():
    from webapp import db, cardstore
    c.post("/login", data={"username": "alex", "password": "password123"})
    c.get("/card?mlbam=683002&year=2026&kind=hitter")
    c.get("/card?mlbam=645261&year=2026&kind=pitcher")
    page = c.get("/season?year=2026").text
    assert "2026 cards" in page and "Gunnar Henderson" in page and "Sandy Alcantara" in page
    assert page.index("Gunnar Henderson") < page.index("Sandy Alcantara")   # hitters first
    only_p = c.get("/season?year=2026&show=pitcher").text
    assert "Sandy Alcantara" in only_p and "Gunnar Henderson" not in only_p
    assert "Gunnar Henderson" in c.get("/season?year=2026&pos=SS").text
    assert "No ready-made cards for 1950" in c.get("/season?year=1950").text


def test_rebuild_card_and_force_build(monkeypatch):
    import time
    from webapp import cardstore, db
    c.post("/login", data={"username": "alex", "password": "password123"})
    page = c.get("/card?mlbam=683002&year=2026&kind=hitter").text
    assert "Rebuild card" in page
    # mark the saved card so we can see it get replaced
    db.put_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION, '{"name": "STALE"}')
    r = c.post("/card/rebuild", data={"mlbam": 683002, "year": 2026, "kind": "hitter",
                                      "regression": "small_sample"}, follow_redirects=False)
    assert r.status_code == 303 and "rebuilt=1" in r.headers["location"]
    assert "STALE" not in db.get_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION)
    assert "Rebuilt from the latest data" in c.get(r.headers["location"]).text
    # whole-season rebuild replaces cards that were already ready
    monkeypatch.setattr(cardstore, "regulars", lambda *a, **k: [("hitter", 683002, "Gunnar Henderson")])
    db.put_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION, '{"name": "STALE"}')
    assert c.post("/admin/prebuild", data={"year": 2026, "force": "1"},
                  follow_redirects=False).status_code == 303
    for _ in range(100):
        if not cardstore.STATE["running"]:
            break
        time.sleep(0.05)
    assert cardstore.STATE["built"] == 1
    assert "STALE" not in db.get_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION)

def test_print_sheet_routes():
    import re
    from webapp import db

    # Unauthenticated /print redirects to login
    c.post("/logout")
    assert c.get("/print", follow_redirects=False).status_code == 303

    # Log back in as alex
    c.post("/login", data={"username": "alex", "password": "password123"})

    # Ensure we have at least two saved cards (Gunnar Henderson + Sandy Alcantara)
    r1 = c.post("/collection", data={"mlbam": 683002, "year": 2026, "kind": "hitter",
                                     "regression": "small_sample"}, follow_redirects=False)
    cid1 = int(r1.headers["location"].split("/collection/")[1].split("?")[0])
    r2 = c.post("/collection", data={"mlbam": 645261, "year": 2026, "kind": "pitcher",
                                     "regression": "small_sample"}, follow_redirects=False)
    cid2 = int(r2.headers["location"].split("/collection/")[1].split("?")[0])

    # Collection page links to /print and has selection checkboxes
    coll = c.get("/collection")
    assert coll.status_code == 200
    assert 'href="/print"' in coll.text
    assert 'class="collection-check"' in coll.text

    # Saved card page links to /print?ids=<id>
    card_pg = c.get(f"/collection/{cid1}")
    assert f"/print?ids={cid1}" in card_pg.text

    # Default 9-up Letter with mirrored backs and cut marks
    l9 = c.get("/print?layout=letter9&backs=1&cuts=1")
    assert l9.status_code == 200
    assert "size: 8.5in 11in;" in l9.text
    assert 'data-side="front"' in l9.text
    assert 'data-side="back"' in l9.text
    assert "/static/images/diamond-dice-card-back.png" in l9.text
    assert '<svg class="print-cut-marks"' in l9.text
    assert "GUNNAR HENDERSON" in l9.text and "SANDY ALCANTARA" in l9.text

    # Single-sided without cut marks
    single = c.get("/print?layout=letter9&backs=0&cuts=0")
    assert single.status_code == 200
    assert 'data-side="front"' in single.text
    assert 'data-side="back"' not in single.text
    assert '<svg class="print-cut-marks"' not in single.text

    # 19-up Tabloid with copies=6 (hits rotated slots 8, 9, 10!)
    t19 = c.get(f"/print?layout=tabloid19&backs=1&ids={cid1},{cid2}&copies=6")
    assert t19.status_code == 200
    assert "size: 11in 17in;" in t19.text
    assert "print-slot-rot-ccw" in t19.text and 'data-angle="-90"' in t19.text
    assert "print-slot-rot-cw" in t19.text and 'data-angle="90"' in t19.text

    # Filter by selected card ID only
    only1 = c.get(f"/print?ids={cid1}&backs=0")
    assert only1.status_code == 200
    assert "GUNNAR HENDERSON" in only1.text
    assert "SANDY ALCANTARA" not in only1.text
    assert len(re.findall(r'data-slot-index="', only1.text)) == 1

    # Empty state when filter matches nothing
    empty = c.get("/print?ids=999999")
    assert empty.status_code == 200
    assert "No cards ready to print" in empty.text

    # /collection/print redirects cleanly preserving query string
    redir = c.get("/collection/print?layout=tabloid19", follow_redirects=False)
    assert redir.status_code == 307
    assert redir.headers["location"] == "/print?layout=tabloid19"


def test_fast_mode_skips_bref_only_for_that_build():
    import threading
    from showdown import config as C
    from webapp import cardstore
    sw = cardstore.install_switch()
    if not sw.on:
        return                                  # B-Ref switched off for the whole site
    seen = {}
    def worker():
        with cardstore.fast_mode(True):
            seen["inside"] = bool(C.BREF_ENABLED)
    t = threading.Thread(target=worker); t.start(); t.join()
    assert seen["inside"] is False and bool(C.BREF_ENABLED) is True   # other threads unaffected
    with cardstore.fast_mode(True):
        assert not C.BREF_ENABLED
    assert C.BREF_ENABLED
    r = c.post("/card/rebuild", data={"mlbam": 683002, "year": 2026, "kind": "hitter",
                                      "regression": "small_sample", "speed": "fast"})
    assert "built fast" in r.text.lower() or r.status_code == 200
    assert "Rebuild fast" in c.get("/card?mlbam=683002&year=2026&kind=hitter").text


def test_two_team_logos(monkeypatch):
    from webapp import app as appmod, cardstore, db
    from showdown.sources import mlb_statsapi as mlb
    monkeypatch.setattr(appmod.assemble, "fixtures_mode", lambda: False)
    monkeypatch.setattr(mlb, "season_splits", lambda *a: [
        {"stat": {"plateAppearances": 600}},                               # season total
        {"team": {"id": 147}, "stat": {"plateAppearances": 250}},
        {"team": {"id": 110}, "stat": {"plateAppearances": 350}},
        {"team": {"id": 111}, "stat": {"plateAppearances": 20}}])
    monkeypatch.setattr(mlb, "teams", lambda y: {110: {"abbr": "BAL"}, 147: {"abbr": "NYY"},
                                                 111: {"abbr": "BOS"}})
    assert appmod._teams(1, 2026, "hitter") == ["BAL", "NYY"]            # most time first, max 2
    monkeypatch.undo()
    c.post("/login", data={"username": "alex", "password": "password123"})
    saved = json.loads(db.get_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION)
                       or c.get("/card?mlbam=683002&year=2026&kind=hitter") and
                       db.get_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION))
    saved["teams"] = ["BAL", "NYY"]
    db.put_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION, json.dumps(saved))
    page = c.get("/card?mlbam=683002&year=2026&kind=hitter").text
    assert page.count('class="sd-logo') >= 2 and "sd-logo-2" in page and "BAL / NYY" in page


def test_bref_upload_page():
    c.post("/login", data={"username": "alex", "password": "password123"})
    page = c.get("/uploads?year=2014").text
    assert "Baseball Reference season tables" in page and "2014-baserunning-batting.shtml" in page
    csvt = ("Rk,Player,Age,Team,Lg,PA,ROE,XI,SB,CS,SB%,XBT%,Player-additional\n"
            "1,Ian Kinsler,32,DET,AL,726,7,0,15,7,68%,48%,kinslia01\n")
    r = c.post("/uploads/bref", data={"year": 2014, "pasted": csvt})
    assert "Baserunning (batting) for 2014, 1 players" in r.text
    from webapp import db
    st = db.Store()
    assert st.bref_has(2014, "bat_baserunning") and st.bref(2014, "bat_baserunning", "kinslia01")["ROE"] == 7
    assert db.bref_summary()[2014]["bat_baserunning"] == 1
    assert "not a Baseball Reference table" in c.post("/uploads/bref", data={"year": 2014, "pasted": "a,b\n1,2"}).text


def test_picked_photo_goes_into_library(monkeypatch):
    from webapp import photos, db
    c.post("/login", data={"username": "alex", "password": "password123"})
    monkeypatch.setattr(photos, "_fetch_bytes", lambda url, **k: (_jpeg_bytes(), "image/jpeg", ""))
    r = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "url", "team": "BAL",
        "url": "https://upload.wikimedia.org/gunnar.jpg",
        "next": "/card?mlbam=683002&year=2026&kind=hitter"}, follow_redirects=True)
    assert "photo library" in r.text
    row = db.library_best(683002, 2026, "BAL")
    assert row and row["credit"] == "https://upload.wikimedia.org/gunnar.jpg" and row["season"] == 2026
    served = c.get("/photo/683002/2026/hitter?team=BAL")
    assert served.status_code == 200 and served.content[:3] == b"\xff\xd8\xff"
    again = c.get("/photo/683002/2026/hitter?team=BAL", headers={"If-None-Match": served.headers["etag"]})
    assert again.status_code == 304
    # the same player's 2024 card reuses it (closest season on file)
    assert c.get("/photo/683002/2023/hitter?team=BAL").content[:3] == b"\xff\xd8\xff"
    page = c.get("/card?mlbam=683002&year=2026&kind=hitter").text
    assert "Using your photo library" in page and "Search for a photo" in page
    reset = c.post("/card/photo", data={
        "mlbam": 683002, "year": 2026, "kind": "hitter", "action": "reset", "team": "BAL",
        "next": "/card?mlbam=683002&year=2026&kind=hitter"}, follow_redirects=True)
    assert db.library_best(683002, 2026, "BAL") is None
    assert c.get("/card/photo/search?q=Gunnar+Henderson").json()["candidates"] == []   # offline in tests


def test_search_goes_straight_to_the_card():
    c.post("/login", data={"username": "alex", "password": "password123"})
    r = c.get("/?q=Ken+Griffey+1997", follow_redirects=False)        # Sr.'s career ended in 1991
    assert r.status_code == 303 and r.headers["location"] == "/card?mlbam=115135&year=1997"
    r = c.get("/?q=Adley+Rutschman", follow_redirects=False)            # exact name: straight there
    assert r.status_code == 303 and "mlbam=668939" in r.headers["location"]
    typo = c.get("/?q=Rustchman", follow_redirects=False)               # a guess: show the choices
    assert typo.status_code == 200 and "mlbam=668939" in typo.text
    both = c.get("/?q=Ken+Griffey", follow_redirects=False)             # father and son: choose
    assert both.status_code == 200 and both.text.count('class="who"') >= 2
    assert "/card?mlbam=115135&amp;year=2010" in both.text              # name links to latest card
    assert c.get("/?q=Ken+Griffey+1997&all=1", follow_redirects=False).status_code == 200
    sugg = c.get("/api/players?q=griffey 1997").json()["players"]
    assert sugg and sugg[0]["url"] == "/card?mlbam=115135&year=1997"


def test_season_columns_sort():
    import re as _re
    c.post("/login", data={"username": "alex", "password": "password123"})
    for m, k in ((683002, "hitter"), (680757, "hitter"), (645261, "pitcher")):
        c.get(f"/card?mlbam={m}&year=2026&kind={k}")
    names = lambda html: _re.findall(r'class="name"><a href="[^"]+">([^<]+)</a>', html)
    by_name = names(c.get("/season?year=2026&sort=name").text)
    assert by_name == sorted(by_name, key=lambda n: n.split()[-1])
    assert names(c.get("/season?year=2026&sort=name&dir=desc").text) == by_name[::-1]
    page = c.get("/season?year=2026&sort=rating").text
    assert 'aria-sort="descending"' in page and "sort=rating&amp;dir=asc" in page   # next tap flips
    hitters = names(c.get("/season?year=2026&show=hitter&sort=rating").text)
    assert hitters == names(c.get("/season?year=2026&show=hitter&sort=rating&dir=asc").text)[::-1] or len(hitters) < 2


def test_admin_salary_upload():
    c.post("/login", data={"username": "alex", "password": "password123"})
    r = c.post("/admin/salaries", files={"file": ("s.csv", b"mlbam,year,salary\n999001,2026,1000000\n999002,2026,2500000\n", "text/csv")})
    assert r.status_code == 200 and "Saved 2 salaries for 2026" in r.text
    assert "2026 (2)" in c.get("/admin").text
    bad = c.post("/admin/salaries", files={"file": ("s.csv", b"who,when\n1,2\n", "text/csv")})
    assert "needs columns mlbam, year and salary" in bad.text


def test_rules_page():
    c.post("/login", data={"username": "alex", "password": "password123"})
    r = c.get("/rules")
    assert r.status_code == 200
    for text in ("Rules of the game", "Advantage roll", "Pitcher fatigue", "triple everything", "Provisional", "Based on"):
        assert text in r.text
    assert 'href="/rules"' in r.text
    # Both versions are on the page; the switch starts on Manager unless ?v=dice.
    assert "Two ways to play" in r.text and 'class="v-dice' in r.text and 'class="v-manager' in r.text
    assert 'id="ver-m" value="manager" checked' in r.text
    assert 'id="ver-d" value="dice" checked' in c.get("/rules?v=dice").text


def test_ratings_page_and_card_breakdown():
    c.post("/login", data={"username": "alex", "password": "password123"})
    r = c.get("/ratings")
    assert r.status_code == 200
    for text in ("How the ratings are built", "On-Base = 10 + (wRC+ − 100) ÷ 16", "Control = 3 + (100 − FIP-) ÷ 15", "220 or higher",
                 "Outs Above Average", "Where the numbers come from"):
        assert text in r.text
    assert 'href="/ratings"' in c.get("/rules").text
    h = c.get("/card?mlbam=683002&year=2026&kind=hitter").text
    assert "How this card was built" in h and "10 + (" in h and "RUN " in h and "Defense at" in h
    p = c.get("/card?mlbam=645261&year=2026&kind=pitcher").text
    assert "3 + (100 − " in p and "per start" in p and "HLD" in p


def test_browse_all_seasons(monkeypatch):
    import json as _json
    from webapp import db, cardstore
    from webapp import app as appmod
    c.post("/login", data={"username": "alex", "password": "password123"})
    c.get("/card?mlbam=683002&year=2026&kind=hitter")          # makes sure a 2026 card is saved
    card = _json.loads(db.get_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION))
    old = dict(card, year=2001, name="Ichirö Test", team="SEA")
    db.put_built("hitter", 999001, 2001, "small_sample", cardstore.VERSION, _json.dumps(old))
    r = c.get("/season?year=all")
    assert "Cards from every season" in r.text and ">Season" in r.text
    assert "Gunnar Henderson" in r.text and "Ichirö Test" in r.text and "<td>2001</td>" in r.text
    r = c.get("/season?year=all&q=ichiro")                     # accents don't matter
    assert "Ichirö Test" in r.text and "Gunnar Henderson" not in r.text
    assert "Ichirö Test" not in c.get("/season?year=2026").text
    monkeypatch.setattr(appmod, "SEASON_PAGE", 1)
    r = c.get("/season?year=all&n=1")
    assert "showing the first 1" in r.text and "Show 1 more" in r.text


def test_compare_two_cards():
    from showdown.matchup import p_hitter
    c.post("/login", data={"username": "alex", "password": "password123"})
    empty = c.get("/compare")
    assert empty.status_code == 200 and "Pick the first card" in empty.text
    # one card picked: the other slot asks for a player
    one = c.get("/compare?a=683002-2026-hitter")
    assert "Gunnar Henderson" in one.text and "Pick a card" in one.text and 'name="side" value="b"' in one.text
    # a search that finds one player fills the empty slot
    several = c.get("/compare?a=683002-2026-hitter&q=Alcantara")
    assert "Kevin Alcántara" in several.text and "b=645261-" in several.text
    r = c.get("/compare?a=683002-2026-hitter&q=Sandy+Alcantara+2026", follow_redirects=False)
    assert r.status_code == 303 and "b=645261-" in r.headers["location"] and "a=683002-2026-hitter" in r.headers["location"]
    # two hitters: ratings, real season and chart lined up, better number marked
    two = c.get("/compare?a=683002-2026-hitter&b=680757-2026-hitter")
    assert "Gunnar Henderson" in two.text and "Steven Kwan" in two.text
    for label in ("Card ratings", "Real season, park-adjusted", "Chart: slots out of 100", "On-Base", "wOBA", "Asterisk plays"):
        assert label in two.text
    assert "cmp-lead" in two.text and "When " not in two.text
    assert 'href="/compare?a=680757-2026-hitter&amp;b=683002-2026-hitter"' in two.text   # swap sides
    # hitter against pitcher: how the matchup plays out
    vs = c.get("/compare?a=683002-2026-hitter&b=645261-2026-pitcher")
    assert "When Gunnar Henderson faces Sandy Alcantara" in vs.text and "advantage rolls" in vs.text
    from webapp import db, cardstore
    import json as _json
    h = _json.loads(db.get_built("hitter", 683002, 2026, "small_sample", cardstore.VERSION))
    p = _json.loads(db.get_built("pitcher", 645261, 2026, "small_sample", cardstore.VERSION))
    wins = round(p_hitter(h["onbase"], p["control"]) * 20)
    assert f"on {wins} of 20 advantage rolls" in vs.text
    # checked rows in the card browser open the comparison
    r = c.get("/compare?pick=683002-2026-hitter&pick=680757-2026-hitter", follow_redirects=False)
    assert r.headers["location"] == "/compare?a=683002-2026-hitter&b=680757-2026-hitter"
    assert 'name="pick" value="683002-2026-hitter"' in c.get("/season?year=2026").text
    # entry points and bad links
    assert "/compare?a=683002-2026-hitter" in c.get("/card?mlbam=683002&year=2026&kind=hitter").text
    assert "name a card. Pick a player" in c.get("/compare?a=nonsense").text


def test_sims_pages():
    import json as _json, time as _time
    from webapp import db, cardstore, simjob, simdata
    from tests.simleague import make_teams
    c.post("/login", data={"username": "alex", "password": "password123"})
    teams, cards = make_teams(2, year=1999)
    for (kind, m), card in cards.items():
        db.put_built(kind, m, 1999, "small_sample", cardstore.VERSION, _json.dumps(card))
    simdata.forget()
    hub = c.get("/sims?ay=1999&hy=1999")
    assert hub.status_code == 200 and "Play a game" in hub.text and "Sim a season" in hub.text
    assert 'value="T0"' in hub.text and 'value="T1"' in hub.text and "Staff ace" in hub.text
    assert 'href="/sims"' in c.get("/").text                                 # in the menu
    # one game: a seed is added so the link replays the same game
    r = c.get("/sims/game?ay=1999&at=T0&hy=1999&ht=T1", follow_redirects=False)
    assert r.status_code == 303 and "seed=" in r.headers["location"]
    g1 = c.get(r.headers["location"])
    g2 = c.get(r.headers["location"])
    assert g1.status_code == 200 and "1999 T0 at 1999 T1" in g1.text and "Final" in g1.text
    assert "Scoring plays" in g1.text or "Final" in g1.text
    import re
    score = lambda html: re.findall(r'<span class="plate-sm">(\d+)</span>', html)
    assert score(g1.text) == score(g2.text) and len(score(g1.text)) == 2
    assert "Play it again" in g1.text and "Swap home and away" in g1.text
    # pick a starter
    sp = next(m for (kind, m), card in cards.items() if kind == "pitcher" and card["name"] == "T1 Pitcher3")
    g3 = c.get(f"/sims/game?ay=1999&at=T0&hy=1999&ht=T1&hsp={sp}&seed=5")
    assert "T1 Pitcher3" in g3.text.split("Pitching")[2]
    # a season, in the background
    r = c.post("/sims/season", data={"year": "1999", "games": "40"}, follow_redirects=False)
    assert r.status_code == 303 and "/sims/season/" in r.headers["location"]
    url = r.headers["location"]
    for _ in range(300):
        if not simjob.STATE["running"]:
            break
        _time.sleep(0.1)
    season = c.get(url)
    assert season.status_code == 200 and "Standings" in season.text and "League leaders" in season.text, season.text[:3000]
    assert "T0" in season.text and "AVG" in season.text and "ERA" in season.text
    team = c.get(url + "/team/T0")
    assert team.status_code == 200 and "Batting" in team.text and "Pitching" in team.text and "T0 Hitter0" in team.text
    first = re.search(r'href="(/sims/season/\d+/game/\d+)"', team.text).group(1)
    replay = c.get(first)
    assert replay.status_code == 200 and "Back to the season" in replay.text and "not as in the season" not in replay.text
    assert "cards or rules have changed" not in replay.text
    assert f"{url[len('/sims/season/'):]}" in c.get("/sims").text          # listed on the hub
    assert c.get("/sims/season/99999").status_code == 404


def test_sim_teams_from_mlb_tables():
    """Playing time per team from MLB's season tables, traded players counted for each team."""
    import json as _json
    from webapp import db, cardstore, simdata
    from tests.simleague import make_teams
    teams, cards = make_teams(2, year=1998)
    for (kind, m), card in cards.items():
        db.put_built(kind, m, 1998, "small_sample", cardstore.VERSION, _json.dumps(card))
    simdata.forget()
    info = {10: {"abbr": "AAA", "name": "Aces", "league": "AL", "division": "AL East"},
            20: {"abbr": "BBB", "name": "Bees", "league": "NL", "division": "NL West"}}
    hitting, fielding, pitching = {}, {}, {}
    for k, t in enumerate(teams):
        tid = (10, 20)[k]
        for m, h in t.hitters.items():
            pos, n = next(iter(h["starts"].items()))
            hitting[m] = [{"team": {"id": tid}, "stat": {"plateAppearances": int(n * 4.3)}}]
            if pos != "DH":
                fielding[m] = [{"team": {"id": tid}, "stat": {"gamesStarted": n, "innings": "1000.0",
                                                              "position": {"abbreviation": pos}}}]
        for m, p in t.pitchers.items():
            pitching[m] = [{"team": {"id": tid}, "stat": {"gamesPitched": p["gs"] + p["relief"],
                            "gamesStarted": p["gs"], "saves": p["sv"], "holds": p["hld"],
                            "inningsPitched": "150.1"}}]
    # a hitter traded from AAA to BBB: split across both teams, plus MLB's combined line (no team)
    traded = next(iter(teams[0].hitters))
    hitting[traded] = [{"stat": {"plateAppearances": 600}}, {"team": {"id": 10}, "stat": {"plateAppearances": 400}},
                       {"team": {"id": 20}, "stat": {"plateAppearances": 200}}]
    hitting[999999] = [{"team": {"id": 10}, "stat": {"plateAppearances": 50}}]     # no card yet
    built, _, notes = simdata.season_teams(1998, "small_sample", cardstore.VERSION,
                                           tables=(info, hitting, fielding, pitching))
    by = {t.abbr: t for t in built}
    assert set(by) == {"AAA", "BBB"} and by["AAA"].division == "AL East" and by["AAA"].name == "Aces"
    assert traded in by["AAA"].hitters and traded in by["BBB"].hitters
    assert by["AAA"].games == 5 * 32                                   # games = starts by the team's pitchers
    assert by["AAA"].closer_id() and by["AAA"].pitchers[by["AAA"].closer_id()]["sv"] == 30
    dh = sum(h["starts"].get("DH", 0) for h in by["AAA"].hitters.values())
    assert abs(dh - by["AAA"].games) < 0.01                            # DH starts add up to the team's games
    assert any("1 player with no card yet" in n for n in by["AAA"].notes)


def test_carry_over_keeps_unchanged_cards(monkeypatch):
    from webapp import db, cardstore
    db.put_built("hitter", 777001, 2026, "small_sample", "oldversion12", "{}")
    db.put_built("pitcher", 777002, 2026, "small_sample", "oldversion12", "{}")
    monkeypatch.setattr(cardstore, "CARRY_OVER", {"oldversion12": ("hitter",)})
    assert cardstore.carry_over() == 1
    assert db.built_kinds(777001, 2026, "small_sample", cardstore.VERSION) == ["hitter"]
    assert db.built_kinds(777002, 2026, "small_sample", cardstore.VERSION) == []   # pitchers rebuild
    assert cardstore.carry_over() == 0


def test_logo_route_and_admin_page(monkeypatch):
    from webapp import logos, db
    from webapp.cardface import TEAMS
    c.post("/login", data={"username": "alex", "password": "password123"})
    fake = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"><circle r="2"/></svg>'
    monkeypatch.setattr(logos, "_fetch_commons", lambda t: (fake, "Wikimedia Commons, Public domain", True))
    monkeypatch.setattr(logos, "_fetch_mlb", lambda i: (fake, "MLB's current logo", True))
    logos._MEM.clear()
    db.forget_logos()
    r = c.get(f"/logo/{TEAMS['HOU']['id']}/1986.svg?t=HOU")           # no 1986 logo: the closest Astros one
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert r.headers["x-logo-source"] == "mlb" and r.text == fake
    assert "default-src 'none'" in r.headers["content-security-policy"]
    r = c.get(f"/logo/{TEAMS['MON']['id']}/1994.svg?t=MON")
    assert r.headers["x-logo-source"] == "commons" and r.text == fake and "max-age=2592000" in r.headers["cache-control"]
    assert c.get(f"/logo/{TEAMS['HOU']['id']}/2019.svg").headers["x-logo-source"] == "mlb"
    assert c.get("/logo/0/1990.svg?t=XYZ").headers["x-logo-source"] == "badge"      # unknown club
    page_ = c.get("/admin/logos")
    assert page_.status_code == 200 and "Team logos by era" in page_.text and "Montreal Expos" in page_.text
    assert "(closest we have)" in page_.text and "Commons: Montreal Expos Cap Logo (1992 to 2004).svg" in page_.text
    r = c.post("/admin/logos/check", data={}, follow_redirects=True)
    assert r.status_code == 200 and 'class="logo-ok">ok<' in r.text
    assert 'href="/admin/logos"' in c.get("/admin").text
    logos._MEM.clear()
    db.forget_logos()


def test_rules_cards():
    c.post("/login", data={"username": "alex", "password": "password123"})
    man = c.get("/rules/cards?v=manager&sets=2")
    dice = c.get("/rules/cards?v=dice&sets=3")
    assert man.status_code == dice.status_code == 200
    # four cards, front and back, numbers straight from the rules
    for face in ("1A", "1B", "2A", "2B", "3A", "3B", "4A", "4B"):
        assert f">{face}</span>" in man.text
    assert "Manager version" in man.text and "You decide if he tries." in man.text and "21+" in man.text
    assert "Dice version" in dice.text and "He always tries." in dice.text and "22+" in dice.text
    assert "1–24" in dice.text and "1–24" not in man.text
    assert "<strong>2</strong> sheets" in dice.text   # 12 cards: 9 + 3, each sheet front and back
    assert 'href="/rules/cards?v=dice"' in c.get("/rules").text


def test_cheat_sheets():
    c.post("/login", data={"username": "alex", "password": "password123"})
    man = c.get("/rules/cheatsheet?v=manager")
    dice = c.get("/rules/cheatsheet?v=dice")
    assert man.status_code == dice.status_code == 200
    assert "you make the calls" in man.text and "You decide when to run" in man.text
    assert "the dice make every call" in dice.text and "1–24 with GREEN LIGHT" in dice.text
    assert "22+" in dice.text and "22+" not in man.text
