import io
import os

os.environ.setdefault("DATA_MODE", "fixtures")


def _jpeg_bytes(color=(20, 80, 40)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (80, 120), color).save(buf, format="JPEG")
    return buf.getvalue()


def test_validate_url_rejects_javascript_and_private_hosts():
    from webapp import photos
    assert photos.validate_image_url("https://example.com/a.jpg") == "https://example.com/a.jpg"
    for bad in ("javascript:alert(1)", "data:image/png;base64,xx", "ftp://x/a.jpg",
                "http://127.0.0.1/a.jpg", "http://localhost/a.jpg", "http://192.168.0.4/x.jpg"):
        try:
            photos.validate_image_url(bad)
            assert False, bad
        except ValueError:
            pass


def test_generic_mlb_hashes_are_detected():
    from webapp import photos
    assert photos.is_generic_image(etag="d1f3f6450c1841bc4f8fd0371b9c907b")
    assert photos.is_generic_image(etag='"622900d784340b8721a12436d0c71e39"')
    assert not photos.is_generic_image(etag="not-a-placeholder")


def test_upload_rejects_non_images_and_saves_jpeg():
    from webapp import photos
    try:
        photos.process_upload(b"not-an-image", "text/plain")
        assert False
    except ValueError:
        pass
    data, mime = photos.process_upload(_jpeg_bytes(), "image/jpeg")
    assert mime == "image/jpeg" and data[:3] == b"\xff\xd8\xff"


def test_schema_migration_adds_photo_tables(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from webapp import db
    path = tmp_path / "old.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    with eng.begin() as con:
        con.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(40))"))
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()
        names = set(inspect(eng).get_table_names())
        assert "card_photos" in names and "photo_cache" in names
        cols = {c["name"] for c in inspect(eng).get_columns("photo_cache")}
        assert {"mlbam", "year", "team", "payload", "fetched"} <= cols
        photo_cols = {c["name"] for c in inspect(eng).get_columns("card_photos")}
        assert {"focus", "focus_x", "focus_y", "zoom"} <= photo_cols
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_schema_migration_rebuilds_old_photo_cache(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from webapp import db
    path = tmp_path / "cache.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    with eng.begin() as con:
        con.execute(text(
            "CREATE TABLE photo_cache (mlbam INTEGER PRIMARY KEY, payload TEXT, fetched FLOAT)"))
        con.execute(text("INSERT INTO photo_cache VALUES (1, '{}', 1.0)"))
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db._migrate()
        cols = {c["name"] for c in inspect(eng).get_columns("photo_cache")}
        assert {"id", "mlbam", "year", "team", "payload", "fetched"} <= cols
        db.save_photo_cache(545361, {"auto": None, "candidates": []}, 2019, "LAA")
        cached = db.get_photo_cache(545361, 2019, "LAA")
        assert cached and cached["payload"]["candidates"] == []
        assert db.get_photo_cache(545361, 2024, "LAA") is None
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_wikimedia_search_requires_player_name():
    from webapp import photos
    stranger = {
        "title": "File:Zack Collins (52065435817) (cropped).jpg",
        "imageinfo": [{"mime": "image/jpeg", "width": 1200, "height": 1600,
                       "thumburl": "https://example.com/zack.jpg"}],
    }
    named = {
        "title": "File:Steven Kwan (52065407487) (cropped).jpg",
        "imageinfo": [{"mime": "image/jpeg", "width": 1200, "height": 1600,
                       "thumburl": "https://example.com/kwan.jpg"}],
    }
    assert photos._wiki_score(stranger, "Steven Kwan") < 0
    assert photos._wiki_score(named, "Steven Kwan") > 0
    assert photos._wiki_score(stranger, "Steven Kwan", from_category=True) < 0


def test_fixtures_lookup_stays_offline(monkeypatch):
    from webapp import photos

    def boom(*a, **k):
        raise AssertionError("photo lookup tried the network in fixtures mode")

    monkeypatch.setattr(photos, "_fetch_bytes", boom)
    monkeypatch.setattr(photos, "_wiki_search", boom)
    monkeypatch.setattr(photos, "_wiki_category", boom)
    monkeypatch.setattr(photos, "openverse_candidates", boom)
    monkeypatch.setattr(photos, "_openverse_search", boom)
    monkeypatch.setattr(photos, "_flickr_feed", boom)
    monkeypatch.setattr(photos, "current_team_id", boom)
    found = photos.lookup(683002, 2026, "BAL")
    assert found["auto"] is None and found["candidates"] == []


def _wiki_page(title, desc="", year=None, width=1200, height=1600, artist=""):
    meta = {}
    if desc:
        meta["ImageDescription"] = {"value": desc}
    if year:
        meta["DateTimeOriginal"] = {"value": f"{year}-06-01"}
    if artist:
        meta["Artist"] = {"value": artist}
    return {
        "title": title,
        "imageinfo": [{
            "mime": "image/jpeg", "width": width, "height": height,
            "thumburl": f"https://example.com/{title.split(':')[-1]}",
            "url": f"https://example.com/{title.split(':')[-1]}",
            "extmetadata": meta,
        }],
    }


def test_wikimedia_category_rejects_unrelated_and_group_shots():
    from webapp import photos
    stadium = _wiki_page(
        "File:Angel Stadium Facade.jpg",
        desc="Angel Stadium facade. Also seen is a sign honoring Mike Trout.",
    )
    ceremony = _wiki_page(
        "File:2026 MLB All-Star Game.jpg",
        desc="Soldiers stand on the field during the opening ceremonies.",
    )
    group = _wiki_page(
        "File:Mike Trout and teammates.jpg",
        desc="Mike Trout and teammates in the dugout.",
    )
    solo = _wiki_page(
        "File:Mike Trout 2013 (cropped).jpg",
        desc="Mike Trout batting in 2013",
        year=2013,
    )
    assert photos._wiki_score(stadium, "Mike Trout", from_category=True) < 0
    assert photos._wiki_score(ceremony, "Mike Trout", from_category=True) < 0
    assert photos._wiki_score(group, "Mike Trout", from_category=True) < 0
    assert photos._wiki_score(solo, "Mike Trout", from_category=True, year=2013, team="LAA") > 0


def test_wikimedia_scoring_prefers_card_team_and_year():
    from webapp import photos
    padres = _wiki_page("File:Juan Soto 2022 Padres.jpg", desc="Juan Soto of the San Diego Padres", year=2022)
    mets = _wiki_page("File:Juan Soto 2025 Mets.jpg", desc="Juan Soto of the New York Mets", year=2025)
    nats = _wiki_page(
        "File:Juan Soto (52033400780) (cropped).jpg",
        desc="Washington Nationals right fielder Juan Soto taking a swing in 2022.",
        year=2022,
    )
    padres_score = photos._wiki_score(padres, "Juan Soto", year=2022, team="SD")
    mets_score = photos._wiki_score(mets, "Juan Soto", year=2022, team="SD")
    nats_score = photos._wiki_score(nats, "Juan Soto", year=2022, team="SD")
    assert padres_score > mets_score
    assert padres_score > nats_score


def test_lookup_without_fetch_does_not_hit_network(monkeypatch, tmp_path):
    from webapp import db, photos
    monkeypatch.setenv("DATA_MODE", "live")
    path = tmp_path / "photos.sqlite"
    from sqlalchemy import create_engine
    eng = create_engine(f"sqlite:///{path}", future=True)
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()

        def boom(*a, **k):
            raise AssertionError("cache-miss HTML lookup hit the network")

        monkeypatch.setattr(photos, "mlb_photo_if_real", boom)
        monkeypatch.setattr(photos, "wikimedia_candidates", boom)
        monkeypatch.setattr(photos, "openverse_candidates", boom)
        monkeypatch.setattr(photos, "commons_candidates", boom)
        monkeypatch.setattr(photos, "wikidata_candidates", boom)
        monkeypatch.setattr(photos, "current_team_id", boom)
        found = photos.lookup(665742, 2022, "SD", fetch=False)
        assert found["pending"] is True
        assert found["candidates"] == []
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_historical_lookup_prefers_wikimedia_over_mlb_current(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from sqlalchemy import create_engine
    from webapp import db, photos

    monkeypatch.setenv("DATA_MODE", "live")
    path = tmp_path / "hist.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()
        photos._current_team_ids.clear()

        monkeypatch.setattr(photos, "mlb_photo_if_real",
                            lambda url: "https://img.mlbstatic.com/current-soto.jpg")
        monkeypatch.setattr(photos, "current_team_id", lambda mlbam: 121)  # Mets
        monkeypatch.setattr(photos, "_fetch_analysis_bytes", lambda url: None)
        monkeypatch.setattr(photos, "wikidata_candidates", lambda *a, **k: [])
        monkeypatch.setattr(photos, "commons_candidates", lambda *a, **k: [{
            "url": "https://example.com/soto-2022.jpg",
            "thumb": "https://example.com/soto-2022.jpg",
            "label": "Juan Soto 2022 Padres.jpg",
            "source": "wikimedia",
            "score": 20,
        }])
        year = 2022
        assert year < datetime.now(timezone.utc).year
        found = photos.lookup(665742, year, "SD")
        assert found["auto"]["source"] == "wikimedia"
        assert found["auto"]["url"] == "https://example.com/soto-2022.jpg"
        sources = [c["source"] for c in found["candidates"]]
        assert "mlb-action" in sources
        cached = photos.lookup(665742, year, "SD", fetch=False)
        assert cached["auto"]["url"] == found["auto"]["url"]
        other = photos.lookup(665742, 2024, "NYY", fetch=False)
        assert other.get("pending") is True
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_current_season_matching_team_can_use_mlb_action(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from sqlalchemy import create_engine
    from webapp import db, photos

    monkeypatch.setenv("DATA_MODE", "live")
    path = tmp_path / "current.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    old_engine, old_url = db.engine, db.URL
    year = datetime.now(timezone.utc).year
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()
        photos._current_team_ids.clear()
        monkeypatch.setattr(photos, "mlb_photo_if_real",
                            lambda url: "https://img.mlbstatic.com/current-gunnar.jpg")
        monkeypatch.setattr(photos, "current_team_id", lambda mlbam: 110)  # Orioles
        monkeypatch.setattr(photos, "_fetch_analysis_bytes", lambda url: None)
        monkeypatch.setattr(photos, "wikidata_candidates", lambda *a, **k: [])
        monkeypatch.setattr(photos, "commons_candidates", lambda *a, **k: [{
            "url": "https://example.com/gunnar.jpg",
            "thumb": "https://example.com/gunnar.jpg",
            "label": "Gunnar Henderson.jpg",
            "source": "wikimedia",
            "score": 12,
        }])
        found = photos.lookup(683002, year, "BAL")
        assert found["auto"]["source"] == "mlb-action"
        switched = photos.lookup(683002, year, "NYY")
        assert switched["auto"]["source"] == "wikimedia"
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_card_face_does_not_init_database(monkeypatch):
    from webapp import db
    from webapp.cardface import card_face
    from tests.test_cardface import _cards

    calls = []
    real = db.init

    def wrapped():
        calls.append(1)
        return real()

    monkeypatch.setattr(db, "init", wrapped)
    face = card_face(_cards()["h"], 683002)
    assert calls == []
    assert face["photo"].startswith("/photo/683002/2026/hitter")
    assert "team=BAL" in face["photo"]


def test_schema_migration_adds_framing_columns(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from webapp import db
    path = tmp_path / "photos_old.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    with eng.begin() as con:
        con.execute(text(
            "CREATE TABLE card_photos (id INTEGER PRIMARY KEY, mlbam INTEGER, year INTEGER, "
            "kind VARCHAR(10), source VARCHAR(16), focus VARCHAR(12) DEFAULT 'top')"))
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db._migrate()
        cols = {c["name"] for c in inspect(eng).get_columns("card_photos")}
        assert {"focus_x", "focus_y", "zoom"} <= cols
        db.save_card_photo(1, 2022, "hitter", "url", url="https://example.com/a.jpg",
                           focus="auto", focus_x=81.5, focus_y=22.0, zoom=1.2)
        row = db.get_card_photo(1, 2022, "hitter")
        assert row["focus"] == "auto"
        assert abs(row["focus_x"] - 81.5) < 0.01
        db.save_photo_focus(1, 2022, "hitter", "center")
        assert db.get_card_photo(1, 2022, "hitter")["focus"] == "center"
        db.reset_card_photo(1, 2022, "hitter")
        reset = db.get_card_photo(1, 2022, "hitter")
        assert reset["source"] == "auto" and reset["focus"] == "auto"
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_visual_ranking_prefers_better_composed_candidate(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from webapp import db, photos
    from tests.test_photoframe import _jpeg, _player

    monkeypatch.setenv("DATA_MODE", "live")
    path = tmp_path / "visual.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    old_engine, old_url = db.engine, db.URL
    tiny = _jpeg(_player(800, 450, 700, 80, face=12))
    close = _jpeg(_player(400, 560, 200, 120, face=48))
    blobs = {
        "https://example.com/tiny.jpg": tiny,
        "https://example.com/close.jpg": close,
    }
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()
        photos._current_team_ids.clear()
        monkeypatch.setattr(photos, "mlb_photo_if_real", lambda url: None)
        monkeypatch.setattr(photos, "current_team_id", lambda mlbam: 121)
        monkeypatch.setattr(photos, "_fetch_analysis_bytes", lambda url: blobs.get(url))
        from webapp import photoframe as _pf
        _real = _pf.analyze_bytes
        def _analysis(data):
            got = dict(_real(data))
            if data == close:            # a well-framed real face
                got.update(detected=True, faces=1, visual=12.0, focus_x=48.0, focus_y=22.0, zoom=1.0)
            return got
        monkeypatch.setattr(_pf, "analyze_bytes", _analysis)
        monkeypatch.setattr(photos, "wikidata_candidates", lambda *a, **k: [])
        monkeypatch.setattr(photos, "commons_candidates", lambda *a, **k: [
            {"url": "https://example.com/tiny.jpg", "thumb": "https://example.com/tiny.jpg",
             "label": "tiny distant.jpg", "source": "wikimedia", "score": 22},
            {"url": "https://example.com/close.jpg", "thumb": "https://example.com/close.jpg",
             "label": "close portrait.jpg", "source": "wikimedia", "score": 18},
        ])
        found = photos.lookup(665742, 2022, "SD")
        assert found["auto"]["url"] == "https://example.com/close.jpg"
        assert found["auto"]["focus_x"] is not None
        assert found["candidates"][0]["url"] == "https://example.com/close.jpg"
        cached = photos.lookup(665742, 2022, "SD", fetch=False)
        assert cached["auto"]["url"] == found["auto"]["url"]
        framing = photos.card_framing(665742, 2022, "hitter", "SD")
        assert framing["mode"] == "auto"
        assert framing["zoom"] >= 1.0
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_visual_inspection_falls_back_when_fetch_fails(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from webapp import db, photos

    monkeypatch.setenv("DATA_MODE", "live")
    path = tmp_path / "fallback.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()
        monkeypatch.setattr(photos, "mlb_photo_if_real", lambda url: None)
        monkeypatch.setattr(photos, "current_team_id", lambda mlbam: None)
        monkeypatch.setattr(photos, "_fetch_analysis_bytes", lambda url: None)
        monkeypatch.setattr(photos, "wikidata_candidates", lambda *a, **k: [])
        monkeypatch.setattr(photos, "commons_candidates", lambda *a, **k: [
            {"url": "https://example.com/meta.jpg", "thumb": "https://example.com/meta.jpg",
             "label": "meta.jpg", "source": "wikimedia", "score": 20},
        ])
        found = photos.lookup(665742, 2022, "SD")
        assert found["auto"]["url"] == "https://example.com/meta.jpg"
        assert found["candidates"][0]["detected"] is False
        assert found["auto"]["zoom"] == 1.0
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_wikimedia_quality_boosts_photographer_and_rejects_practice():
    from webapp import photos
    game = _wiki_page(
        "File:Mike Trout batting 2018.jpg",
        desc="Mike Trout batting for the Los Angeles Angels in 2018.",
        year=2018, width=2400, height=3000, artist="Keith Allison",
    )
    practice = _wiki_page(
        "File:Mike Trout batting practice.jpg",
        desc="Mike Trout takes batting practice during All-Star Workout Day.",
        year=2018, width=2400, height=1600, artist="Someone",
    )
    low = _wiki_page(
        "File:Mike Trout snapshot.jpg",
        desc="Mike Trout of the Angels.",
        year=2018, width=640, height=800,
    )
    game_score = photos._wiki_score(game, "Mike Trout", year=2018, team="LAA")
    practice_score = photos._wiki_score(practice, "Mike Trout", year=2018, team="LAA")
    low_score = photos._wiki_score(low, "Mike Trout", year=2018, team="LAA")
    assert game_score > 0
    assert practice_score < 0
    assert game_score > low_score


def test_openverse_candidates_score_and_stay_offline_in_fixtures(monkeypatch):
    from webapp import photos
    monkeypatch.setenv("DATA_MODE", "fixtures")
    assert photos.openverse_candidates("Mike Trout", year=2018, team="LAA") == []

    monkeypatch.setenv("DATA_MODE", "live")
    hits = [
        {
            "title": "Mike Trout batting",
            "creator": "Keith Allison",
            "description": "Mike Trout of the Los Angeles Angels swings in 2018.",
            "tags": [{"name": "miketrout"}, {"name": "angels"}, {"name": "2018"}],
            "url": "https://live.staticflickr.com/trout-game.jpg",
            "thumbnail": "https://api.openverse.org/thumb/trout",
            "width": 2048, "height": 1365,
        },
        {
            "title": "Angel Stadium facade",
            "creator": "Tourist",
            "description": "A sign honoring Mike Trout.",
            "tags": [{"name": "stadium"}],
            "url": "https://live.staticflickr.com/stadium.jpg",
            "thumbnail": "https://api.openverse.org/thumb/stadium",
            "width": 1600, "height": 1000,
        },
        {
            "title": "Mike Trout interview",
            "creator": "Beat Writer",
            "description": "Mike Trout press conference interview.",
            "tags": [{"name": "interview"}],
            "url": "https://live.staticflickr.com/interview.jpg",
            "thumbnail": "https://api.openverse.org/thumb/int",
            "width": 1800, "height": 1200,
        },
    ]
    monkeypatch.setattr(photos, "_openverse_search", lambda *a, **k: hits)
    found = photos.openverse_candidates("Mike Trout", year=2018, team="LAA")
    assert found and found[0]["url"] == "https://live.staticflickr.com/trout-game.jpg"
    assert all("stadium" not in c["url"] and "interview" not in c["url"] for c in found)


def test_openverse_falls_back_when_rate_limited(monkeypatch):
    from webapp import photos
    monkeypatch.setenv("DATA_MODE", "live")

    def limited(*a, **k):
        raise RuntimeError("Openverse rate limited")

    monkeypatch.setattr(photos, "_openverse_search", limited)
    monkeypatch.setattr(photos, "_flickr_feed", lambda *a, **k: [{
        "title": "Mike Trout batting",
        "creator": "All-Pro Reels",
        "description": "Mike Trout Angels 2018",
        "tags": [{"name": "baseball"}],
        "url": "https://live.staticflickr.com/trout-b.jpg",
        "thumbnail": "https://live.staticflickr.com/trout-m.jpg",
        "width": 1024, "height": 768,
    }])
    found = photos.openverse_candidates("Mike Trout", year=2018, team="LAA")
    assert found and found[0]["source"] == "flickr"
    assert found[0]["url"].endswith("trout-b.jpg")


def test_lookup_never_auto_picks_openverse_or_web(monkeypatch, tmp_path):
    """Loose sources are for 'Find more' only: with nothing strict found, a silhouette."""
    from sqlalchemy import create_engine
    from webapp import db, photos

    monkeypatch.setenv("DATA_MODE", "live")
    path = tmp_path / "openverse.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()
        def boom(*a, **k):
            raise AssertionError("loose source used for the auto photo")
        monkeypatch.setattr(photos, "mlb_photo_if_real", lambda url: None)
        monkeypatch.setattr(photos, "current_team_id", lambda mlbam: None)
        monkeypatch.setattr(photos, "_fetch_analysis_bytes", lambda url: None)
        monkeypatch.setattr(photos, "wikidata_candidates", lambda *a, **k: [])
        monkeypatch.setattr(photos, "commons_candidates", lambda *a, **k: [])
        monkeypatch.setattr(photos, "openverse_candidates", boom)
        monkeypatch.setattr(photos, "web_image_candidates", boom)
        found = photos.lookup(545361, 2018, "LAA")
        assert found["auto"] is None and found["candidates"] == []
        assert photos.resolve(545361, 2018, "hitter", "LAA")["kind"] == "silhouette"
    finally:
        db.engine = old_engine
        db.URL = old_url


def test_skips_scanned_baseball_cards_but_keeps_cardinals_photos():
    from webapp import photos

    topps = {
        "title": "Bob Gibson 1975 Topps baseball card",
        "width": 1200,
        "height": 1680,
        "tags": [{"name": "topps"}, {"name": "baseball card"}],
    }
    assert photos._score_open_photo(topps, "Bob Gibson", 1975, "STL") < 0

    cardinals = {
        "title": "Bob Gibson pitching for the St. Louis Cardinals 1968",
        "width": 1600,
        "height": 1200,
        "tags": [{"name": "st louis cardinals"}, {"name": "pitching"}],
    }
    got = photos._score_open_photo(cardinals, "Bob Gibson", 1968, "STL")
    assert isinstance(got, tuple) and got[0] > 0


def test_web_photo_scoring_filters_stock_watermarks_and_card_sites():
    from webapp import photos

    # Stock watermark domain rejected
    assert photos._score_web_photo(
        "https://media.gettyimages.com/id/123/ken-griffey-jr.jpg",
        "", "Ken Griffey Jr 1997 Mariners batting", 1024, 1280, "Ken Griffey Jr", 1997, "SEA",
    ) is None
    # Card marketplace rejected
    assert photos._score_web_photo(
        "https://i.ebayimg.com/images/g/abc/ken-griffey-jr.jpg",
        "", "Ken Griffey Jr 1997 Mariners", 1000, 1400, "Ken Griffey Jr", 1997, "SEA",
    ) is None
    # Clean editorial action photo accepted with strong score
    got = photos._score_web_photo(
        "https://example.org/photos/ken-griffey-jr-1997-swing.jpg",
        "", "Ken Griffey Jr swinging for the Seattle Mariners in 1997", 1200, 1600,
        "Ken Griffey Jr", 1997, "SEA", source="brave",
    )
    assert got is not None and got["score"] > 30 and got["source"] == "brave"


def test_cache_invalidates_stale_scanned_baseball_card_auto():
    from webapp import photos

    assert photos._cache_has_bad_auto({"auto": {"url": "https://upload.wikimedia.org/a.jpg", "label": "1975 Topps baseball card"}})
    assert photos._cache_has_bad_auto({"auto": {"url": "https://media.gettyimages.com/x.jpg", "label": "Action shot"}})
    assert not photos._cache_has_bad_auto({"auto": {"url": "https://example.org/gibson.jpg", "label": "Bob Gibson pitching Cardinals"}})


def test_manual_reframe_persists_custom_focus_and_zoom(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from webapp import app as webapp_app, db, photos

    monkeypatch.setenv("DATA_MODE", "fixtures")
    path = tmp_path / "reframe.sqlite"
    eng = create_engine(f"sqlite:///{path}", future=True)
    old_engine, old_url = db.engine, db.URL
    try:
        db.engine = eng
        db.URL = f"sqlite:///{path}"
        db.meta.create_all(eng)
        db._migrate()
        db.save_photo_framing(668939, 2023, "hitter", 18.5, 62.0, 1.65, focus="custom")
        fr = photos.card_framing(668939, 2023, "hitter", "BAL")
        assert fr["mode"] == "custom"
        assert fr["focus_x"] == 18.5
        assert fr["focus_y"] == 62.0
        assert fr["zoom"] == 1.65

        # Switching back to Auto clears custom framing
        db.save_photo_framing(668939, 2023, "hitter", None, None, None, focus="auto")
        fr2 = photos.card_framing(668939, 2023, "hitter", "BAL")
        assert fr2["mode"] == "auto"
    finally:
        db.engine, db.URL = old_engine, old_url
