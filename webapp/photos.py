"""Card photos: MLB action shots, Wikimedia Commons, custom URL/upload.

Auto lookup order:
  1. MLB vertical action shot, then MLB hero action shot
  2. Wikimedia Commons baseball action photos for the player
  3. MLB headshot
  4. none (the card shows the team-colored gradient)

Generic MLB placeholders are detected by matching the official generic
image hashes, so a missing player photo never lands on the card.
Lookups are cached in the site database. DATA_MODE=fixtures skips the network.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import socket
import time
from io import BytesIO
from urllib.parse import quote, urlparse

import requests

from showdown import players
from . import db

USER_AGENT = "MLBGAME card builder (personal, non-commercial; https://github.com/alexhadley1996/MLBGAME)"
CACHE_SECONDS = 14 * 86400
EMPTY_CACHE_SECONDS = 30 * 60
MAX_UPLOAD = 8 * 1024 * 1024
MAX_REMOTE = 12 * 1024 * 1024
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp", "image/jpg"}
MLB = "https://img.mlbstatic.com/mlb-photos/image/upload"

# Known generic MLB placeholders (etag/md5). Runtime also hashes the official
# generic URLs so a CDN change still gets caught.
KNOWN_GENERIC_HASHES = {
    "d1f3f6450c1841bc4f8fd0371b9c907b",  # action/hero sunset lights
    "1331818ec47bbddda4424fe0b8dc5304",  # action/vertical generic
    "622900d784340b8721a12436d0c71e39",  # headshot/67 home-plate graphic
    "1769f8f765a09bb8512b402e9865867b",  # headshot/silo generic
}

ACTION_WORDS = (
    "batting", "pitching", "swing", "throw", "pitch", "hit", "fielding",
    "slide", "running", "game", "action", "at bat", "at-bat", "delivery",
)
SKIP_WORDS = (
    "logo", "signature", "autograph", "map", "jersey", "cap", "hat",
    "stadium", "ballpark only", "wordmark",
)

_generic_hashes = set(KNOWN_GENERIC_HASHES)
_generic_loaded = False


def fixtures_mode():
    return os.environ.get("DATA_MODE", "").lower() == "fixtures"


def mlb_action_vertical(mlbam):
    return f"{MLB}/v1/people/{int(mlbam)}/action/vertical/current"


def mlb_action_hero(mlbam):
    return f"{MLB}/v1/people/{int(mlbam)}/action/hero/current"


def mlb_headshot(mlbam):
    return f"{MLB}/v1/people/{int(mlbam)}/headshot/67/current"


def photo_src(mlbam, year, kind, stamp=None):
    if not mlbam:
        return ""
    url = f"/photo/{int(mlbam)}/{int(year)}/{kind}"
    if stamp:
        url += f"?v={stamp}"
    return url


def _session():
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def _fetch_bytes(url, timeout=20):
    r = _session().get(url, timeout=timeout, allow_redirects=True, stream=True)
    if r.status_code != 200:
        return None, None, None
    chunks, n = [], 0
    for chunk in r.iter_content(64 * 1024):
        n += len(chunk)
        if n > MAX_REMOTE:
            return None, None, None
        chunks.append(chunk)
    data = b"".join(chunks)
    mime = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    etag = (r.headers.get("ETag") or "").strip('"')
    return data, mime, etag


def _load_generic_hashes():
    global _generic_loaded
    if _generic_loaded or fixtures_mode():
        return
    _generic_loaded = True
    for path in (
        f"{MLB}/people/generic/action/hero/current",
        f"{MLB}/people/generic/action/vertical/current",
        f"{MLB}/d_people:generic:headshot:67:current.png/v1/people/1/headshot/67/current",
        f"{MLB}/people/generic/headshot/67/current",
    ):
        try:
            data, _, etag = _fetch_bytes(path)
        except Exception:
            continue
        if etag:
            _generic_hashes.add(etag.lower())
        if data:
            _generic_hashes.add(hashlib.md5(data).hexdigest())


def is_generic_image(data=None, etag=None):
    _load_generic_hashes()
    if etag and etag.strip('"').lower() in _generic_hashes:
        return True
    if data and hashlib.md5(data).hexdigest() in _generic_hashes:
        return True
    return False


def mlb_photo_if_real(url):
    """Return url when MLB served a real player photo, else None."""
    if fixtures_mode() or not url:
        return None
    try:
        data, mime, etag = _fetch_bytes(url)
    except Exception:
        return None
    if not data or not (mime or "").startswith("image/"):
        return None
    if is_generic_image(data, etag):
        return None
    if len(data) < 4000:
        return None
    return url


def _player_name(mlbam):
    row = players.by_mlbam(mlbam) or {}
    return (row.get("full") or "").strip()


def _wiki_get(params):
    """Commons/Wikipedia GET with a short retry when search is busy."""
    last = None
    for attempt in range(4):
        r = _session().get("https://commons.wikimedia.org/w/api.php",
                           params={**params, "format": "json"}, timeout=20)
        r.raise_for_status()
        data = r.json()
        err = (data.get("error") or {}).get("code")
        if err == "cirrussearch-too-busy-error":
            last = RuntimeError(data["error"].get("info") or err)
            time.sleep(1.2 * (attempt + 1))
            continue
        if data.get("error"):
            raise RuntimeError(data["error"].get("info") or data["error"])
        return data
    raise last or RuntimeError("Wikimedia search failed")


def _wiki_search(query, limit=10):
    data = _wiki_get({
        "action": "query", "generator": "search", "gsrsearch": query,
        "gsrnamespace": 6, "gsrlimit": int(limit), "prop": "imageinfo",
        "iiprop": "url|size|mime", "iiurlwidth": 1200,
    })
    pages = (data.get("query") or {}).get("pages") or {}
    return list(pages.values())


def _wiki_category(name, limit=20):
    title = "Category:" + name.replace(" ", "_")
    data = _wiki_get({
        "action": "query", "generator": "categorymembers", "gcmtitle": title,
        "gcmtype": "file", "gcmlimit": int(limit), "prop": "imageinfo",
        "iiprop": "url|size|mime", "iiurlwidth": 1200,
    })
    pages = (data.get("query") or {}).get("pages") or {}
    return list(pages.values())


def _fold_name(s):
    return "".join(ch for ch in (s or "").lower() if ch.isalnum() or ch.isspace()).strip()


def _wiki_score(page, name, from_category=False):
    info = (page.get("imageinfo") or [{}])[0]
    mime = (info.get("mime") or "").lower()
    if mime not in ("image/jpeg", "image/png", "image/webp"):
        return -1
    title = (page.get("title") or "").lower()
    if any(w in title for w in SKIP_WORDS):
        return -1
    width = int(info.get("width") or 0)
    height = int(info.get("height") or 0)
    if width < 400 or height < 400:
        return -1
    folded_title = _fold_name(title.replace("file:", ""))
    last = _fold_name(name.split()[-1] if name else "")
    full = _fold_name(name)
    named = bool(last and last in folded_title) or bool(full and full.replace(" ", "") in folded_title.replace(" ", ""))
    if not named and not from_category:
        return -1
    score = min(width, 4000) / 400
    if named:
        score += 8
    if any(w in title for w in ACTION_WORDS):
        score += 6
    if "crop" in title:
        score += 2
    if height >= width:
        score += 2
    return score


def _wiki_rank(pages, name, from_category=False):
    ranked = []
    for page in pages:
        title = page.get("title") or ""
        score = _wiki_score(page, name, from_category=from_category)
        if score < 0:
            continue
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or info.get("url")
        if not url:
            continue
        ranked.append({
            "url": url,
            "thumb": info.get("thumburl") or url,
            "label": title.replace("File:", ""),
            "source": "wikimedia",
            "score": score,
        })
    ranked.sort(key=lambda c: -c["score"])
    return ranked


def wikimedia_candidates(name, limit=5):
    if fixtures_mode() or not name:
        return []
    ranked, seen = [], set()
    try:
        for c in _wiki_rank(_wiki_category(name, limit=24), name, from_category=True):
            if c["label"] not in seen:
                seen.add(c["label"])
                ranked.append(c)
    except Exception:
        pass
    if len(ranked) < limit:
        for q in (f"{name} baseball", f"{name} batting", name):
            try:
                pages = _wiki_search(q, limit=12)
            except Exception:
                continue
            for c in _wiki_rank(pages, name, from_category=False):
                if c["label"] not in seen:
                    seen.add(c["label"])
                    ranked.append(c)
            if len(ranked) >= limit:
                break
    ranked.sort(key=lambda c: -c["score"])
    return ranked[:limit]


def lookup(mlbam, force=False):
    """Cached auto-photo lookup for one player. Empty/offline in fixtures mode."""
    mlbam = int(mlbam)
    if fixtures_mode():
        return {"auto": None, "candidates": []}
    cached = db.get_photo_cache(mlbam)
    if cached and not force:
        age = time.time() - cached["fetched"]
        payload = cached["payload"] or {}
        ttl = CACHE_SECONDS if (payload.get("auto") or payload.get("candidates")) else EMPTY_CACHE_SECONDS
        if age < ttl:
            return payload

    name = _player_name(mlbam)
    candidates = []
    auto = None

    vertical = mlb_photo_if_real(mlb_action_vertical(mlbam))
    hero = None if vertical else mlb_photo_if_real(mlb_action_hero(mlbam))
    action = vertical or hero
    if action:
        auto = {"url": action, "source": "mlb-action", "label": "MLB action photo"}
        candidates.append({**auto, "thumb": action})

    wiki = wikimedia_candidates(name, limit=5)
    for c in wiki:
        candidates.append(c)
        if auto is None:
            auto = {"url": c["url"], "source": "wikimedia", "label": c["label"]}

    head = mlb_photo_if_real(mlb_headshot(mlbam))
    if head:
        candidates.append({
            "url": head, "thumb": head, "label": "MLB headshot", "source": "mlb-headshot",
        })
        if auto is None:
            auto = {"url": head, "source": "mlb-headshot", "label": "MLB headshot"}

    payload = {"auto": auto, "candidates": candidates[:6]}
    db.save_photo_cache(mlbam, payload)
    return payload


def validate_image_url(url):
    """Allow only http(s) image URLs. Reject javascript:, data:, and private hosts."""
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Use an http:// or https:// image link.")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("That image link is not valid.")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
        raise ValueError("That image link is not allowed.")
    try:
        ip = ipaddress.ip_address(host)
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise ValueError("That image link is not allowed.")
    except ValueError as e:
        if "not allowed" in str(e) or "not valid" in str(e):
            raise
        # hostname, not an IP literal
        if not fixtures_mode():
            try:
                for info in socket.getaddrinfo(host, None):
                    addr = ipaddress.ip_address(info[4][0])
                    if (addr.is_private or addr.is_loopback or addr.is_link_local
                            or addr.is_reserved or addr.is_multicast or addr.is_unspecified):
                        raise ValueError("That image link is not allowed.")
            except socket.gaierror:
                pass
    if len(raw) > 2000:
        raise ValueError("That image link is too long.")
    return raw


def _sniff_mime(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def process_upload(raw, content_type=""):
    if not raw:
        raise ValueError("Choose a JPEG, PNG, or WebP photo.")
    if len(raw) > MAX_UPLOAD:
        raise ValueError("That file is larger than 8 MB.")
    mime = _sniff_mime(raw)
    declared = (content_type or "").split(";")[0].strip().lower()
    if mime is None or (declared and declared not in ALLOWED_MIME and declared != "application/octet-stream"):
        raise ValueError("Use a JPEG, PNG, or WebP photo.")
    try:
        from PIL import Image
        im = Image.open(BytesIO(raw))
        im = im.convert("RGB")
        im.thumbnail((1600, 1600))
        out = BytesIO()
        im.save(out, format="JPEG", quality=85, optimize=True)
        return out.getvalue(), "image/jpeg"
    except Exception:
        raise ValueError("That file isn't a photo this site can read.")


def current_focus(mlbam, year, kind):
    row = db.get_card_photo(mlbam, year, kind)
    focus = (row or {}).get("focus") or "top"
    return "center" if focus == "center" else "top"


def resolve(mlbam, year, kind):
    """What the /photo endpoint should serve.

    Returns dict: kind upload|redirect|missing, plus bytes or url.
    """
    row = db.get_card_photo(mlbam, year, kind)
    if row and row.get("source") == "upload" and row.get("data"):
        return {"kind": "upload", "data": row["data"], "mime": row.get("mime") or "image/jpeg"}
    if row and row.get("source") == "url" and row.get("url"):
        try:
            url = validate_image_url(row["url"])
        except ValueError:
            url = None
        if url:
            return {"kind": "redirect", "url": url}
    found = lookup(mlbam)
    auto = (found or {}).get("auto") or {}
    if auto.get("url"):
        return {"kind": "redirect", "url": auto["url"]}
    return {"kind": "missing"}


def picker_state(mlbam, year, kind):
    row = db.get_card_photo(mlbam, year, kind) or {}
    found = lookup(mlbam) if mlbam else {"auto": None, "candidates": []}
    custom = row.get("source") in ("url", "upload")
    stamp = ""
    if row.get("updated"):
        stamp = str(int(row["updated"].timestamp())) if hasattr(row["updated"], "timestamp") else ""
    return {
        "candidates": found.get("candidates") or [],
        "custom": custom,
        "source": row.get("source") or "auto",
        "url": row.get("url") or "",
        "focus": current_focus(mlbam, year, kind),
        "offline": fixtures_mode(),
        "stamp": stamp,
        "auto_label": ((found.get("auto") or {}).get("label") or ""),
    }
