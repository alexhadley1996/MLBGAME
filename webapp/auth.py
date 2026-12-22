"""Invite-only accounts: passwords hashed with PBKDF2 (standard library)."""
import hashlib
import hmac
import os
from sqlalchemy import select, insert, update
from .db import engine, users, now

ROUNDS = 240_000


def hash_password(pw):
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ROUNDS)
    return f"pbkdf2${ROUNDS}${salt.hex()}${h.hex()}"


def check_password(pw, stored):
    try:
        _, rounds, salt, h = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(got.hex(), h)
    except ValueError:
        return False


def create_user(username, pw, is_admin=False):
    with engine.begin() as con:
        con.execute(insert(users).values(username=username.strip().lower(),
                                         pw_hash=hash_password(pw), is_admin=is_admin,
                                         created=now()))


def set_password(username, pw):
    with engine.begin() as con:
        con.execute(update(users).where(users.c.username == username.strip().lower())
                    .values(pw_hash=hash_password(pw)))


def login(username, pw):
    with engine.connect() as con:
        r = con.execute(select(users).where(users.c.username == username.strip().lower())).first()
    if r and check_password(pw, r.pw_hash):
        return {"id": r.id, "username": r.username, "is_admin": r.is_admin}
    return None


def user_count():
    with engine.connect() as con:
        return len(con.execute(select(users.c.id)).all())


def all_users():
    with engine.connect() as con:
        return [dict(r._mapping) for r in con.execute(select(users.c.id, users.c.username,
                                                             users.c.is_admin)).all()]
