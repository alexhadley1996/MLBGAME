"""Showdown Bot style photos: library first, strict live search, silhouette last."""
import time
from io import BytesIO

import pytest
from sqlalchemy import create_engine


@pytest.fixture
def libdb(tmp_path, monkeypatch):
    from webapp import db
    eng = create_engine(f"sqlite:///{tmp_path / 'lib.sqlite'}", future=True)
    old = db.engine, db.URL
    db.engine, db.URL = eng, f"sqlite:///{tmp_path / 'lib.sqlite'}"
    db.meta.create_all(eng)
    db._migrate()
    yield db
    db.engine, db.URL = old


def _photo(w=3000, h=4000, noisy=True):
    from PIL import Image
    import random
    im = Image.new("RGB", (w, h), (90, 120, 160))
    if noisy:                                   # detail so JPEG compression has work to do
        px = im.load()
        rnd = random.Random(1)
        for _ in range(60000):
            px[rnd.randrange(w), rnd.randrange(h)] = (rnd.randrange(256),) * 3
    buf = BytesIO()
    im.save(buf, "JPEG", quality=95)
    return buf.getvalue()


def test_library_jpeg_is_card_ready():
    from webapp import photos
    data, w, h = photos.to_library_jpeg(_photo())
    assert max(w, h) == 1200 and data[:3] == b"\xff\xd8\xff"
    assert len(data) <= 170 * 1024


def test_library_priority_and_serving(libdb, monkeypatch):
    from webapp import photos
    monkeypatch.setenv("DATA_MODE", "live")
    monkeypatch.setattr(photos, "lookup", lambda *a, **k: (_ for _ in ()).throw(AssertionError("live search")))
    raw = _photo(800, 1100, noisy=False)
    photos.save_to_library(592450, 2022, "NYY", raw, "upload", "test")
    photos.save_to_library(592450, 2017, "NYY", raw, "upload", "test")
    got = photos.resolve(592450, 2022, "hitter", "NYY")
    assert got["kind"] == "library"
    assert libdb.library_best(592450, 2019, "NYY")["season"] == 2017      # same team, closest season
    assert libdb.library_best(592450, 2025, "SDP")["season"] == 2022      # closest season overall
    data, mime, _ = libdb.library_data(got["id"])
    assert mime == "image/jpeg" and data[:3] == b"\xff\xd8\xff"
    assert photos.card_framing(592450, 2022, "hitter", "NYY")["mode"] == "auto"


def test_strict_filters():
    from webapp import photos
    assert photos.group_title("File:Aaron Judge, Giancarlo Stanton and Gary Sanchez.jpg")
    assert photos.group_title("File:Judge vs. Ohtani 2024.jpg")
    assert not photos.group_title("File:Aaron Judge batting in 2022 (cropped).jpg")

    def page(title, cats=""):
        return {"title": title, "imageinfo": [{"url": "https://x/" + title, "thumburl": "https://x/t",
                "extmetadata": {"Categories": {"value": cats}}}]}
    kept = photos._strict_pages([
        page("File:Aaron Judge 2022.jpg"),
        page("File:IMG_1234.jpg", cats="Aaron Judge in 2022|New York Yankees"),
        page("File:Judge at the plate.jpg"),                          # last name only: no
        page("File:Aaron Judge and Anthony Rizzo.jpg"),               # group: no
    ], "Aaron Judge")
    assert [p["title"] for p in kept] == ["File:Aaron Judge 2022.jpg", "File:IMG_1234.jpg"]


def test_wikidata_needs_exactly_one_player(monkeypatch):
    from webapp import photos
    monkeypatch.setenv("DATA_MODE", "live")
    photos._WD_CACHE.clear()
    calls = {"hits": [{"title": "Q123"}]}

    def wd(host, params):
        if params.get("list") == "search":
            assert params["srsearch"] == "haswbstatement:P3541=592450"
            return {"query": {"search": calls["hits"]}}
        if params.get("action") == "wbgetentities":
            return {"entities": {"Q123": {"claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Aaron Judge 2022.jpg"}}}]},
                                          "sitelinks": {}}}}
        return {}
    monkeypatch.setattr(photos, "_wd_get", wd)
    monkeypatch.setattr(photos, "_wiki_get", lambda params, **k: {"query": {"pages": {"1": {
        "title": "File:Aaron Judge 2022.jpg",
        "imageinfo": [{"url": "https://upload/judge.jpg", "thumburl": "https://upload/judge-1200.jpg"}]}}}})
    got = photos.wikidata_candidates(592450, "Aaron Judge")
    assert got and got[0]["source"] == "wikidata" and got[0]["url"].endswith("judge-1200.jpg")
    calls["hits"] = [{"title": "Q1"}, {"title": "Q2"}]
    photos._WD_CACHE.clear()
    assert photos.wikidata_candidates(592450, "Aaron Judge") == []          # ambiguous: no guess


def test_commons_category_comes_from_wikidata(monkeypatch):
    from webapp import photos
    photos._WD_CACHE.clear()
    monkeypatch.setattr(photos, "_wikidata_entity",
                        lambda m: {"qid": "Q1", "files": [], "enwiki": None, "commonscat": "Ken Griffey Jr."})
    assert photos.commons_category_names(115135, "Ken Griffey") == ["Ken Griffey Jr.", "Ken Griffey"]


def test_group_shot_never_auto_and_budget_holds(libdb, monkeypatch):
    from webapp import photos
    monkeypatch.setenv("DATA_MODE", "live")
    monkeypatch.setattr(photos, "mlb_photo_if_real", lambda url: None)
    monkeypatch.setattr(photos, "current_team_id", lambda mlbam: None)
    monkeypatch.setattr(photos, "wikidata_candidates", lambda *a, **k: [])
    monkeypatch.setattr(photos, "commons_candidates", lambda *a, **k: [
        {"url": "https://x/group.jpg", "thumb": "https://x/group.jpg", "label": "Aaron Judge 2022.jpg",
         "source": "wikimedia", "score": 30},
        {"url": "https://x/solo.jpg", "thumb": "https://x/solo.jpg", "label": "Aaron Judge batting.jpg",
         "source": "wikimedia", "score": 10}])
    monkeypatch.setattr(photos, "inspect_candidate",
                        lambda c: c.update(faces=2 if "group" in c["url"] else 1, rank=c["score"],
                                           focus_x=50.0, focus_y=18.0, zoom=1.0) or c)
    found = photos.lookup(592450, 2022, "NYY")
    assert found["auto"]["url"] == "https://x/solo.jpg"

    # a source that hangs doesn't hold the lookup past its budget
    monkeypatch.setattr(photos, "LIVE_BUDGET", 1.0)
    monkeypatch.setattr(photos, "commons_candidates", lambda *a, **k: time.sleep(5) or [])
    t0 = time.monotonic()
    slow = photos.lookup(592450, 2023, "NYY", force=True)
    assert time.monotonic() - t0 < 3 and slow["auto"] is None


def test_find_more_uses_the_matched_player(monkeypatch):
    from webapp import photos
    monkeypatch.setenv("DATA_MODE", "live")
    monkeypatch.setattr(photos, "mlb_photo_if_real", lambda url: url if "headshot" in url else None)
    monkeypatch.setattr(photos, "wikidata_candidates", lambda *a, **k: [
        {"url": "https://wd/griffey.jpg", "thumb": "https://wd/griffey.jpg", "source": "wikidata",
         "label": "Ken Griffey Jr 1997.jpg"}])
    monkeypatch.setattr(photos, "_wikidata_entity",
                        lambda m: {"qid": "Q1", "files": [], "enwiki": None, "commonscat": "Ken Griffey Jr."})
    seen_titles = []
    def category(name, limit=20, title=None, max_rounds=6):
        seen_titles.append(title)
        return [{"title": "File:Griffey swing.jpg", "imageinfo": [{"thumburl": "https://c/swing.jpg"}]}]
    monkeypatch.setattr(photos, "_wiki_category", category)
    def busy(*a, **k):
        raise RuntimeError("cirrussearch-too-busy-error")
    monkeypatch.setattr(photos, "_wiki_pages", busy)                 # full-text search busy
    monkeypatch.setattr(photos, "_openverse_search", busy)           # rate limited
    found, notes = photos.find_more("Ken Griffey Jr. 1997")
    sources = {c["source"] for c in found}
    assert {"mlb-headshot", "wikidata", "wikimedia"} <= sources
    assert "Category:Ken Griffey Jr. in 1997" in seen_titles and "Category:Ken Griffey Jr." in seen_titles
    assert any("busy" in n for n in notes)
    # searching from a card works even with an empty box
    found2, _ = photos.find_more("", mlbam=115135, year=1998)
    assert found2


def test_photo_cache_save_survives_a_race(libdb):
    from sqlalchemy import insert
    import time as _t
    libdb.save_photo_cache(518692, {"auto": None}, 2024, "LAD")
    libdb.save_photo_cache(518692, {"auto": {"url": "u"}}, 2024, "LAD")      # update path
    assert libdb.get_photo_cache(518692, 2024, "LAD")["payload"]["auto"]["url"] == "u"
    # the other request's row appears between our update (found nothing) and our insert
    real_insert = libdb.insert
    state = {"raced": False}
    def racing_insert(table):
        if table is libdb.photo_cache and not state["raced"]:
            state["raced"] = True
            with libdb.engine.begin() as con:
                con.execute(real_insert(libdb.photo_cache).values(mlbam=1, year=2024, team="X",
                                                                  payload="{}", fetched=_t.time()))
        return real_insert(table)
    libdb.insert = racing_insert
    try:
        libdb.save_photo_cache(1, {"auto": {"url": "mine"}}, 2024, "X")   # would raise UniqueViolation before
    finally:
        libdb.insert = real_insert
    assert state["raced"]
    assert libdb.get_photo_cache(1, 2024, "X")["payload"]["auto"]["url"] == "mine"
