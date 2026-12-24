"""Curated photo library: bulk import, and no automatic photo search."""
import io
import zipfile

from test_photo_library import libdb, _photo  # noqa: F401  (fixture + helper)

MANIFEST = (
    "file,mlbam,season,team,credit,focus_x,focus_y,zoom\n"
    "judge_2022.jpg,592450,2022,nyy,Our scan,,,\n"
    "griffey.PNG,115135,1997,SEA,,50,20,1.2\n"
    "missing.jpg,1,2000,BOS,,,,\n"
    "judge_2022.jpg,abc,2022,NYY,,,,\n"
)


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (900, 1200), (20, 60, 30)).save(buf, "PNG")
    return buf.getvalue()


def _zip(tmp_path, folder=""):
    path = tmp_path / "photos.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(folder + "manifest.csv", MANIFEST)
        z.writestr(folder + "judge_2022.jpg", _photo(1600, 2000, noisy=False))
        z.writestr(folder + "griffey.png", _png())
    return str(path)


def test_import_zip_saves_rows_and_reports_problems(libdb, tmp_path):
    from webapp import photoimport
    out = photoimport.import_photos(_zip(tmp_path, "curated/"))
    assert out["saved"] == 2 and out["total"] == 4
    assert any("missing.jpg" in m and "not found" in m for m in out["failed"])
    assert any("numeric" in m for m in out["failed"])
    judge = libdb.library_best(592450, 2022, "NYY")
    assert judge and judge["source"] == "curated" and judge["credit"] == "Our scan"
    blob, mime, _ = libdb.library_data(judge["id"])
    assert bytes(blob)[:3] == b"\xff\xd8\xff" and mime == "image/jpeg"   # stored as card-ready JPEG
    g = libdb.library_best(115135, 1997, "SEA")
    assert (g["focus_x"], g["focus_y"], g["zoom"]) == (50.0, 20.0, 1.2)
    # importing again replaces instead of duplicating
    photoimport.import_photos(_zip(tmp_path))
    assert libdb.library_stats()[0] == 2


def test_import_folder(libdb, tmp_path):
    from webapp import photoimport
    d = tmp_path / "pics"
    (d / "sub").mkdir(parents=True)
    (d / "manifest.csv").write_text("filename,mlbam_id,year,team\njudge_2022.jpg,592450,2022,NYY\n")
    (d / "sub" / "judge_2022.jpg").write_bytes(_photo(800, 1000, noisy=False))
    assert photoimport.import_photos(str(d))["saved"] == 1


def test_cards_use_library_then_silhouette_without_searching(libdb, tmp_path, monkeypatch):
    from webapp import photos, photoimport

    def boom(*a, **k):
        raise AssertionError("automatic photo search ran")

    monkeypatch.setattr(photos, "lookup", boom)
    photoimport.import_photos(_zip(tmp_path))
    assert photos.resolve(592450, 2022, "hitter", "NYY")["kind"] == "library"
    assert photos.resolve(592450, 2025, "hitter", "NYY")["kind"] == "library"   # another season
    assert photos.resolve(518692, 2024, "hitter", "LAD")["kind"] == "silhouette"
    assert photos.picker_state(518692, 2024, "hitter", "LAD", fetch=True)["candidates"] == []
