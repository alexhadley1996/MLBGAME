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


