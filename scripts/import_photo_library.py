"""Load curated photos straight into the site's database.

    DATABASE_URL=postgresql+psycopg://...  python scripts/import_photo_library.py photos/
    DATABASE_URL=...                       python scripts/import_photo_library.py photos.zip

The folder or zip holds the images plus manifest.csv (see webapp/photoimport.py
for the columns). Uses the same resizing and framing as uploads on the site.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if not os.environ.get("DATABASE_URL"):
        sys.exit("Set DATABASE_URL to the site's database first (Render -> Environment).")
    from webapp import db, photoimport
    db.init()

    def progress(i, n, out):
        print(f"\r{i}/{n} photos, {out['saved']} saved, {len(out['failed'])} problems", end="", flush=True)

    result = photoimport.import_photos(sys.argv[1], progress)
    print()
    for msg in result["failed"]:
        print("  -", msg)
    n, total = db.library_stats()
    print(f"Done: {result['saved']} of {result['total']} saved. Library now holds {n} photos ({total / 1e6:.1f} MB).")
