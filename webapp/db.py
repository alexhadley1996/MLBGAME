"""Database: accounts, saved cards, FanGraphs uploads, card photos.

DATABASE_URL picks the database (Supabase Postgres in production); without it
a local SQLite file is used.
"""
import os
import json
from datetime import datetime, timezone
from sqlalchemy import (create_engine, MetaData, Table, Column, Integer, String, Text,
                        Boolean, DateTime, ForeignKey, LargeBinary, UniqueConstraint,
                        Float, inspect, select, insert, delete, update, and_)

URL = os.environ.get("DATABASE_URL", "sqlite:///data/mlbgame.sqlite")
if URL.startswith("postgres://"):                    # some hosts still hand out this form
    URL = "postgresql://" + URL[len("postgres://"):]
if URL.startswith("postgresql://"):
    URL = "postgresql+psycopg://" + URL[len("postgresql://"):]

from showdown.sources.http import tune_engine
engine = tune_engine(create_engine(URL, pool_recycle=1800, future=True))

# ------------------------------------------------ per-request read memo ---
# A page asks for the same rows several times (the card's photo row is read
# by the card face, the framing and the picker). Within one request the first
# answer is reused; any write clears it. Outside a request nothing is memoized.
import contextvars as _cv
_memo = _cv.ContextVar("db_memo", default=None)


def memo_scope():
    """Start a request's memo (the timing middleware calls this). Returns a reset token."""
    return _memo.set({})


def memo_end(token):
    _memo.reset(token)


def _memoized(fn):
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kw):
        m = _memo.get()
        if m is None:
            return fn(*args, **kw)
        key = (fn.__name__, args, tuple(sorted(kw.items())))
        if key not in m:
            m[key] = fn(*args, **kw)
        return m[key]
    return wrapper


from sqlalchemy import event as _event


@_event.listens_for(engine, "before_cursor_execute")
def _writes_clear_memo(conn, cursor, statement, params, context, executemany):
    if not statement.lstrip()[:6].upper().startswith("SELECT"):
        m = _memo.get()
        if m:
            m.clear()
meta = MetaData()

users = Table("users", meta,
              Column("id", Integer, primary_key=True),
              Column("username", String(40), unique=True, nullable=False),
              Column("pw_hash", String(200), nullable=False),
              Column("is_admin", Boolean, default=False),
              Column("created", DateTime(timezone=True)))

cards = Table("cards", meta,
              Column("id", Integer, primary_key=True),
              Column("user_id", Integer, ForeignKey("users.id")),
              Column("name", String(120)),
              Column("year", Integer),
              Column("kind", String(10)),
              Column("mlbam", Integer),
              Column("options", Text),
              Column("card", Text),
              Column("created", DateTime(timezone=True)))

fg_rows = Table("fg_rows", meta,
                Column("id", Integer, primary_key=True),
                Column("kind", String(32)),          # players / parks / constants / bref:<table>
                Column("season", Integer),
                Column("key", String(60)),           # mlb id, team nickname, or ""
                Column("data", Text),
                Column("uploaded_by", Integer),
                Column("created", DateTime(timezone=True)))

# Custom photo per player-season-kind, plus framing. Uploads live in the
# database so they survive a Render restart whenever DATABASE_URL is persistent.
card_photos = Table("card_photos", meta,
                    Column("id", Integer, primary_key=True),
                    Column("mlbam", Integer, nullable=False),
                    Column("year", Integer, nullable=False),
                    Column("kind", String(10), nullable=False),
                    Column("source", String(16), nullable=False, default="auto"),
                    Column("url", Text),
                    Column("mime", String(40)),
                    Column("data", LargeBinary),
                    Column("focus", String(12), default="auto"),
                    Column("focus_x", Float),
                    Column("focus_y", Float),
                    Column("zoom", Float),
                    Column("updated", DateTime(timezone=True)),
                    UniqueConstraint("mlbam", "year", "kind", name="uq_card_photos_player"))

# Cached auto-photo lookup (MLB + Wikimedia) so page loads don't hammer the APIs.
# Keyed by player + card season + team so a 2019 Padres card does not reuse a
# current-uniform lookup from another year.
photo_cache = Table("photo_cache", meta,
                    Column("id", Integer, primary_key=True),
                    Column("mlbam", Integer, nullable=False),
                    Column("year", Integer, nullable=False, default=0),
                    Column("team", String(8), nullable=False, default=""),
                    Column("payload", Text, nullable=False),
                    Column("fetched", Float, nullable=False),
                    UniqueConstraint("mlbam", "year", "team", name="uq_photo_cache_card"))


built = Table("built_cards", meta,
              Column("id", Integer, primary_key=True),
              Column("key", String(80), unique=True, nullable=False),   # kind:mlbam:year:regression
              Column("version", String(16), nullable=False),            # card-math version
              Column("mlbam", Integer),
              Column("year", Integer),
              Column("kind", String(10)),
              Column("regression", String(20)),
              Column("card", Text),
              Column("created", DateTime(timezone=True)))


# Season salaries uploaded for years the bundled Lahman file doesn't cover (2017+).
salaries = Table("salaries", meta,
                 Column("id", Integer, primary_key=True),
                 Column("mlbam", Integer, nullable=False),
                 Column("year", Integer, nullable=False),
                 Column("salary", Float, nullable=False),
                 Column("created", DateTime(timezone=True)),
                 UniqueConstraint("mlbam", "year", name="uq_salary_player_year"))

jobs = Table("jobs", meta,
             Column("name", String(40), primary_key=True),
             Column("data", Text),
             Column("updated", DateTime(timezone=True)))


# Simulated seasons: standings and stats (summary) and every game's plan (log),
# both JSON, so any game can be replayed into a box score.
sims = Table("sims", meta,
             Column("id", Integer, primary_key=True),
             Column("year", Integer),
             Column("games", Integer),
             Column("regression", String(20)),
             Column("version", String(16)),
             Column("seed", Integer),
             Column("by", String(60)),
             Column("status", String(20)),           # running, done, failed
             Column("message", Text),
             Column("summary", Text),
             Column("log", Text),
             Column("created", DateTime(timezone=True)))


# Team logos fetched once (from Wikimedia Commons or MLB) and served from here.
logos = Table("logo_cache", meta,
              Column("key", String(300), primary_key=True),   # "commons:<file>" or "mlb:<team id>"
              Column("svg", Text),
              Column("ok", Boolean),                          # False: not usable (see note)
              Column("note", Text),                           # license, or why it was refused
              Column("fetched", DateTime(timezone=True)))


# Curated card photos (Showdown Bot style): card-ready JPEGs (about 1200 px on
# the long edge, ~80-150 KB) stored in the database, so /photo serves them
# instantly with no outside requests. Filled whenever someone picks, pastes or
# uploads a photo; reused for that player's other cards by closest season.
photo_library = Table("photo_library", meta,
                      Column("id", Integer, primary_key=True),
                      Column("key", String(40), unique=True, nullable=False),   # mlbam:season:team
                      Column("mlbam", Integer, index=True),
                      Column("season", Integer),
                      Column("team", String(8)),
                      Column("data", LargeBinary),
                      Column("mime", String(40)),
                      Column("width", Integer),
                      Column("height", Integer),
                      Column("bytes", Integer),
                      Column("source", String(24)),     # picked / url / upload
                      Column("credit", Text),           # where it came from (link or uploader)
                      Column("focus_x", Float),
                      Column("focus_y", Float),
                      Column("zoom", Float),
                      Column("created", DateTime(timezone=True)))


def init():
    if URL.startswith("sqlite"):
        os.makedirs("data", exist_ok=True)
    meta.create_all(engine)
    _migrate()


def _migrate():
    """Add photo tables/columns on existing databases with no manual steps."""
    insp = inspect(engine)
    names = set(insp.get_table_names())
    if "card_photos" not in names:
        card_photos.create(engine, checkfirst=True)
    else:
        have = {c["name"] for c in insp.get_columns("card_photos")}
        alters = []
        if "focus" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN focus VARCHAR(12) DEFAULT 'auto'")
        if "focus_x" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN focus_x FLOAT")
        if "focus_y" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN focus_y FLOAT")
        if "zoom" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN zoom FLOAT")
        if "mime" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN mime VARCHAR(40)")
        if "data" not in have:
            blob = "BYTEA" if engine.dialect.name == "postgresql" else "BLOB"
            alters.append(f"ALTER TABLE card_photos ADD COLUMN data {blob}")
        if "url" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN url TEXT")
        if "source" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN source VARCHAR(16) DEFAULT 'auto'")
        if "updated" not in have:
            alters.append("ALTER TABLE card_photos ADD COLUMN updated TIMESTAMP")
        if alters:
            with engine.begin() as con:
                for sql in alters:
                    con.exec_driver_sql(sql)
    if "photo_cache" not in names:
        photo_cache.create(engine, checkfirst=True)
    else:
        have = {c["name"] for c in insp.get_columns("photo_cache")}
        # Older caches were keyed only by player. Lookups are disposable, so
        # rebuild the table when year/team columns are missing.
        if "year" not in have or "team" not in have or "id" not in have:
            with engine.begin() as con:
                con.exec_driver_sql("DROP TABLE photo_cache")
            photo_cache.create(engine, checkfirst=True)
    # fg_rows.kind was VARCHAR(12); Baseball Reference tables use longer kinds
    # like "bref:bat_baserunning". SQLite doesn't enforce lengths, Postgres does.
    if "fg_rows" in names and engine.dialect.name == "postgresql":
        kind = next((c for c in insp.get_columns("fg_rows") if c["name"] == "kind"), None)
        length = getattr(kind["type"], "length", None) if kind else None
        if length is not None and length < 32:
            with engine.begin() as con:
                con.exec_driver_sql("ALTER TABLE fg_rows ALTER COLUMN kind TYPE VARCHAR(32)")


def now():
    return datetime.now(timezone.utc)


# ------------------------------------------------------------ FanGraphs ---
def save_fg(kind, rows, user_id):
    """Upsert parsed FanGraphs rows. Players merge field-by-field, so several
    exports (standard, advanced, batted ball) can be combined."""
    n = 0
    with engine.begin() as con:
        for r in rows:
            season = r.get("season")
            if season is None:
                continue
            key = (str(r.get("mlb_id") or "") if kind == "players"
                   else (r.get("team") or "") if kind == "parks" else "")
            if kind == "players" and not key:
                continue
            old = con.execute(select(fg_rows.c.id, fg_rows.c.data).where(and_(
                fg_rows.c.kind == kind, fg_rows.c.season == season, fg_rows.c.key == key))).first()
            data = {k: v for k, v in r.items() if v is not None}
            if old:
                merged = {**json.loads(old.data), **data}
                con.execute(fg_rows.update().where(fg_rows.c.id == old.id)
                            .values(data=json.dumps(merged), uploaded_by=user_id, created=now()))
            else:
                con.execute(insert(fg_rows).values(kind=kind, season=season, key=key,
                                                   data=json.dumps(data), uploaded_by=user_id,
                                                   created=now()))
            n += 1
    return n


def fg_summary():
    with engine.connect() as con:
        rows = con.execute(select(fg_rows.c.kind, fg_rows.c.season)).all()
    out = {}
    for kind, season in rows:
        if kind.startswith("bref:"):
            continue
        out.setdefault(season, {}).setdefault(kind, 0)
        out[season][kind] += 1
    return dict(sorted(out.items(), reverse=True))


def save_bref(year, table, rows, user_id):
    """Replace one season's uploaded Baseball Reference table."""
    kind = "bref:" + table
    stamp = now()
    with engine.begin() as con:
        con.execute(delete(fg_rows).where(and_(fg_rows.c.kind == kind, fg_rows.c.season == int(year))))
        batch = [{"kind": kind, "season": int(year), "key": k, "data": json.dumps(v),
                  "uploaded_by": user_id, "created": stamp} for k, v in rows.items()]
        for i in range(0, len(batch), 500):
            con.execute(insert(fg_rows), batch[i:i + 500])
    return len([k for k in rows if not k.startswith("n:")]) or len(rows)


def bref_summary():
    """{season: {table: players}} for uploaded Baseball Reference tables."""
    from sqlalchemy import func
    with engine.connect() as con:
        rows = con.execute(select(fg_rows.c.kind, fg_rows.c.season, func.count())
                           .where(fg_rows.c.kind.like("bref:%"))
                           .where(~fg_rows.c.key.like("n:%"))
                           .group_by(fg_rows.c.kind, fg_rows.c.season)).all()
    out = {}
    for kind, season, n in rows:
        out.setdefault(season, {})[kind[5:]] = n
    return dict(sorted(out.items(), reverse=True))


def clear_built_year(year):
    with engine.begin() as con:
        con.execute(delete(built).where(built.c.year == int(year)))


class Store:
    """FanGraphs and Baseball Reference uploads, in the shape showdown.assemble expects."""

    def __init__(self):
        self._has = {}

    def bref_has(self, season, table):
        k = (int(season), table)
        if k not in self._has:
            with engine.connect() as con:
                self._has[k] = con.execute(select(fg_rows.c.id).where(and_(
                    fg_rows.c.kind == "bref:" + table, fg_rows.c.season == int(season))).limit(1)).first() is not None
        return self._has[k]

    def bref(self, season, table, key):
        return self._get("bref:" + table, int(season), key) if key else None

    def bref_rows(self, season, table):
        with engine.connect() as con:
            rows = con.execute(select(fg_rows.c.key, fg_rows.c.data).where(and_(
                fg_rows.c.kind == "bref:" + table, fg_rows.c.season == int(season)))).all()
        return {k: json.loads(d) for k, d in rows} or None

    def _get(self, kind, season, key):
        with engine.connect() as con:
            r = con.execute(select(fg_rows.c.data).where(and_(
                fg_rows.c.kind == kind, fg_rows.c.season == season, fg_rows.c.key == key))).first()
        return json.loads(r.data) if r else None

    def fg_player(self, season, mlb_id):
        return self._get("players", season, str(mlb_id))

    def fg_park(self, season, nickname):
        return self._get("parks", season, nickname)

    def fg_constants(self, season):
        return self._get("constants", season, "")


# ---------------------------------------------------------------- cards ---
def save_card(user_id, card, mlbam, options):
    with engine.begin() as con:
        r = con.execute(insert(cards).values(
            user_id=user_id, name=card["name"], year=card["year"], kind=card["kind"],
            mlbam=mlbam, options=json.dumps(options), card=json.dumps(card), created=now()))
        return r.inserted_primary_key[0]


def list_cards():
    with engine.connect() as con:
        rows = con.execute(select(cards.c.id, cards.c.name, cards.c.year, cards.c.kind,
                                  cards.c.mlbam, cards.c.card, cards.c.created, users.c.username)
                           .join(users, users.c.id == cards.c.user_id)
                           .order_by(cards.c.created.desc())).all()
    out = []
    for r in rows:
        c = json.loads(r.card)
        out.append({"id": r.id, "name": r.name, "year": r.year, "kind": r.kind,
                    "mlbam": r.mlbam, "card": c,
                    "team": c.get("team"), "level": c.get("onbase", c.get("control")),
                    "salary": c.get("salary"), "by": r.username, "created": r.created})
    return out


def get_card(card_id):
    with engine.connect() as con:
        r = con.execute(select(cards, users.c.username).join(users, users.c.id == cards.c.user_id)
                        .where(cards.c.id == card_id)).first()
    if not r:
        return None
    return {"id": r.id, "card": json.loads(r.card), "options": json.loads(r.options),
            "by": r.username, "user_id": r.user_id, "mlbam": r.mlbam}


def delete_card(card_id):
    with engine.begin() as con:
        con.execute(delete(cards).where(cards.c.id == card_id))


# ------------------------------------------------- ready-made card cache ---
def built_key(kind, mlbam, year, regression):
    return f"{kind}:{int(mlbam)}:{int(year)}:{regression}"


@_memoized
def get_built(kind, mlbam, year, regression, version):
    with engine.connect() as con:
        r = con.execute(select(built.c.card).where(and_(
            built.c.key == built_key(kind, mlbam, year, regression),
            built.c.version == version))).first()
    return r[0] if r else None


def put_built(kind, mlbam, year, regression, version, card_json):
    key = built_key(kind, mlbam, year, regression)
    with engine.begin() as con:
        con.execute(delete(built).where(built.c.key == key))
        con.execute(insert(built).values(key=key, version=version, mlbam=int(mlbam), year=int(year),
                                         kind=kind, regression=regression, card=card_json,
                                         created=now()))


def carry_over(old_version, new_version, kinds):
    """Retag saved cards of these kinds from an older card version to the current
    one (for changes known not to touch them). Returns how many moved."""
    with engine.begin() as con:
        r = con.execute(built.update().where(and_(built.c.version == old_version,
                                                  built.c.kind.in_(list(kinds))))
                        .values(version=new_version))
        return r.rowcount or 0


@_memoized
def built_kinds(mlbam, year, regression, version):
    with engine.connect() as con:
        rows = con.execute(select(built.c.kind).where(and_(
            built.c.mlbam == int(mlbam), built.c.year == int(year),
            built.c.regression == regression, built.c.version == version))).all()
    return sorted(r[0] for r in rows)


def built_count(year, version):
    from sqlalchemy import func
    with engine.connect() as con:
        return con.execute(select(func.count()).select_from(built).where(and_(
            built.c.year == int(year), built.c.version == version))).scalar() or 0


def clear_built(version=None):
    """Drop saved cards: all of them, or only those from other card-math versions."""
    with engine.begin() as con:
        q = delete(built)
        if version is not None:
            q = q.where(built.c.version != version)
        con.execute(q)


# --------------------------------------------------------------- photos ---
@_memoized
def get_card_photo(mlbam, year, kind):
    with engine.connect() as con:
        r = con.execute(select(card_photos).where(and_(
            card_photos.c.mlbam == mlbam, card_photos.c.year == year,
            card_photos.c.kind == kind))).mappings().first()
    return dict(r) if r else None


def _focus_mode(focus, default="auto"):
    focus = (focus or default or "auto").strip().lower()
    return focus if focus in ("auto", "top", "center", "custom") else default


def save_card_photo(mlbam, year, kind, source, url=None, mime=None, data=None, focus=None,
                    focus_x=None, focus_y=None, zoom=None):
    row = get_card_photo(mlbam, year, kind)
    values = {"source": source, "url": url, "mime": mime, "data": data, "updated": now()}
    if focus:
        values["focus"] = _focus_mode(focus)
    elif row:
        values["focus"] = _focus_mode(row.get("focus"), "auto")
    else:
        values["focus"] = "auto"
    if focus_x is not None:
        values["focus_x"] = float(focus_x)
    elif row and row.get("focus_x") is not None and not focus:
        values["focus_x"] = row.get("focus_x")
    if focus_y is not None:
        values["focus_y"] = float(focus_y)
    elif row and row.get("focus_y") is not None and not focus:
        values["focus_y"] = row.get("focus_y")
    if zoom is not None:
        values["zoom"] = float(zoom)
    elif row and row.get("zoom") is not None and not focus:
        values["zoom"] = row.get("zoom")
    with engine.begin() as con:
        if row:
            con.execute(update(card_photos).where(card_photos.c.id == row["id"]).values(**values))
        else:
            con.execute(insert(card_photos).values(
                mlbam=mlbam, year=year, kind=kind, **values))


def save_photo_focus(mlbam, year, kind, focus):
    focus = _focus_mode(focus, "auto")
    row = get_card_photo(mlbam, year, kind)
    with engine.begin() as con:
        if row:
            con.execute(update(card_photos).where(card_photos.c.id == row["id"])
                        .values(focus=focus, updated=now()))
        else:
            con.execute(insert(card_photos).values(
                mlbam=mlbam, year=year, kind=kind, source="auto", focus=focus, updated=now()))


def save_photo_framing(mlbam, year, kind, focus_x, focus_y, zoom, focus="auto"):
    row = get_card_photo(mlbam, year, kind)
    values = {
        "focus": _focus_mode(focus, "auto"),
        "focus_x": None if focus_x is None else float(focus_x),
        "focus_y": None if focus_y is None else float(focus_y),
        "zoom": None if zoom is None else float(zoom),
        "updated": now(),
    }
    with engine.begin() as con:
        if row:
            con.execute(update(card_photos).where(card_photos.c.id == row["id"]).values(**values))
        else:
            con.execute(insert(card_photos).values(
                mlbam=mlbam, year=year, kind=kind, source="auto", **values))


def reset_card_photo(mlbam, year, kind):
    row = get_card_photo(mlbam, year, kind)
    if not row:
        return
    with engine.begin() as con:
        con.execute(update(card_photos).where(card_photos.c.id == row["id"]).values(
            source="auto", url=None, mime=None, data=None, focus="auto",
            focus_x=None, focus_y=None, zoom=None, updated=now()))


def _cache_key(mlbam, year=None, team=None):
    return int(mlbam), int(year or 0), (team or "").strip().upper()


@_memoized
def get_photo_cache(mlbam, year=None, team=None):
    mlbam, year, team = _cache_key(mlbam, year, team)
    with engine.connect() as con:
        r = con.execute(select(photo_cache.c.payload, photo_cache.c.fetched).where(and_(
            photo_cache.c.mlbam == mlbam, photo_cache.c.year == year,
            photo_cache.c.team == team))).first()
    if not r:
        return None
    return {"payload": json.loads(r.payload), "fetched": r.fetched}


def save_photo_cache(mlbam, payload, year=None, team=None):
    """Insert or update. Two requests can finish a lookup for the same card at
    the same moment; if the other one inserted first, update its row instead."""
    import time
    from sqlalchemy.exc import IntegrityError
    mlbam, year, team = _cache_key(mlbam, year, team)
    body = json.dumps(payload)
    where = and_(photo_cache.c.mlbam == mlbam, photo_cache.c.year == year, photo_cache.c.team == team)
    with engine.begin() as con:
        n = con.execute(update(photo_cache).where(where).values(payload=body, fetched=time.time())).rowcount
    if n:
        return
    try:
        with engine.begin() as con:
            con.execute(insert(photo_cache).values(
                mlbam=mlbam, year=year, team=team, payload=body, fetched=time.time()))
    except IntegrityError:
        with engine.begin() as con:
            con.execute(update(photo_cache).where(where).values(payload=body, fetched=time.time()))


def list_built(year, regression, version):
    """[(mlbam, kind, card dict)] of saved cards for one season and stat version."""
    with engine.connect() as con:
        rows = con.execute(select(built.c.mlbam, built.c.kind, built.c.card).where(and_(
            built.c.year == int(year), built.c.regression == regression,
            built.c.version == version))).all()
    return [(r[0], r[1], json.loads(r[2])) for r in rows]


def iter_built(year, regression, version):
    """Like list_built, but hands back (mlbam, kind, card JSON text) a few rows at a
    time, so a whole season's cards never sit in memory twice."""
    with engine.connect() as con:
        res = con.execution_options(stream_results=True).execute(
            select(built.c.mlbam, built.c.kind, built.c.card).where(and_(
                built.c.year == int(year), built.c.regression == regression,
                built.c.version == version)))
        for part in res.partitions(200):
            for r in part:
                yield r[0], r[1], r[2]


# ------------------------------------------------------------ logos ---
def get_logo(key):
    with engine.connect() as con:
        r = con.execute(select(logos).where(logos.c.key == key)).mappings().first()
    return dict(r) if r else None


def put_logo(key, svg, ok, note):
    row = {"svg": svg, "ok": bool(ok), "note": note or "", "fetched": now()}
    with engine.begin() as con:
        done = con.execute(logos.update().where(logos.c.key == key).values(**row)).rowcount
        if not done:
            con.execute(insert(logos).values(key=key, **row))


def list_logos():
    cols = [c for c in logos.c if c.name != "svg"]
    with engine.connect() as con:
        return [dict(r) for r in con.execute(select(*cols)).mappings().all()]


def forget_logos():
    with engine.begin() as con:
        con.execute(logos.delete())


# ------------------------------------------------------------- sims ---
def create_sim(year, games, regression, version, seed, by):
    with engine.begin() as con:
        r = con.execute(insert(sims).values(year=int(year), games=int(games), regression=regression,
                                            version=version, seed=int(seed), by=by, status="running",
                                            message="", created=now()))
        return r.inserted_primary_key[0]


def update_sim(sim_id, **fields):
    with engine.begin() as con:
        con.execute(sims.update().where(sims.c.id == int(sim_id)).values(**fields))


def get_sim(sim_id, with_log=False):
    cols = [c for c in sims.c if with_log or c.name != "log"]
    with engine.connect() as con:
        r = con.execute(select(*cols).where(sims.c.id == int(sim_id))).mappings().first()
    return dict(r) if r else None


def list_sims(limit=50):
    cols = [c for c in sims.c if c.name not in ("log", "summary")]
    with engine.connect() as con:
        rows = con.execute(select(*cols).order_by(sims.c.id.desc()).limit(limit)).mappings().all()
    return [dict(r) for r in rows]


def stop_running_sims(message):
    """After a restart: seasons that were mid-run can't finish."""
    with engine.begin() as con:
        con.execute(sims.update().where(sims.c.status == "running").values(status="failed", message=message))


def built_years(version):
    with engine.connect() as con:
        rows = con.execute(select(built.c.year).where(built.c.version == version).distinct()).all()
    return sorted((r[0] for r in rows), reverse=True)


# ------------------------------------------------- background job record ---
def set_job(name, data):
    """Remember a running job (or clear it with data=None) so a restart can resume it."""
    with engine.begin() as con:
        con.execute(delete(jobs).where(jobs.c.name == name))
        if data is not None:
            con.execute(insert(jobs).values(name=name, data=json.dumps(data), updated=now()))


def get_job(name):
    with engine.connect() as con:
        r = con.execute(select(jobs.c.data).where(jobs.c.name == name)).first()
    return json.loads(r[0]) if r else None


def built_since(kind, mlbam, year, regression, version, since):
    """True if this card was saved (in this version) at or after `since` (epoch seconds)."""
    with engine.connect() as con:
        r = con.execute(select(built.c.created).where(and_(
            built.c.key == built_key(kind, mlbam, year, regression),
            built.c.version == version))).first()
    if not r or r[0] is None:
        return False
    t = r[0]
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp() >= since


# ------------------------------------------------------- photo library ---
_LIB_META = ("id", "mlbam", "season", "team", "mime", "width", "height", "bytes", "source",
             "credit", "focus_x", "focus_y", "zoom", "created")


def library_key(mlbam, season, team):
    return f"{int(mlbam)}:{int(season)}:{(team or '').strip().upper()}"


def save_library_photo(mlbam, season, team, data, mime="image/jpeg", width=None, height=None,
                       source="picked", credit="", focus_x=None, focus_y=None, zoom=None):
    team = (team or "").strip().upper()
    key = library_key(mlbam, season, team)
    with engine.begin() as con:
        con.execute(delete(photo_library).where(photo_library.c.key == key))
        r = con.execute(insert(photo_library).values(
            key=key, mlbam=int(mlbam), season=int(season), team=team, data=data, mime=mime,
            width=width, height=height, bytes=len(data or b""), source=source, credit=credit,
            focus_x=focus_x, focus_y=focus_y, zoom=zoom, created=now()))
        return r.inserted_primary_key[0]


@_memoized
def library_rows(mlbam):
    cols = [photo_library.c[k] for k in _LIB_META]
    with engine.connect() as con:
        rows = con.execute(select(*cols).where(photo_library.c.mlbam == int(mlbam))).all()
    return [dict(zip(_LIB_META, r)) for r in rows]


def library_best(mlbam, season, team=None):
    """Library photo for a card, Showdown Bot order: exact season and team, then
    the same team's closest season, then the player's closest season."""
    if not mlbam:
        return None
    rows = library_rows(mlbam)
    if not rows:
        return None
    team = (team or "").strip().upper()
    season = int(season) if season else None
    if season is not None:
        exact = [r for r in rows if r["season"] == season and (r["team"] or "") == team]
        if exact:
            return exact[0]
    near = lambda r: (abs((r["season"] or 0) - (season or 0)), -(r["season"] or 0))
    if team:
        same = [r for r in rows if (r["team"] or "") == team]
        if same:
            return min(same, key=near)
    return min(rows, key=near)


@_memoized
def library_data(photo_id):
    with engine.connect() as con:
        r = con.execute(select(photo_library.c.data, photo_library.c.mime, photo_library.c.created)
                        .where(photo_library.c.id == int(photo_id))).first()
    return (r[0], r[1] or "image/jpeg", r[2]) if r else (None, None, None)


def delete_library_photo(mlbam, season, team):
    with engine.begin() as con:
        con.execute(delete(photo_library).where(
            photo_library.c.key == library_key(mlbam, season, team)))


def library_stats():
    from sqlalchemy import func
    with engine.connect() as con:
        n, total = con.execute(select(func.count(), func.coalesce(func.sum(photo_library.c.bytes), 0))
                               .select_from(photo_library)).first()
    return int(n or 0), int(total or 0)


# ------------------------------------------------------------- salaries ---
_SALARY_YEARS = {}          # year -> (loaded at, {mlbam: salary}); about 1,500 a season
SALARY_CACHE_SECONDS = 300  # imports from a computer show up on the site within 5 minutes


def save_salaries(rows):
    """rows: [(mlbam, year, salary)]. Replaces those player-seasons. Returns the count."""
    rows = list(rows)
    by_year = {}
    for m, y, sal in rows:
        by_year.setdefault(int(y), {})[int(m)] = float(sal)
    stamp = now()
    with engine.begin() as con:
        for y, players in by_year.items():
            ids = list(players)
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                con.execute(delete(salaries).where(and_(salaries.c.year == y, salaries.c.mlbam.in_(chunk))))
                con.execute(insert(salaries), [{"mlbam": m, "year": y, "salary": players[m], "created": stamp}
                                               for m in chunk])
    _SALARY_YEARS.clear()
    return sum(len(v) for v in by_year.values())


def salary_year(year):
    import time
    year = int(year)
    hit = _SALARY_YEARS.get(year)
    if not hit or time.time() - hit[0] > SALARY_CACHE_SECONDS:
        with engine.connect() as con:
            hit = (time.time(), {int(m): float(v) for m, v in con.execute(
                select(salaries.c.mlbam, salaries.c.salary).where(salaries.c.year == year))})
        _SALARY_YEARS[year] = hit
    return hit[1]


def uploaded_salary(mlbam, year):
    try:
        return salary_year(year).get(int(mlbam))
    except Exception:            # table missing or DB hiccup: card just has no salary
        return None


def salary_summary():
    """[(year, players)] for the admin page."""
    from sqlalchemy import func
    with engine.connect() as con:
        return [(int(y), int(n)) for y, n in con.execute(
            select(salaries.c.year, func.count()).group_by(salaries.c.year).order_by(salaries.c.year))]


def fill_card_salaries(years, text_for, stale_flags=()):
    """Put salaries on saved cards (ready-made and collections) of these seasons that
    were built before the salary was uploaded. text_for(mlbam, year) -> "$1.2M" or None."""
    n = 0
    years = sorted({int(y) for y in years})
    if not years:
        return 0
    with engine.begin() as con:
        for table in (built, cards):
            for rid, m, y, raw in con.execute(select(table.c.id, table.c.mlbam, table.c.year, table.c.card)
                                              .where(table.c.year.in_(years))).all():
                try:
                    card = json.loads(raw)
                except Exception:
                    continue
                if card.get("salary") or not m:
                    continue
                text = text_for(m, y)
                if not text:
                    continue
                card["salary"] = text
                card["flags"] = [f for f in card.get("flags") or [] if f not in stale_flags]
                con.execute(update(table).where(table.c.id == rid).values(card=json.dumps(card)))
                n += 1
    return n
