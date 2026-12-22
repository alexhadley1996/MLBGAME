import os
os.environ["DATA_MODE"] = "fixtures"
os.environ["SETUP_CODE"] = "batter-up"
os.environ["DATABASE_URL"] = "sqlite:///data/test_web.sqlite"
if os.path.exists("data/test_web.sqlite"):
    os.remove("data/test_web.sqlite")

from fastapi.testclient import TestClient
from webapp.app import app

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
    assert "Ready-made cards" in admin and "Build regulars for this season" in admin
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
        ]}]}
    got = cardstore.regulars(2026, 300, 80, fetch=fake)
    assert got == [("hitter", 1, "Star"), ("hitter", 3, "Traded"), ("pitcher", 9, "Ace")]


def test_prebuild_runs_in_background(monkeypatch):
    import time
    from webapp import cardstore, db
    monkeypatch.setattr(cardstore, "regulars", lambda *a: [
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
    assert db.built_count(2026, cardstore.VERSION) == 2
    assert "2 built" in c.get("/admin").text
