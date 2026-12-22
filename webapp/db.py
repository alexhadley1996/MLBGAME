"""Database: accounts, saved cards, FanGraphs uploads.

DATABASE_URL picks the database (Supabase Postgres in production); without it
a local SQLite file is used.
"""
import os
import json
from datetime import datetime, timezone
from sqlalchemy import (create_engine, MetaData, Table, Column, Integer, String, Text,
                        Boolean, DateTime, ForeignKey, select, insert, delete, and_)

URL = os.environ.get("DATABASE_URL", "sqlite:///data/mlbgame.sqlite")
if URL.startswith("postgres://"):                    # some hosts still hand out this form
    URL = "postgresql://" + URL[len("postgres://"):]
if URL.startswith("postgresql://"):
    URL = "postgresql+psycopg://" + URL[len("postgresql://"):]

engine = create_engine(URL, pool_pre_ping=True, future=True)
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
                Column("kind", String(12)),          # players / parks / constants
                Column("season", Integer),
                Column("key", String(60)),           # mlb id, team nickname, or ""
                Column("data", Text),
                Column("uploaded_by", Integer),
                Column("created", DateTime(timezone=True)))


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


def init():
    if URL.startswith("sqlite"):
        os.makedirs("data", exist_ok=True)
    meta.create_all(engine)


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
        out.setdefault(season, {}).setdefault(kind, 0)
        out[season][kind] += 1
    return dict(sorted(out.items(), reverse=True))


class Store:
    """FanGraphs uploads, in the shape showdown.assemble expects."""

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
