"""Card photos: MLB action shots, Wikimedia Commons, Openverse/Flickr, custom URL/upload.

Auto lookup order:
  1. MLB vertical/hero action shot, when the card's season and team still
     match the player's current uniform
  2. Wikimedia Commons and Openverse/Flickr CC photos scored for the player,
     team, year, photographer, resolution, and game-action quality
  3. MLB current action/headshot as a fallback
  4. none (the card shows the team-colored gradient)

MLB's photo CDN only serves `.../current` URLs (year-specific paths 404), so
historical or team-switch cards lean on Wikimedia and Openverse. Generic MLB
placeholders are detected by matching the official generic image hashes.
Lookups are cached per player + season + team. DATA_MODE=fixtures skips the
network.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import quote, urlparse

import requests

from showdown import players
from . import db
from . import photoframe

USER_AGENT = "MLBGAME card builder (personal, non-commercial; https://github.com/alexhadley1996/MLBGAME)"
# A found photo is kept until someone changes it (picker) or forces a fresh lookup.
CACHE_SECONDS = 100 * 365 * 86400
EMPTY_CACHE_SECONDS = 30 * 60
ANALYZE_TOP = 6
ANALYSIS_TIMEOUT = 4
MAX_UPLOAD = 8 * 1024 * 1024
MAX_REMOTE = 12 * 1024 * 1024
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp", "image/jpg"}
MLB = "https://img.mlbstatic.com/mlb-photos/image/upload"
STATSAPI = "https://statsapi.mlb.com/api/v1"
OPENVERSE = "https://api.openverse.org/v1/images/"
FLICKR_FEED = "https://www.flickr.com/services/feeds/photos_public.gne"
OPENVERSE_TIMEOUT = 6
FLICKR_TIMEOUT = 6

# Known generic MLB placeholders (etag/md5). Runtime also hashes the official
# generic URLs so a CDN change still gets caught.
KNOWN_GENERIC_HASHES = {
    "d1f3f6450c1841bc4f8fd0371b9c907b",  # action/hero sunset lights
    "1331818ec47bbddda4424fe0b8dc5304",  # action/vertical generic
    "622900d784340b8721a12436d0c71e39",  # headshot/67 home-plate graphic
    "1769f8f765a09bb8512b402e9865867b",  # headshot/silo generic
    "a1ad7d2b7386e9748dc91f64bfe0e3ef",  # resized generic vertical (w_720)
}

ACTION_WORDS = (
    "batting", "pitching", "swing", "throw", "pitch", "hit", "fielding",
    "slide", "running", "game", "action", "at bat", "at-bat", "delivery",
)
SKIP_WORDS = (
    "logo", "signature", "autograph", "map", "jersey", "cap", "hat",
    "stadium", "ballpark only", "wordmark", "facade", "façade", "signage",
    "statue", "ticket", "program cover",
    # Reject scanned baseball/trading cards and printed memorabilia graphics
    # (avoid bare "card" so St. Louis Cardinals photos are never excluded).
    "baseball card", "trading card", "rookie card", "sports card",
    "player card", "tobacco card", "cabinet card", "card front", "card back",
    "postcard", "topps", "bowman", "fleer", "donruss", "upper deck",
    "goudey", "t206", "t205", "t202", "o-pee-chee", "panini",
    "magazine cover", "book cover", "plaque", "bobblehead", "memorabilia",
    "caricature", "cartoon", "illustration", "comic", "postage stamp",
    "beckett", "psa 10", "psa 9", "psa 8", "psa 7",
)
BLOCKED_IMAGE_DOMAINS = (
    "shutterstock.com", "istockphoto.com", "alamy.com", "123rf.com",
    "dreamstime.com", "depositphotos.com", "vecteezy.com", "gettyimages.com",
    "ebay.com", "ebayimg.com", "psacard.com", "beckett.com", "comc.com",
    "tcdb.com", "tradingcarddb.com", "cardboardconnection.com",
    "pwccmarketplace.com", "goldin.co", "sportsmemorabilia.com",
    "pristineauction.com", "worthpoint.com", "mercari.com", "etsy.com",
    "amazon.com", "media-amazon.com",
)


def _blocked_domain(url):
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in BLOCKED_IMAGE_DOMAINS)


GROUP_WORDS = (
    " with ", " and ", " vs ", " versus ", "teammates", "group photo",
    "group shot", "ceremony", "opening ceremonies",
)
WEAK_SCENE_WORDS = (
    "batting practice", "bp session", "warmup", "warm-up", "warm up",
    "warming up", "bullpen", "in the dugout", "dugout candid",
    "press conference", "interview", "award ceremony", "awards ceremony",
    "autograph", "signing session", "red carpet", "media day",
    "workout day", "all-star workout", "all star workout",
    "stretching", "on-deck circle candid",
)
GAME_ACTION_WORDS = (
    "batting", "pitching", "swing", "at bat", "at-bat", "delivery",
    "in action", "game action", "during the game", "slides", "sliding",
)
PHOTOGRAPHERS = (
    "keith allison", "all-pro reels", "all pro reels", "erik drost",
    "minda haas", "minda haas kuhlmann", "doug pensinger",
    "jeff kowalsky", "patrick smith", "elsa garrison",
)

_generic_hashes = set(KNOWN_GENERIC_HASHES)
_generic_loaded = False
_current_team_ids = {}


def _weak_scene(blob_l):
    return any(w in (blob_l or "") for w in WEAK_SCENE_WORDS)


def _game_action(blob_l):
    text = (blob_l or "").replace("batting practice", " ")
    return any(w in text for w in GAME_ACTION_WORDS)


def _quality_bonus(blob_l, width, height, title_l=""):
    """Resolution, photographer, and scene adjustments shared by photo sources."""
    score = 0.0
    width = int(width or 0)
    height = int(height or 0)
    if width >= 1600:
        score += 6
    elif width >= 1000:
        score += 4
    elif width and width < 700:
        score -= 5
    if any(name in (blob_l or "") for name in PHOTOGRAPHERS):
        score += 8
    if _weak_scene(blob_l):
        score -= 16
    if "crop" in (title_l or "") or "cropped" in (blob_l or ""):
        score -= 3
    if height and width and height >= width:
        score += 1
    return score


def fixtures_mode():
    return os.environ.get("DATA_MODE", "").lower() == "fixtures"


def mlb_action_vertical(mlbam):
    return f"{MLB}/v1/people/{int(mlbam)}/action/vertical/current"


def mlb_action_hero(mlbam):
    return f"{MLB}/v1/people/{int(mlbam)}/action/hero/current"


def mlb_headshot(mlbam):
    return f"{MLB}/v1/people/{int(mlbam)}/headshot/67/current"


def photo_src(mlbam, year, kind, stamp=None, team=None):
    if not mlbam:
        return ""
    url = f"/photo/{int(mlbam)}/{int(year)}/{kind}"
    params = []
    if stamp:
        params.append(f"v={quote(str(stamp))}")
    if team:
        params.append(f"team={quote(str(team).strip().upper())}")
    if params:
        url += "?" + "&".join(params)
    return url


def _session():
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def _fetch_bytes(url, timeout=20, max_bytes=None):
    r = _session().get(url, timeout=timeout, allow_redirects=True, stream=True)
    if r.status_code != 200:
        return None, None, None
    limit = min(MAX_REMOTE, max_bytes) if max_bytes else MAX_REMOTE
    chunks, n = [], 0
    for chunk in r.iter_content(64 * 1024):
        n += len(chunk)
        if n > limit:
            r.close()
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
        data, mime, etag = _fetch_bytes(url, timeout=LIVE_TIMEOUT, max_bytes=ANALYSIS_MAX_BYTES)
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


def _fold_name(s):
    return "".join(ch for ch in (s or "").lower() if ch.isalnum() or ch.isspace()).strip()


def _name_parts(name):
    folded = _fold_name(name)
    parts = [p for p in folded.split() if p not in {"jr", "sr", "ii", "iii", "iv"}]
    first = parts[0] if parts else ""
    last = parts[-1] if parts else ""
    return folded, first, last


def _team_words(team):
    from .cardface import team_info
    info = team_info(team)
    name = _fold_name(info.get("name") or "")
    parts = name.split()
    words = set()
    if name:
        words.add(name)
        words.add(name.replace(" ", ""))
    if parts:
        words.add(parts[-1])
        if parts[-1] in {"sox", "jays"} and len(parts) >= 2:
            words.add(" ".join(parts[-2:]))
        if len(parts) >= 2 and parts[0] not in {"los", "san", "new", "st", "saint"}:
            words.add(parts[0])
    abbr = _fold_name(team or "")
    if abbr:
        words.add(abbr)
    extras = {
        "diamondbacks": ("arizona diamondbacks", "dbacks"),
        "angels": ("los angeles angels", "anaheim", "halos"),
        "yankees": ("yanks",),
        "dodgers": (),
    }
    nick = parts[-1] if parts else ""
    words.update(extras.get(nick, ()))
    return {w for w in words if len(w) >= 3}


def current_team_id(mlbam):
    """MLB club id for the player's current team, or None if unknown/offline."""
    if fixtures_mode() or not mlbam:
        return None
    mlbam = int(mlbam)
    if mlbam in _current_team_ids:
        return _current_team_ids[mlbam]
    tid = None
    try:
        r = _session().get(f"{STATSAPI}/people/{mlbam}",
                           params={"hydrate": "currentTeam"}, timeout=12)
        r.raise_for_status()
        person = (r.json().get("people") or [{}])[0]
        tid = ((person.get("currentTeam") or {}).get("id"))
        if tid is not None:
            tid = int(tid)
    except Exception:
        tid = None
    _current_team_ids[mlbam] = tid
    return tid


def mlb_current_matches_card(mlbam, year=None, team=None):
    """True when MLB's `current` photo is a reasonable match for this card."""
    if not year:
        return True
    year = int(year)
    now_year = datetime.now(timezone.utc).year
    if year < now_year:
        return False
    if not team:
        return True
    from .cardface import team_info
    card_id = team_info(team).get("id")
    live_id = current_team_id(mlbam)
    if card_id and live_id and int(card_id) != int(live_id):
        return False
    return True


def _wiki_get(params, retries=4, timeout=None):
    """Commons GET with a short retry when search is busy (the live card lookup
    passes retries=1: it never waits on a busy search)."""
    last = None
    for attempt in range(retries):
        r = _session().get("https://commons.wikimedia.org/w/api.php",
                           params={**params, "format": "json"}, timeout=timeout or LIVE_TIMEOUT)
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


_WIKI_INFO = {
    "prop": "imageinfo",
    "iiprop": "url|size|mime|extmetadata",
    "iiextmetadatafilter": "ImageDescription|ObjectName|Categories|DateTimeOriginal|Artist|Credit|Attribution",
    "iiurlwidth": 1200,
}


def _wiki_pages(params, max_rounds=6, retries=4):
    """Follow MediaWiki continue so generator+imageinfo results are complete."""
    pages = {}
    cont = {}
    for _ in range(max_rounds):
        data = _wiki_get({**params, **cont}, retries=retries)
        for pid, page in ((data.get("query") or {}).get("pages") or {}).items():
            old = pages.get(str(pid)) or {}
            merged = {**old, **page}
            if old.get("imageinfo") and not page.get("imageinfo"):
                merged["imageinfo"] = old["imageinfo"]
            pages[str(pid)] = merged
        nxt = data.get("continue")
        if not nxt:
            break
        cont = nxt
    return list(pages.values())


def _wiki_search(query, limit=10):
    return _wiki_pages({
        "action": "query", "generator": "search", "gsrsearch": query,
        "gsrnamespace": 6, "gsrlimit": int(limit), **_WIKI_INFO,
    })


def _wiki_category(name, limit=20, title=None, max_rounds=6):
    title = title or ("Category:" + name.replace(" ", "_"))
    return _wiki_pages({
        "action": "query", "generator": "categorymembers", "gcmtitle": title,
        "gcmtype": "file", "gcmlimit": int(limit), **_WIKI_INFO,
    }, max_rounds=max_rounds, retries=1)


def _meta_value(info, key):
    raw = ((info.get("extmetadata") or {}).get(key) or {}).get("value") or ""
    return re.sub(r"<[^>]+>", " ", str(raw))


def _wiki_fields(page):
    info = (page.get("imageinfo") or [{}])[0]
    title = page.get("title") or ""
    desc = _meta_value(info, "ImageDescription")
    obj = _meta_value(info, "ObjectName")
    cats = _meta_value(info, "Categories")
    date = _meta_value(info, "DateTimeOriginal")
    artist = " ".join((
        _meta_value(info, "Artist"),
        _meta_value(info, "Credit"),
        _meta_value(info, "Attribution"),
    ))
    blob = " ".join((title, obj, desc, cats, date, artist))
    return info, title, desc, blob, date


def _player_named(text, name):
    folded_text = _fold_name(text)
    compact = folded_text.replace(" ", "")
    full, first, last = _name_parts(name)
    if not last:
        return False
    if full and (full in folded_text or full.replace(" ", "") in compact):
        return True
    if first and last and first in folded_text and last in folded_text:
        return True
    # Distinctive last names in a title still identify the player.
    if last in folded_text and len(last) >= 5:
        return True
    return False


def _wiki_score(page, name, from_category=False, year=None, team=None):
    info, title, desc, blob, date = _wiki_fields(page)
    mime = (info.get("mime") or "").lower()
    if mime not in ("image/jpeg", "image/png", "image/webp"):
        return -1
    title_l = title.lower()
    blob_l = blob.lower()
    if any(w in title_l or w in blob_l for w in SKIP_WORDS):
        return -1
    if _weak_scene(blob_l) and not _game_action(blob_l):
        return -1
    width = int(info.get("width") or 0)
    height = int(info.get("height") or 0)
    if width < 400 or height < 400:
        return -1
    # Category membership is not enough: stadiums, signs, and group shots
    # often sit in a player's category. Require the player's name in the
    # title or description, not just the category list.
    named_title = _player_named(title, name)
    named_desc = _player_named(desc, name) or _player_named(_meta_value(info, "ObjectName"), name)
    if not named_title and not named_desc:
        return -1
    if not named_title and from_category and not named_desc:
        return -1
    padded_title = f" {title_l} "
    if any(w in padded_title for w in GROUP_WORDS):
        return -1
    score = min(width, 4000) / 400
    score += _quality_bonus(blob_l, width, height, title_l)
    if named_title:
        score += 10
    elif named_desc:
        score += 4
    if any(w in title_l or w in blob_l for w in ACTION_WORDS):
        score += 6
    if height >= width:
        score += 2

    years = {int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", blob)}
    if date:
        m = re.match(r"(\d{4})", date.strip())
        if m:
            years.add(int(m.group(1)))
    if year:
        year = int(year)
        if year in years:
            score += 8
        elif any(abs(year - y) == 1 for y in years):
            score += 4
        elif years and min(abs(year - y) for y in years) >= 4:
            score -= 3

    if team:
        words = _team_words(team)
        folded_blob = _fold_name(blob)
        if any(w in folded_blob for w in words):
            score += 7
        else:
            # Downrank photos that clearly name a different club.
            from .cardface import TEAMS
            other = False
            card_id = None
            try:
                from .cardface import team_info
                card_id = team_info(team).get("id")
            except Exception:
                card_id = None
            seen_ids = set()
            for abbr, info_t in TEAMS.items():
                tid = info_t.get("id")
                if not tid or tid in seen_ids or tid == card_id:
                    continue
                seen_ids.add(tid)
                other_words = _team_words(abbr)
                nick = _fold_name(info_t.get("name") or "").split()
                needles = {w for w in other_words if w == (nick[-1] if nick else "") or len(w) >= 6}
                if any(w in folded_blob for w in needles):
                    other = True
                    break
            if other:
                # A clearly labeled wrong-club photo should lose to a weaker
                # shot that at least matches the card's team or season.
                score -= 14
    return score


def _wiki_rank(pages, name, from_category=False, year=None, team=None):
    ranked = []
    for page in pages:
        title = page.get("title") or ""
        score = _wiki_score(page, name, from_category=from_category, year=year, team=team)
        if score < 0:
            continue
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or info.get("url")
        if not url:
            continue
        team_match = False
        if team:
            blob = _fold_name(_wiki_fields(page)[3])
            team_match = any(w in blob for w in _team_words(team) if len(w) >= 4)
        ranked.append({
            "url": url,
            "thumb": info.get("thumburl") or url,
            "label": title.replace("File:", ""),
            "source": "wikimedia",
            "score": score,
            "team_match": team_match,
        })
    ranked.sort(key=lambda c: -c["score"])
    return ranked


def wikimedia_candidates(name, limit=5, year=None, team=None):
    if fixtures_mode() or not name:
        return []
    ranked, seen = [], set()

    def _absorb(pages, from_category):
        for c in _wiki_rank(pages, name, from_category=from_category, year=year, team=team):
            if c["label"] not in seen:
                seen.add(c["label"])
                ranked.append(c)

    # Year categories hold the era-matched shots. Traded players can have 100+
    # files in one season, so pull a wide slice and let team scoring pick.
    if year:
        try:
            _absorb(_wiki_category(name, limit=200, title=f"Category:{name} in {int(year)}"), True)
        except Exception:
            pass
    try:
        _absorb(_wiki_category(name, limit=40), True)
    except Exception:
        pass
    if len(ranked) < limit:
        from .cardface import team_info
        team_name = team_info(team, year).get("name") if team else ""
        queries = []
        if team_name and year:
            queries.append(f"{name} {team_name} {year}")
        if year:
            queries.append(f"{name} {year} baseball")
        if team_name:
            queries.append(f"{name} {team_name} baseball")
        queries.extend((f"{name} baseball", f"{name} batting", name))
        for q in queries:
            try:
                pages = _wiki_search(q, limit=12)
            except Exception:
                continue
            for c in _wiki_rank(pages, name, from_category=False, year=year, team=team):
                if c["label"] not in seen:
                    seen.add(c["label"])
                    ranked.append(c)
            if len(ranked) >= limit:
                break
    ranked.sort(key=lambda c: -c["score"])
    if team:
        matched = [c for c in ranked if c.get("team_match")]
        if matched:
            rest = [c for c in ranked if not c.get("team_match")]
            ranked = matched + rest
    return ranked[:limit]


def _candidate_blob(item):
    tags = item.get("tags") or []
    tag_text = " ".join(
        (t.get("name") if isinstance(t, dict) else str(t)) for t in tags
    )
    return " ".join((
        str(item.get("title") or ""),
        str(item.get("creator") or ""),
        str(item.get("description") or ""),
        tag_text,
        str(item.get("foreign_landing_url") or ""),
    ))


def _score_open_photo(item, name, year=None, team=None):
    """Score an Openverse/Flickr hit with the same name/team/year/quality rules."""
    blob = _candidate_blob(item)
    blob_l = blob.lower()
    title_l = (item.get("title") or "").lower()
    if any(w in title_l or w in blob_l for w in SKIP_WORDS):
        return -1
    if _weak_scene(blob_l) and not _game_action(blob_l):
        return -1
    width = int(item.get("width") or 0)
    height = int(item.get("height") or 0)
    if width and height and (width < 400 or height < 400):
        return -1
    if not _player_named(blob, name):
        return -1
    padded = f" {title_l} "
    if any(w in padded for w in GROUP_WORDS):
        return -1
    score = min(width or 800, 4000) / 400
    score += _quality_bonus(blob_l, width, height, title_l)
    if _player_named(item.get("title") or "", name):
        score += 10
    else:
        score += 4
    if any(w in blob_l for w in ACTION_WORDS):
        score += 6
    years = {int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", blob)}
    if year:
        year = int(year)
        if year in years:
            score += 8
        elif any(abs(year - y) == 1 for y in years):
            score += 4
        elif years and min(abs(year - y) for y in years) >= 4:
            score -= 3
    team_match = False
    if team:
        words = _team_words(team)
        folded = _fold_name(blob)
        if any(w in folded for w in words):
            score += 7
            team_match = True
        else:
            from .cardface import TEAMS, team_info
            card_id = team_info(team).get("id")
            seen_ids = set()
            for abbr, info_t in TEAMS.items():
                tid = info_t.get("id")
                if not tid or tid in seen_ids or tid == card_id:
                    continue
                seen_ids.add(tid)
                nick = _fold_name(info_t.get("name") or "").split()
                needles = {w for w in _team_words(abbr) if w == (nick[-1] if nick else "") or len(w) >= 6}
                if any(w in folded for w in needles):
                    score -= 14
                    break
    return score, team_match


def _openverse_search(query, limit=8):
    r = _session().get(
        OPENVERSE,
        params={
            "q": query[:200],
            "page_size": int(limit),
            "license_type": "commercial",
            "category": "photograph",
            "mature": "false",
        },
        timeout=OPENVERSE_TIMEOUT,
    )
    if r.status_code == 429:
        raise RuntimeError("Openverse rate limited")
    r.raise_for_status()
    return r.json().get("results") or []


def _flickr_feed(tags, limit=8):
    r = _session().get(
        FLICKR_FEED,
        params={"tags": tags, "tagmode": "all", "format": "json", "nojsoncallback": 1},
        timeout=FLICKR_TIMEOUT,
    )
    r.raise_for_status()
    items = []
    for raw in (r.json().get("items") or [])[:limit]:
        media = (raw.get("media") or {}).get("m") or ""
        # Public feed thumbs are small; the _b replacement is the 1024px file.
        url = media.replace("_m.jpg", "_b.jpg") if media else ""
        items.append({
            "title": raw.get("title") or "",
            "creator": raw.get("author") or "",
            "description": raw.get("description") or "",
            "tags": [{"name": t} for t in str(raw.get("tags") or "").split()],
            "url": url,
            "thumbnail": media,
            "width": 1024 if url else 0,
            "height": 768 if url else 0,
            "foreign_landing_url": raw.get("link") or "",
        })
    return items


def openverse_candidates(name, limit=6, year=None, team=None):
    """CC Flickr/Wikimedia hits from Openverse, with a Flickr public-feed fallback."""
    if fixtures_mode() or not name:
        return []
    from .cardface import team_info
    team_name = team_info(team).get("name") if team else ""
    queries = []
    if team_name and year:
        queries.append(f"{name} {team_name} {year} baseball")
    if year:
        queries.append(f"{name} {year} baseball")
    queries.append(f"{name} baseball")
    hits = []
    source = "openverse"
    for q in queries:
        try:
            hits = _openverse_search(q, limit=10)
        except Exception:
            hits = []
        if hits:
            break
    if not hits:
        source = "flickr"
        tag = "".join(ch for ch in name.lower() if ch.isalnum())
        try:
            hits = _flickr_feed(f"{tag},baseball", limit=10)
        except Exception:
            hits = []
    ranked, seen = [], set()
    for item in hits:
        scored = _score_open_photo(item, name, year=year, team=team)
        if scored == -1:
            continue
        score, team_match = scored
        url = item.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
        ranked.append({
            "url": url,
            "thumb": item.get("thumbnail") or url,
            "label": item.get("title") or "Openverse photo",
            "source": source,
            "score": score,
            "team_match": team_match,
            "creator": item.get("creator") or "",
        })
    ranked.sort(key=lambda c: -c["score"])
    if team:
        matched = [c for c in ranked if c.get("team_match")]
        if matched:
            ranked = matched + [c for c in ranked if not c.get("team_match")]
    return ranked[:limit]


def _team_query_name(team):
    if not team:
        return ""
    from .cardface import team_info
    info = team_info(team) or {}
    return (info.get("name") or team).strip()


def _score_web_photo(url, thumb, title, width, height, name, year=None, team=None, source="web"):
    if not url or not url.startswith(("http://", "https://")):
        return None
    if _blocked_domain(url):
        return None
    low_url = url.lower()
    if any(low_url.endswith(ext) for ext in (".svg", ".gif", ".ico", ".webp.svg")):
        return None
    title_l = (title or "").lower()
    blob_l = f"{title_l} {low_url}"
    if any(w in blob_l for w in SKIP_WORDS):
        return None
    if _weak_scene(blob_l) and not _game_action(blob_l):
        return None
    if not _player_named(title or "", name) and not _player_named(low_url, name):
        return None
    padded = f" {title_l} "
    if any(w in padded for w in GROUP_WORDS):
        return None
    w, h = int(width or 0), int(height or 0)
    if (w and w < 400) or (h and h < 400):
        return None
    score = 18.0 + min(w, 2400) / 400.0
    score += _quality_bonus(blob_l, w or 800, h or 800, title_l)
    if any(word in blob_l for word in ACTION_WORDS):
        score += 6.0
    if h >= w and h > 0:
        score += 3.0
    if year and str(year) in blob_l:
        score += 6.0
    if team:
        words = _team_words(team)
        folded = _fold_name(blob_l)
        if any(tw in folded for tw in words):
            score += 6.0
    return {
        "url": url,
        "thumb": thumb or url,
        "label": (title or f"{name} ({source})")[:120],
        "source": source,
        "score": round(score, 2),
    }


def brave_image_candidates(name, limit=6, year=None, team=None):
    key = (os.environ.get("BRAVE_SEARCH_API_KEY") or "").strip()
    if not key or not name:
        return []
    team_name = _team_query_name(team)
    q = f'"{name}" {year or ""} {team_name} baseball action'.strip()
    try:
        r = _session().get(
            "https://api.search.brave.com/res/v1/images/search",
            params={"q": q, "count": 15, "safesearch": "strict"},
            headers={"X-Subscription-Token": key, "Accept": "application/json"},
            timeout=6,
        )
        if r.status_code != 200:
            return []
        items = (r.json() or {}).get("results") or []
    except Exception:
        return []
    out = []
    for it in items:
        props = it.get("properties") or {}
        url = props.get("url") or it.get("url") or ""
        thumb = (it.get("thumbnail") or {}).get("src") or url
        cand = _score_web_photo(
            url, thumb, it.get("title") or "",
            props.get("width") or 0, props.get("height") or 0,
            name, year=year, team=team, source="brave",
        )
        if cand:
            out.append(cand)
    out.sort(key=lambda c: -c["score"])
    return out[:limit]


def google_cse_candidates(name, limit=6, year=None, team=None):
    key = (os.environ.get("GOOGLE_CSE_API_KEY") or "").strip()
    cx = (os.environ.get("GOOGLE_CSE_CX") or "").strip()
    if not key or not cx or not name:
        return []
    team_name = _team_query_name(team)
    q = f'"{name}" {year or ""} {team_name} baseball action'.strip()
    try:
        r = _session().get(
            "https://www.googleapis.com/customsearch/v1",
            params={
                "key": key, "cx": cx, "q": q, "searchType": "image",
                "imgType": "photo", "imgSize": "large", "safe": "active", "num": 10,
            },
            timeout=6,
        )
        if r.status_code != 200:
            return []
        items = (r.json() or {}).get("items") or []
    except Exception:
        return []
    out = []
    for it in items:
        img = it.get("image") or {}
        cand = _score_web_photo(
            it.get("link") or "", img.get("thumbnailLink") or "",
            it.get("title") or "", img.get("width") or 0, img.get("height") or 0,
            name, year=year, team=team, source="google",
        )
        if cand:
            out.append(cand)
    out.sort(key=lambda c: -c["score"])
    return out[:limit]


def duckduckgo_image_candidates(name, limit=6, year=None, team=None):
    if (os.environ.get("DISABLE_WEB_IMAGE_SEARCH") or "").strip() == "1" or not name:
        return []
    team_name = _team_query_name(team)
    q = f"{name} {year or ''} {team_name} baseball action".strip()
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
    try:
        sess = _session()
        r1 = sess.get(
            "https://duckduckgo.com/",
            params={"q": q, "iax": "images", "ia": "images"},
            headers=headers,
            timeout=5,
        )
        if r1.status_code != 200:
            return []
        m = re.search(r"vqd=([\d-]+)", r1.text) or re.search(r"vqd='([^']+)'", r1.text)
        if not m:
            return []
        r2 = sess.get(
            "https://duckduckgo.com/i.js",
            params={"l": "us-en", "o": "json", "q": q, "vqd": m.group(1), "f": ",,,,,", "p": "1"},
            headers={**headers, "Referer": "https://duckduckgo.com/"},
            timeout=5,
        )
        if r2.status_code != 200:
            return []
        items = (r2.json() or {}).get("results") or []
    except Exception:
        return []
    out = []
    for it in items[:25]:
        cand = _score_web_photo(
            it.get("image") or "", it.get("thumbnail") or "",
            it.get("title") or "", it.get("width") or 0, it.get("height") or 0,
            name, year=year, team=team, source="web",
        )
        if cand:
            out.append(cand)
    out.sort(key=lambda c: -c["score"])
    return out[:limit]


def web_image_candidates(name, limit=6, year=None, team=None):
    """Search configured web image APIs (Brave / Google CSE), falling back to DDG."""
    if os.environ.get("BRAVE_SEARCH_API_KEY"):
        got = brave_image_candidates(name, limit=limit, year=year, team=team)
        if got:
            return got
    if os.environ.get("GOOGLE_CSE_API_KEY") and os.environ.get("GOOGLE_CSE_CX"):
        got = google_cse_candidates(name, limit=limit, year=year, team=team)
        if got:
            return got
    return duckduckgo_image_candidates(name, limit=limit, year=year, team=team)


# Automatic photo search is OFF: cards use the curated photo library, then a
# silhouette. The search below is kept for AUTO_PHOTOS=1 only.
AUTO_PHOTOS = os.environ.get("AUTO_PHOTOS", "0").strip().lower() in {"1", "true", "yes", "on"}

# ---------------------------------------------------- strict live search ---
# Showdown Bot style: the photo library comes first (see resolve); this live
# search is only the backup, and it would rather show a silhouette than the
# wrong player. Sources: MLB portraits (only when not MLB's generic
# placeholder), the player's own Wikidata entry matched by MLB player ID
# (exact), and his Wikimedia Commons categories with the full name required.
LIVE_BUDGET = 7.0            # seconds for the whole live lookup
LIVE_TIMEOUT = 4.0           # any single request
ANALYSIS_RESERVE = 1.5       # seconds kept back for checking faces
LOOKUP_VERSION = 2           # cached lookups from older, looser searches are redone
SOURCE_LABELS = {
    "mlb-action": "MLB action photo",
    "mlb-headshot": "MLB headshot",
    "wikidata": "Wikipedia / Wikidata (exact player)",
    "wikimedia": "Wikimedia Commons",
    "openverse": "Openverse",
    "flickr": "Flickr",
    "brave": "Web search",
    "google": "Web search",
    "web": "Web search",
}
_GROUP_TITLE = re.compile(r"\s(?:and|&|vs\.?|with)\s", re.I)


def _full_name_in(text, name):
    full, _first, _last = _name_parts(name)
    folded = _fold_name(text)
    return bool(full) and (full in folded or full.replace(" ", "") in folded.replace(" ", ""))


def group_title(title):
    """True for captions naming several people ("A, B and C", "A vs. B")."""
    base = re.sub(r"\.(jpe?g|png|webp|gif|tiff?)$", "", (title or "").replace("File:", ""), flags=re.I)
    return "," in base or bool(_GROUP_TITLE.search(base))


def _strict_pages(pages, name):
    """Commons files whose title or categories carry the full name, minus group shots."""
    keep = []
    for page in pages:
        info, title, _desc, _blob, _date = _wiki_fields(page)
        cats = _meta_value(info, "Categories")
        if not (_full_name_in(title, name) or _full_name_in(cats, name)):
            continue
        if group_title(title):
            continue
        keep.append(page)
    return keep


def commons_candidates(name, year=None, team=None, limit=6, mlbam=None):
    """The player's Commons categories only (no full-text search: it throttles)."""
    if fixtures_mode() or not name:
        return []
    out, seen = [], set()
    cats = commons_category_names(mlbam, name)
    titles = ([f"Category:{c} in {int(year)}" for c in cats] if year else []) + [f"Category:{c}" for c in cats]
    for t in titles:
        try:
            pages = _wiki_category(name, limit=60, title=t, max_rounds=2)
        except Exception:
            continue
        for c in _wiki_rank(_strict_pages(pages, name), name, from_category=True, year=year, team=team):
            if c["url"] not in seen:
                seen.add(c["url"])
                c["source"] = "wikimedia"
                out.append(c)
    if team:
        out.sort(key=lambda c: (not c.get("team_match"), -c["score"]))
    return out[:limit]


def _wd_get(host, params):
    r = _session().get(f"https://{host}/w/api.php", params={**params, "format": "json"},
                       timeout=LIVE_TIMEOUT)
    r.raise_for_status()
    return r.json()


_WD_CACHE = {}


def _wikidata_entity(mlbam):
    """{qid, files, enwiki, commonscat} for the player's own Wikidata entry, found
    by his MLB player ID (P3541); None if there isn't exactly one. Kept in memory."""
    key = int(mlbam)
    if key in _WD_CACHE:
        return _WD_CACHE[key]
    hits = (_wd_get("www.wikidata.org", {"action": "query", "list": "search", "srlimit": 2,
                                         "srsearch": f"haswbstatement:P3541={key}"})
            .get("query") or {}).get("search") or []
    if len(hits) != 1:
        _WD_CACHE[key] = None                       # none, or ambiguous: don't guess
        return None
    qid = hits[0]["title"]
    ent = (_wd_get("www.wikidata.org", {"action": "wbgetentities", "ids": qid,
                                        "props": "claims|sitelinks", "sitefilter": "enwiki"})
           .get("entities") or {}).get(qid) or {}
    claims = ent.get("claims") or {}

    def values(prop, n=2):
        out = []
        for claim in claims.get(prop, [])[:n]:
            v = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(v, str):
                out.append(v)
        return out
    info = {"qid": qid, "files": values("P18"), "commonscat": (values("P373", 1) or [None])[0],
            "enwiki": ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title")}
    if len(_WD_CACHE) > 2000:
        _WD_CACHE.clear()
    _WD_CACHE[key] = info
    return info


def wikidata_candidates(mlbam, name=""):
    """Lead image of the player's own Wikidata/Wikipedia entry, found through his
    MLB player ID (Wikidata property P3541), so it can't be someone else."""
    if fixtures_mode() or not mlbam:
        return []
    info = _wikidata_entity(mlbam)
    if not info:
        return []
    files = list(info["files"])
    if info.get("enwiki"):
        try:
            pages = (_wd_get("en.wikipedia.org", {"action": "query", "prop": "pageimages",
                                                  "piprop": "name", "titles": info["enwiki"],
                                                  "redirects": 1})
                     .get("query") or {}).get("pages") or {}
            for page in pages.values():
                if page.get("pageimage") and page["pageimage"] not in files:
                    files.append(page["pageimage"])
        except Exception:
            pass
    if not files:
        return []
    data = _wiki_get({"action": "query", "titles": "|".join("File:" + f for f in files[:3]),
                      **_WIKI_INFO}, retries=1)
    out = []
    for page in ((data.get("query") or {}).get("pages") or {}).values():
        info_i = (page.get("imageinfo") or [{}])[0]
        url = info_i.get("thumburl") or info_i.get("url")
        title = page.get("title") or ""
        if not url or group_title(title):
            continue
        out.append({"url": url, "thumb": info_i.get("thumburl") or url, "source": "wikidata",
                    "label": title.replace("File:", ""), "score": 30.0, "exact": True})
    return out


def commons_category_names(mlbam, name):
    """The player's Commons category: Wikidata's exact one (P373) when known,
    plus one built from his name ("Ken Griffey" vs "Ken Griffey Jr.")."""
    names = []
    try:
        info = _wikidata_entity(mlbam) if mlbam else None
        if info and info.get("commonscat"):
            names.append(info["commonscat"])
    except Exception:
        pass
    if name and name not in names:
        names.append(name)
    return names


def _analyze_within(cands, deadline):
    """Face check and framing for candidates, two at a time, within the time left."""
    left = deadline - time.monotonic()
    if not cands or left < 0.5:
        for c in cands:
            _apply_fallback_framing(c)
        return cands
    pool = ThreadPoolExecutor(max_workers=ANALYSIS_WORKERS)
    futs = {pool.submit(inspect_candidate, c): c for c in cands}
    done, _ = wait(futs, timeout=left)
    pool.shutdown(wait=False, cancel_futures=True)
    for f, c in futs.items():
        if f not in done or f.exception() is not None:
            _apply_fallback_framing(c)
            c["faces"] = None
    return cands


def _cache_has_bad_auto(payload):
    auto = (payload or {}).get("auto") or {}
    if not auto:
        return False
    url = (auto.get("url") or "").lower()
    label = (auto.get("label") or "").lower()
    blob = f"{label} {url}"
    return _blocked_domain(url) or any(w in blob for w in SKIP_WORDS)


def _empty_lookup(pending=False):
    return {"auto": None, "candidates": [], "pending": pending}


_lookup_locks = {}
_lookup_locks_guard = __import__("threading").Lock()


def _lookup_lock(key):
    with _lookup_locks_guard:
        return _lookup_locks.setdefault(key, __import__("threading").Lock())


def lookup(mlbam, year=None, team=None, force=False, fetch=True):
    """Cached auto-photo lookup (see _lookup). The card page and its /photo
    request often ask at the same moment: only one runs the live search, the
    other waits and reads its result."""
    if not fetch or fixtures_mode():
        return _lookup(mlbam, year, team, force, fetch)
    key = (int(mlbam), int(year) if year else None, (team or "").strip().upper() or None)
    with _lookup_lock(key):
        return _lookup(mlbam, year, team, force, fetch)


def _lookup(mlbam, year=None, team=None, force=False, fetch=True):
    """Cached auto-photo lookup for one player-season. Empty/offline in fixtures mode.

    fetch=False returns a cached payload or a pending stub without hitting the
    network, so HTML renders stay fast on a cache miss.
    """
    mlbam = int(mlbam)
    year = int(year) if year else None
    team = (team or "").strip().upper() or None
    if fixtures_mode():
        return _empty_lookup()
    cached = db.get_photo_cache(mlbam, year, team)
    if cached and not force:
        age = time.time() - cached["fetched"]
        payload = cached["payload"] or {}
        ttl = CACHE_SECONDS if (payload.get("auto") or payload.get("candidates")) else EMPTY_CACHE_SECONDS
        fresh_kind = payload.get("v") == LOOKUP_VERSION
        if age < ttl and fresh_kind and _cache_has_framing(payload) and _cache_zoom_ok(payload) and not _cache_has_bad_auto(payload):
            payload = dict(payload)
            payload["pending"] = False
            return payload
        if not fetch and fresh_kind:
            payload = dict(payload)
            payload["pending"] = False
            return payload
    if not fetch:
        return _empty_lookup(pending=True)

    name = _player_name(mlbam)
    deadline = time.monotonic() + LIVE_BUDGET

    def _safe(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            return None

    def _mlb_action():
        v = mlb_photo_if_real(mlb_action_vertical(mlbam))
        return v or mlb_photo_if_real(mlb_action_hero(mlbam))

    pool = ThreadPoolExecutor(max_workers=5)
    futs = {
        "prefer": _ctx_submit(pool, _safe, mlb_current_matches_card, mlbam, year, team),
        "action": _ctx_submit(pool, _safe, _mlb_action),
        "head": _ctx_submit(pool, _safe, mlb_photo_if_real, mlb_headshot(mlbam)),
        "wikidata": _ctx_submit(pool, _safe, wikidata_candidates, mlbam, name),
        "commons": _ctx_submit(pool, _safe, commons_candidates, name, year, team, 6, mlbam),
    }
    done, _ = wait(futs.values(), timeout=max(0.5, deadline - time.monotonic() - ANALYSIS_RESERVE))
    pool.shutdown(wait=False, cancel_futures=True)
    got = {k: (f.result() if f in done else None) for k, f in futs.items()}

    prefer_mlb = bool(got["prefer"])
    action, head = got["action"], got["head"]
    mlb_action = ({"url": action, "thumb": action, "source": "mlb-action", "score": 36.0,
                   "label": "MLB action photo", "trusted": True} if action else None)
    ordered = []                     # priority order: first that passes becomes the auto photo
    if mlb_action and prefer_mlb:
        ordered.append(mlb_action)
    ordered += got["wikidata"] or []
    ordered += got["commons"] or []
    if mlb_action and not prefer_mlb:
        ordered.append(mlb_action)
    if head:
        ordered.append({"url": head, "thumb": head, "source": "mlb-headshot", "score": 6.0,
                        "label": "MLB headshot", "trusted": True})
    uniq, seen = [], set()
    for c in ordered:
        if c.get("url") and c["url"] not in seen:
            seen.add(c["url"])
            c["source_label"] = SOURCE_LABELS.get(c.get("source"), c.get("source") or "")
            uniq.append(c)

    checked = _analyze_within(uniq[:ANALYZE_TOP], deadline)
    for c in uniq[ANALYZE_TOP:]:
        _apply_fallback_framing(c)
    # Sources keep their order; within one source the better-composed photo goes first.
    tier = {}
    for c in checked:
        tier.setdefault(c.get("source"), len(tier))
    checked.sort(key=lambda c: (tier[c.get("source")], -float(c.get("rank") or c.get("score") or 0)))
    # More than one face = a group shot: never the auto photo (still offered to pick).
    def passes(c):
        return c.get("trusted") or (c.get("faces") or 0) < 2
    auto_c = next((c for c in checked if passes(c)), None)
    auto = _auto_from_candidate(auto_c) if auto_c else None
    payload = {"auto": auto, "candidates": (checked + uniq[ANALYZE_TOP:])[:8], "pending": False,
               "v": LOOKUP_VERSION}
    db.save_photo_cache(mlbam, payload, year, team)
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


def normalize_focus(focus, default="auto"):
    focus = (focus or default or "auto").strip().lower()
    return focus if focus in ("auto", "top", "center", "custom") else default


def current_focus(mlbam, year, kind):
    row = db.get_card_photo(mlbam, year, kind)
    if not row:
        return "auto"
    return normalize_focus(row.get("focus"), "auto")


def _cache_has_framing(payload):
    auto = (payload or {}).get("auto")
    if not auto:
        return True
    return auto.get("focus_x") is not None and auto.get("focus_y") is not None


def _cache_zoom_ok(payload):
    auto = (payload or {}).get("auto") or {}
    try:
        zoom = float(auto.get("zoom") if auto.get("zoom") is not None else 1.0)
    except (TypeError, ValueError):
        return False
    return zoom <= photoframe.ZOOM_WIDE_MAX + 0.001


def analysis_thumb_url(url):
    """Prefer a small Wikimedia thumb so candidate inspection stays cheap."""
    raw = url or ""
    return re.sub(r"/(\d+)px-", "/320px-", raw)


def _apply_fallback_framing(candidate):
    fr = photoframe.fallback_analysis()
    candidate.setdefault("visual", 0.0)
    candidate.setdefault("rank", float(candidate.get("score") or 0))
    candidate.setdefault("focus_x", fr["focus_x"])
    candidate.setdefault("focus_y", fr["focus_y"])
    candidate.setdefault("zoom", fr["zoom"])
    candidate.setdefault("detected", False)
    return candidate


def _auto_from_candidate(candidate):
    auto = {
        "url": candidate.get("url"),
        "source": candidate.get("source"),
        "label": candidate.get("label"),
        "focus_x": candidate.get("focus_x", 50.0),
        "focus_y": candidate.get("focus_y", 18.0),
        "zoom": candidate.get("zoom", 1.0),
    }
    return auto


ANALYSIS_MAX_BYTES = 3 * 1024 * 1024   # composition checks only need a modest image
ANALYSIS_WORKERS = 2                     # images checked at once (memory on the free plan)


def _fetch_analysis_bytes(url):
    tried = []
    small = analysis_thumb_url(url)
    for candidate in (small, url):
        if not candidate or candidate in tried:
            continue
        tried.append(candidate)
        try:
            data, mime, _etag = _fetch_bytes(candidate, timeout=ANALYSIS_TIMEOUT,
                                             max_bytes=ANALYSIS_MAX_BYTES)
        except Exception:
            data, mime = None, None
        if not data:
            continue
        if (mime or "").startswith("image/") or _sniff_mime(data):
            return data
    return None


def inspect_candidate(candidate):
    """Fetch a small image, score composition, and attach framing. Safe on failure."""
    meta = float(candidate.get("score") or 0)
    url = candidate.get("thumb") or candidate.get("url")
    data = _fetch_analysis_bytes(url) if url and not fixtures_mode() else None
    analysis = photoframe.analyze_bytes(data) if data else photoframe.fallback_analysis()
    candidate["visual"] = float(analysis.get("visual") or 0)
    candidate["rank"] = meta + candidate["visual"]
    candidate["focus_x"] = analysis.get("focus_x", 50.0)
    candidate["focus_y"] = analysis.get("focus_y", 18.0)
    candidate["zoom"] = analysis.get("zoom", 1.0)
    candidate["detected"] = bool(analysis.get("detected"))
    candidate["faces"] = int(analysis.get("faces") or 0)
    return candidate


def rank_candidates_visually(candidates):
    """Inspect the top metadata candidates in parallel and re-rank by composition + metadata."""
    items = [dict(c) for c in candidates]
    if not items:
        return []

    def _inspect_one(item):
        try:
            inspect_candidate(item)
        except Exception:
            _apply_fallback_framing(item)
        return item

    if len(items) == 1:
        ranked = [_inspect_one(items[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(ANALYSIS_WORKERS, len(items))) as pool:
            ranked = list(pool.map(_inspect_one, items))
    ranked.sort(key=lambda c: (-float(c.get("rank") or 0), -float(c.get("score") or 0)))
    return ranked


def framing_for_url(url, candidates=None):
    """Use cached candidate framing when we have it, otherwise inspect the image."""
    url = (url or "").strip()
    for c in candidates or []:
        if c.get("url") == url and c.get("focus_x") is not None:
            return photoframe.framing_from_mapping(c)
    if not url or fixtures_mode():
        return photoframe.framing_from_mapping(None)
    data = _fetch_analysis_bytes(url)
    analysis = photoframe.analyze_bytes(data) if data else photoframe.fallback_analysis()
    return photoframe.framing_from_mapping(analysis)


def framing_for_bytes(data):
    analysis = photoframe.analyze_bytes(data) if data else photoframe.fallback_analysis()
    return photoframe.framing_from_mapping(analysis)


def css_photo_style(framing):
    framing = framing or {}
    return photoframe.css_for_focus(framing.get("mode") or "auto", framing)


def card_framing(mlbam, year, kind, team=None):
    """Framing the card face should use. Cache/DB only; never hits the network."""
    row = db.get_card_photo(mlbam, year, kind) or {}
    mode = current_focus(mlbam, year, kind)
    if mode in ("top", "center"):
        return {"mode": mode, **photoframe.framing_from_mapping(
            {"focus_x": 50.0, "focus_y": 0.0 if mode == "top" else 50.0, "zoom": 1.0})}
    if mode == "custom" and row.get("focus_x") is not None:
        fx = max(0.0, min(100.0, float(row.get("focus_x"))))
        fy = max(0.0, min(100.0, float(row.get("focus_y") if row.get("focus_y") is not None else 34.0)))
        zm = max(1.0, min(3.0, float(row.get("zoom") if row.get("zoom") is not None else 1.0)))
        return {"mode": "custom", "focus_x": round(fx, 1), "focus_y": round(fy, 1), "zoom": round(zm, 2)}
    if row.get("focus_x") is not None and row.get("source") in ("url", "upload"):
        return {"mode": "auto", **photoframe.framing_from_mapping(row)}
    if row.get("focus_x") is not None and mode == "auto":
        return {"mode": "auto", **photoframe.framing_from_mapping(row)}
    lib = db.library_best(mlbam, year, team) if mlbam else None
    if lib and lib.get("focus_x") is not None:
        return {"mode": "auto", **photoframe.framing_from_mapping(lib)}
    if AUTO_PHOTOS:
        found = lookup(mlbam, year, team, fetch=False) if mlbam else _empty_lookup()
        auto = (found or {}).get("auto") or {}
        if auto.get("focus_x") is not None:
            return {"mode": "auto", **photoframe.framing_from_mapping(auto)}
    return {"mode": "auto", **photoframe.framing_from_mapping(None)}


# ------------------------------------------------------- photo library ---
LIBRARY_MAX_EDGE = 1200
LIBRARY_TARGET_BYTES = 160 * 1024


def to_library_jpeg(raw):
    """(jpeg bytes, width, height): card-ready, about 1200 px and 80-150 KB."""
    from PIL import Image, ImageOps
    im = Image.open(BytesIO(raw))
    w, h = im.size
    if w * h > photoframe.OPEN_MAX_PIXELS:
        raise ValueError("That image is too large.")
    im.draft("RGB", (LIBRARY_MAX_EDGE * 2, LIBRARY_MAX_EDGE * 2))   # JPEG: decode smaller
    im = ImageOps.exif_transpose(im)
    im = im.convert("RGB")
    im.thumbnail((LIBRARY_MAX_EDGE, LIBRARY_MAX_EDGE))
    data = b""
    for q in (84, 78, 72, 66):
        out = BytesIO()
        im.save(out, format="JPEG", quality=q, optimize=True, progressive=True)
        data = out.getvalue()
        if len(data) <= LIBRARY_TARGET_BYTES:
            break
    return data, im.size[0], im.size[1]


def save_to_library(mlbam, year, team, raw, source, credit=""):
    """Store a picked/pasted/uploaded photo for this player-season-team. Returns the row id."""
    try:
        data, w, h = to_library_jpeg(raw)
    except ValueError:
        raise
    except Exception:
        raise ValueError("That file isn't a photo this site can read.")
    framing = framing_for_bytes(data)
    return db.save_library_photo(mlbam, year, team, data, "image/jpeg", w, h, source, credit,
                                 framing["focus_x"], framing["focus_y"], framing["zoom"])


def save_url_to_library(mlbam, year, team, url, source="picked"):
    clean = validate_image_url(url)
    try:
        data, mime, _etag = _fetch_bytes(clean, timeout=10)
    except Exception:
        data, mime = None, None
    if not data or not ((mime or "").startswith("image/") or _sniff_mime(data)):
        raise ValueError("Couldn't download that image. Try another link, or save it and upload it.")
    return save_to_library(mlbam, year, team, data, source, clean)


def resolve(mlbam, year, kind, team=None):
    """What the /photo endpoint should serve, Showdown Bot order: a photo set on
    this card (older uploads/links), then the photo library (exact season and
    team, same team's closest season, closest season), then the strict live
    search, then a clean silhouette (never a guess).

    Returns dict: kind upload|library|redirect|silhouette.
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
    lib = db.library_best(mlbam, year, team)
    if lib:
        return {"kind": "library", "id": lib["id"], "etag": f'"lib-{lib["id"]}-{lib.get("bytes") or 0}"'}
    if AUTO_PHOTOS:
        found = lookup(mlbam, year, team)
        auto = (found or {}).get("auto") or {}
        if auto.get("url"):
            return {"kind": "redirect", "url": auto["url"]}
    return {"kind": "silhouette"}


def silhouette_svg(kind):
    """Plain cap-and-shoulders silhouette on a transparent background, so the
    card's team colors show around it. Sized for the card's 320x448 photo window."""
    shape = ("M160 58c-30 0-52 20-55 50l-1 14c-9 1-15 5-15 10 0 6 9 10 22 10h3"
             "c3 30 22 54 46 54s43-24 46-54l2-14c22-3 38-7 38-12 0-6-17-9-38-9"
             "-4-28-24-49-48-49zM112 206c-34 10-60 34-66 70l-8 82h244l-8-82"
             "c-6-36-32-60-66-70-14 14-30 22-48 22s-34-8-48-22z")
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 448" width="320" height="448">'
            f'<path d="{shape}" fill="#0B1220" fill-opacity="0.5"/></svg>')


def picker_state(mlbam, year, kind, team=None, fetch=False):
    row = db.get_card_photo(mlbam, year, kind) or {}
    found = (lookup(mlbam, year, team, fetch=fetch) if mlbam and AUTO_PHOTOS else _empty_lookup())
    custom = row.get("source") in ("url", "upload")
    stamp = ""
    if row.get("updated"):
        stamp = str(int(row["updated"].timestamp())) if hasattr(row["updated"], "timestamp") else ""
    pending = bool(found.get("pending")) and not fixtures_mode()
    return {
        "candidates": found.get("candidates") or [],
        "custom": custom,
        "source": row.get("source") or "auto",
        "url": row.get("url") or "",
        "focus": current_focus(mlbam, year, kind),
        "framing": card_framing(mlbam, year, kind, team),
        "offline": fixtures_mode(),
        "pending": pending,
        "stamp": stamp,
        "auto_label": ((found.get("auto") or {}).get("label") or ""),
        "team": (team or "").strip().upper(),
        "library": _library_note(mlbam, year, team),
    }


def _library_note(mlbam, year, team):
    lib = db.library_best(mlbam, year, team) if mlbam else None
    if not lib:
        return None
    exact = lib["season"] == int(year) and (lib["team"] or "") == (team or "").strip().upper()
    return {"season": lib["season"], "team": lib["team"] or "", "exact": exact,
            "source": lib.get("source") or "", "credit": lib.get("credit") or ""}


# ------------------------------------------------------------ find more ---
def _ctx_submit(pool, fn, *args, **kw):
    """Submit with the current request's context (so page timing counts the calls)."""
    import contextvars
    return pool.submit(contextvars.copy_context().run, fn, *args, **kw)


def find_more(query, mlbam=None, year=None, limit=24):
    """Photos for someone to choose from (not auto-picked). The typed words are
    matched to players first, so the reliable sources work: that player's MLB
    portraits, his Wikidata image, and every file in his Commons categories.
    Commons full-text search and Openverse are tried too, but they're often
    busy or rate-limited. Returns (candidates, notes); answers within ~8 s."""
    query = (query or "").strip()
    if (not query and not mlbam) or fixtures_mode():
        return [], []
    m = re.search(r"\b(18|19|20)\d{2}\b", query)
    year = int(m.group(0)) if m else (int(year) if year else None)
    name_q = re.sub(r"\b(18|19|20)\d{2}\b", " ", query).strip()
    people = []
    if mlbam:
        row = players.by_mlbam(mlbam)
        if row and (not name_q or _full_name_in(row.get("full", ""), name_q)
                    or _full_name_in(name_q, row.get("full", ""))):
            people.append(row)
    for row in players.search(name_q)[:3] if name_q else []:
        if year and not (int(row.get("first_year") or 0) <= year <= int(row.get("last_year") or 9999)):
            continue
        if all(int(p["mlbam"]) != int(row["mlbam"]) for p in people):
            people.append(row)
    people = people[:2]

    def mlb_photos(row):
        pid = int(row["mlbam"])
        out = []
        for url, label, src in ((mlb_action_vertical(pid), "MLB action photo", "mlb-action"),
                                (mlb_action_hero(pid), "MLB action photo (wide)", "mlb-action"),
                                (mlb_headshot(pid), "MLB headshot", "mlb-headshot")):
            if mlb_photo_if_real(url):
                out.append({"url": url, "thumb": url, "source": src, "label": f"{row['full']}: {label}"})
        return out

    def categories(row):
        name = row["full"]
        cats = commons_category_names(row["mlbam"], name)
        titles = ([f"Category:{c} in {year}" for c in cats] if year else []) + [f"Category:{c}" for c in cats]
        out = []
        for t in titles:
            try:
                pages = _wiki_category(name, limit=40, title=t, max_rounds=1)
            except Exception:
                continue
            for page in pages:
                info = (page.get("imageinfo") or [{}])[0]
                url = info.get("thumburl") or info.get("url")
                if url:
                    out.append({"url": url, "thumb": url, "source": "wikimedia",
                                "label": (page.get("title") or "").replace("File:", "")})
        return out

    def commons_search():
        pages = _wiki_pages({"action": "query", "generator": "search", "gsrsearch": query,
                             "gsrnamespace": 6, "gsrlimit": 15, **_WIKI_INFO}, max_rounds=1, retries=1)
        return [{"url": (p.get("imageinfo") or [{}])[0].get("thumburl") or (p.get("imageinfo") or [{}])[0].get("url"),
                 "thumb": (p.get("imageinfo") or [{}])[0].get("thumburl"), "source": "wikimedia",
                 "label": (p.get("title") or "").replace("File:", "")} for p in pages]

    def openverse():
        out = []
        for item in _openverse_search(query, limit=12) or []:
            url = item.get("url")
            if url and not _blocked_domain(url):
                out.append({"url": url, "thumb": item.get("thumbnail") or url, "source": "openverse",
                            "label": item.get("title") or "Openverse photo"})
        return out

    jobs = []
    for row in people:
        jobs += [("MLB", mlb_photos, row), ("Wikidata", lambda r: wikidata_candidates(r["mlbam"], r["full"]), row),
                 ("Commons categories", categories, row)]
    jobs += [("Commons search", lambda _r: commons_search(), None), ("Openverse", lambda _r: openverse(), None)]
    if os.environ.get("BRAVE_SEARCH_API_KEY"):
        jobs.append(("Brave", lambda _r: brave_image_candidates(query, 6), None))
    if os.environ.get("GOOGLE_CSE_API_KEY") and os.environ.get("GOOGLE_CSE_CX"):
        jobs.append(("Google", lambda _r: google_cse_candidates(query, 6), None))
    pool = ThreadPoolExecutor(max_workers=min(6, len(jobs)))
    futs = [(label, _ctx_submit(pool, fn, row)) for label, fn, row in jobs]
    done, _ = wait([f for _l, f in futs], timeout=8.0)
    pool.shutdown(wait=False, cancel_futures=True)
    out, seen, notes = [], set(), []
    for label, f in futs:
        if f not in done:
            notes.append(f"{label} didn't answer in time")
            continue
        if f.exception() is not None:
            notes.append(f"{label} is busy right now")
            continue
        for c in f.result() or []:
            if c.get("url") and c["url"] not in seen:
                seen.add(c["url"])
                c["source_label"] = SOURCE_LABELS.get(c.get("source"), c.get("source") or "")
                out.append(c)
    if not people and name_q:
        notes.append(f"no player named \"{name_q}\" found, so only the general searches ran")
    return out[:limit], sorted(set(notes))


