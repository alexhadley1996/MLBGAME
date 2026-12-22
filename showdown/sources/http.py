"""Polite HTTP: per-site rate limits, a cache, and retries.

The cache lives in the same database as the site (DATABASE_URL), so it
survives restarts; locally it falls back to a SQLite file.
"""
import os
import time
import json
import hashlib
from urllib.parse import urlparse

import requests
from curl_cffi import requests as curl_requests
from sqlalchemy import create_engine, MetaData, Table, Column, String, Float, Text, select, delete, insert

USER_AGENT = "MLBGAME card builder (personal, non-commercial)"
# Seconds between requests to the same site. Sports Reference asks bots to stay slow.
MIN_GAP = {
    "www.baseball-reference.com": 4.0,
    "baseballsavant.mlb.com": 1.0,
    "statsapi.mlb.com": 0.2,
}
_last = {}


def _is_bref(host):
    host = (host or "").lower()
    return host == "baseball-reference.com" or host.endswith(".baseball-reference.com")


def _fetch(url, host):
    """Baseball Reference gets Chrome TLS impersonation; every other host stays on requests."""
    if _is_bref(host):
        # Omit the custom User-Agent so curl_cffi can send Chrome's own headers.
        return curl_requests.get(url, impersonate="chrome", timeout=45)
    return requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=45)


_url = os.environ.get("DATABASE_URL", "sqlite:///data/cache.sqlite")
if _url.startswith("postgres://"):
    _url = "postgresql://" + _url[len("postgres://"):]
if _url.startswith("postgresql://"):
    _url = "postgresql+psycopg://" + _url[len("postgresql://"):]
_engine = None
_meta = MetaData()
_cache = Table("http_cache", _meta, Column("k", String(40), primary_key=True),
               Column("t", Float), Column("body", Text))


def _db():
    global _engine
    if _engine is None:
        if _url.startswith("sqlite"):
            os.makedirs("data", exist_ok=True)
        _engine = create_engine(_url, pool_pre_ping=True, future=True)
        _meta.create_all(_engine)
    return _engine


def get(url, max_age_days=30, as_json=False):
    """GET with caching. Past seasons rarely change, so the default cache is long."""
    key = hashlib.sha1(url.encode()).hexdigest()
    eng = _db()
    with eng.connect() as con:
        row = con.execute(select(_cache.c.t, _cache.c.body).where(_cache.c.k == key)).first()
    if row:
        fetched_at, body = row[0], row[1]        # (row.t is a built-in Row method, not the column)
        if time.time() - fetched_at < max_age_days * 86400:
            return json.loads(body) if as_json else body

    host = urlparse(url).netloc
    wait = _last.get(host, 0) + MIN_GAP.get(host, 1.0) - time.time()
    if wait > 0:
        time.sleep(wait)
    for attempt in range(3):
        r = _fetch(url, host)
        _last[host] = time.time()
        if r.status_code == 429:
            time.sleep(60 * (attempt + 1))
            continue
        r.raise_for_status()
        with eng.begin() as con:
            con.execute(delete(_cache).where(_cache.c.k == key))
            con.execute(insert(_cache).values(k=key, t=time.time(), body=r.text))
        return r.json() if as_json else r.text
    raise RuntimeError(f"rate-limited by {host}: {url}")
