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
    assert photos._wiki_score(stranger, "Steven Kwan", from_category=True) > 0


def test_fixtures_lookup_stays_offline(monkeypatch):
    from webapp import photos

    def boom(*a, **k):
        raise AssertionError("photo lookup tried the network in fixtures mode")

    monkeypatch.setattr(photos, "_fetch_bytes", boom)
    monkeypatch.setattr(photos, "_wiki_search", boom)
    assert photos.lookup(683002) == {"auto": None, "candidates": []}
