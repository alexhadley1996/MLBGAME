"""Polite HTTP: per-site rate limits, a cache, and retries.

The cache lives in the same database as the site (DATABASE_URL), so it
survives restarts; locally it falls back to a SQLite file.
"""
import os
import time
import json
import hashlib
import base64
import zlib
import datetime as _dt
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
_failed = {}      # url -> (time, error message): don't retry a broken page on every card
_cooldown = {}    # host -> time until which we leave it alone after "slow down"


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
        _engine = tune_engine(create_engine(_url, pool_recycle=1800, future=True))
        _meta.create_all(_engine)
    return _engine


PING_IF_IDLE_SECONDS = 60


def tune_engine(engine):
    """Check a pooled connection only when it has sat idle, not before every query.

    pool_pre_ping costs a full round trip per checkout; with Render and Supabase
    in different regions that doubled every page's database time. A page's
    queries run back to back, so only the first after a quiet spell is checked,
    and a dead connection is replaced (the pool retries on DisconnectionError).
    """
    from sqlalchemy import event, exc

    @event.listens_for(engine, "checkin")
    def _checkin(dbapi_conn, record):
        record.info["idle_since"] = time.time()

    @event.listens_for(engine, "checkout")
    def _checkout(dbapi_conn, record, proxy):
        since = record.info.get("idle_since")
        if since is None or time.time() - since < PING_IF_IDLE_SECONDS:
            return
        try:
            cur = dbapi_conn.cursor()
            cur.execute("SELECT 1")
            cur.close()
        except Exception as e:
            raise exc.DisconnectionError() from e
    return engine


_Z = "z1:"   # cached bodies are stored compressed (pages run 0.5-1 MB; this keeps the database small)


def _pack(text):
    return _Z + base64.b64encode(zlib.compress(text.encode("utf-8"), 6)).decode("ascii")


def _unpack(body):
    if body and body.startswith(_Z):
        return zlib.decompress(base64.b64decode(body[len(_Z):])).decode("utf-8")
    return body


def season_age(year, now=None):
    """Cache life for a season's data: a finished season never changes, so keep it ~forever."""
    now = now or _dt.date.today()
    try:
        year = int(year)
    except (TypeError, ValueError):
        return 30
    finished = year < now.year or (year == now.year and now.month >= 11)
    return 3650 if finished else 1


def get(url, max_age_days=30, as_json=False):
    """GET with caching. Past seasons rarely change, so the default cache is long."""
    key = hashlib.sha1(url.encode()).hexdigest()
    eng = _db()
    with eng.connect() as con:
        row = con.execute(select(_cache.c.t, _cache.c.body).where(_cache.c.k == key)).first()
    if row:
        fetched_at, body = row[0], row[1]        # (row.t is a built-in Row method, not the column)
        if time.time() - fetched_at < max_age_days * 86400:
            body = _unpack(body)
            return json.loads(body) if as_json else body

    from .. import config as C
    host = urlparse(url).netloc
    now = time.time()
    if _cooldown.get(host, 0) > now:
        raise RuntimeError(f"{host} asked us to slow down; trying again in "
                           f"{int(_cooldown[host] - now)} s")
    t, msg = _failed.get(url, (0, ""))
    if now - t < C.FAILED_URL_RETRY_SECONDS:
        raise RuntimeError(f"failed recently, not retried yet: {msg}")
    wait = _last.get(host, 0) + MIN_GAP.get(host, 1.0) - now
    if wait > 0:
        time.sleep(wait)
    try:
        r = _fetch(url, host)
    except Exception as e:
        _failed[url] = (time.time(), f"{type(e).__name__}: {str(e)[:120]}")
        raise
    _last[host] = time.time()
    if r.status_code == 429:
        _cooldown[host] = time.time() + C.RATE_LIMIT_COOLDOWN_SECONDS
        raise RuntimeError(f"rate-limited by {host}: {url}")
    try:
        r.raise_for_status()
    except Exception as e:
        _failed[url] = (time.time(), f"{type(e).__name__}: {str(e)[:120]}")
        raise
    with eng.begin() as con:
        con.execute(delete(_cache).where(_cache.c.k == key))
        con.execute(insert(_cache).values(k=key, t=time.time(), body=_pack(r.text)))
    return r.json() if as_json else r.text
