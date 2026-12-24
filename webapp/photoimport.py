"""Bulk-load curated photos into the photo library.

Input: a folder or .zip of images plus a manifest CSV (manifest.csv) with one
row per photo:

    file,mlbam,season,team,credit,focus_x,focus_y,zoom
    judge_2022.jpg,592450,2022,NYY,"Keith Allison / CC BY-SA 2.0",,,
    griffey_1997.jpg,115135,1997,SEA,Our scan,50,22,1.1

  file    image file name inside the folder/zip (JPEG, PNG or WebP)
  mlbam   MLB player ID (the number in the site's card addresses: /card?mlbam=...)
  season  the season the photo belongs to
  team    team abbreviation as the site shows it (NYY, SEA ...); optional, but
          it lets a player's photos per team be told apart
  credit  optional: source/attribution, shown nowhere on the card
  focus_x, focus_y, zoom  optional framing (0-100, 0-100, 1-3); blank = the
          site's face-based framing, or a top-weighted crop when no face is found

Each photo is resized to the library format (about 1200 px on the long edge,
~80-150 KB JPEG). A row for a player/season/team that's already in the library
replaces it. Column names are forgiving: mlbam_id, year, filename work too.
"""
import csv
import io
import os
import threading
import time
import zipfile

from . import db, photos

ALIASES = {"file": ("file", "filename", "image", "path"), "mlbam": ("mlbam", "mlbam_id", "player_id", "mlb_id"),
           "season": ("season", "year"), "team": ("team", "team_abbr"), "credit": ("credit", "source_url", "attribution"),
           "focus_x": ("focus_x",), "focus_y": ("focus_y",), "zoom": ("zoom",)}
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


def _field(row, name):
    for k in ALIASES[name]:
        for col, v in row.items():
            if (col or "").strip().lower() == k:
                return (v or "").strip()
    return ""


def _num(v):
    try:
        return float(v) if v not in ("", None) else None
    except ValueError:
        return None


class Source:
    """Reads files from a folder or a zip (paths inside a zip may sit in a subfolder)."""

    def __init__(self, path):
        self.zip = zipfile.ZipFile(path) if zipfile.is_zipfile(path) else None
        self.root = None if self.zip else path
        if self.zip:
            self.names = {os.path.basename(n).lower(): n for n in self.zip.namelist() if not n.endswith("/")}
        else:
            self.names = {}
            for dirpath, _dirs, files in os.walk(path):
                for f in files:
                    self.names.setdefault(f.lower(), os.path.join(dirpath, f))

    def read(self, name):
        real = self.names.get(os.path.basename(name).lower())
        if not real:
            return None
        if self.zip:
            return self.zip.read(real)
        with open(real, "rb") as f:
            return f.read()

    def manifest(self):
        for key in ("manifest.csv", "photos.csv", "library.csv"):
            if key in self.names:
                return self.read(key).decode("utf-8-sig", "replace")
        csvs = [n for n in self.names if n.endswith(".csv")]
        return self.read(csvs[0]).decode("utf-8-sig", "replace") if len(csvs) == 1 else None


def import_photos(path, progress=None):
    """Load every manifest row. Returns {"saved": n, "failed": [messages], "total": n}."""
    src = Source(path)
    text = src.manifest()
    if text is None:
        raise ValueError("No manifest.csv found next to the photos.")
    rows = list(csv.DictReader(io.StringIO(text)))
    out = {"saved": 0, "failed": [], "total": len(rows)}
    for i, row in enumerate(rows, 1):
        name = _field(row, "file")
        label = f"row {i + 1} ({name or 'no file'})"
        try:
            mlbam, season = int(float(_field(row, "mlbam"))), int(float(_field(row, "season")))
        except ValueError:
            out["failed"].append(f"{label}: needs a numeric mlbam and season")
            continue
        raw = src.read(name) if name else None
        if not raw:
            out["failed"].append(f"{label}: file not found")
            continue
        try:
            data, w, h = photos.to_library_jpeg(raw)
            fx, fy, zm = _num(_field(row, "focus_x")), _num(_field(row, "focus_y")), _num(_field(row, "zoom"))
            if fx is None or fy is None:
                fr = photos.framing_for_bytes(data)
                fx, fy, zm = fr["focus_x"], fr["focus_y"], zm or fr["zoom"]
            db.save_library_photo(mlbam, season, _field(row, "team").upper(), data, "image/jpeg", w, h,
                                  "curated", _field(row, "credit"),
                                  max(0.0, min(100.0, fx)), max(0.0, min(100.0, fy)),
                                  max(1.0, min(3.0, zm or 1.0)))
            out["saved"] += 1
        except Exception as e:
            out["failed"].append(f"{label}: {str(e)[:120] or type(e).__name__}")
        if progress:
            progress(i, len(rows), out)
    return out


# ---------------------------------------------------- background import ---
STATE = {"running": False, "done": 0, "total": 0, "saved": 0, "failed": [], "finished": None, "error": ""}
_lock = threading.Lock()


def start(path):
    """Run an import in the background (the admin page shows progress)."""
    with _lock:
        if STATE["running"]:
            return False
        STATE.update(running=True, done=0, total=0, saved=0, failed=[], finished=None, error="")

    def progress(i, n, out):
        STATE.update(done=i, total=n, saved=out["saved"], failed=list(out["failed"]))

    def run():
        try:
            out = import_photos(path, progress)
            STATE.update(total=out["total"], saved=out["saved"], failed=out["failed"])
        except Exception as e:
            STATE["error"] = str(e)[:200]
        finally:
            STATE.update(running=False, finished=time.time())
            try:
                os.remove(path)
            except OSError:
                pass

    threading.Thread(target=run, daemon=True).start()
    return True
