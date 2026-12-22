"""Polite HTTP: per-site rate limits, a local cache, and retries."""
import time
import json
import sqlite3
import hashlib
from pathlib import Path
from urllib.parse import urlparse

import requests

CACHE = Path(__file__).resolve().parents[2] / "data" / "cache.sqlite"
USER_AGENT = "MLBGAME card builder (personal, non-commercial)"
# Seconds between requests to the same site. Sports Reference asks bots to stay slow.
MIN_GAP = {
    "www.baseball-reference.com": 4.0,
    "baseballsavant.mlb.com": 1.0,
    "statsapi.mlb.com": 0.2,
}
_last = {}


def _db():
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(CACHE)
    con.execute("create table if not exists cache (k text primary key, t real, body text)")
    return con


def get(url, max_age_days=30, as_json=False):
    """GET with caching. Past seasons rarely change, so the default cache is long."""
    key = hashlib.sha1(url.encode()).hexdigest()
    con = _db()
    row = con.execute("select t, body from cache where k = ?", (key,)).fetchone()
    if row and time.time() - row[0] < max_age_days * 86400:
        return json.loads(row[1]) if as_json else row[1]

    host = urlparse(url).netloc
    gap = MIN_GAP.get(host, 1.0)
    wait = _last.get(host, 0) + gap - time.time()
    if wait > 0:
        time.sleep(wait)
    for attempt in range(3):
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
        _last[host] = time.time()
        if r.status_code == 429:
            time.sleep(60 * (attempt + 1))
            continue
        r.raise_for_status()
        con.execute("replace into cache values (?, ?, ?)", (key, time.time(), r.text))
        con.commit()
        return r.json() if as_json else r.text
    raise RuntimeError(f"rate-limited by {host}: {url}")
