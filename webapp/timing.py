"""Per-request timing: where a slow page spends its time.

Every request logs one line to Render's logs, e.g.
  [timing] GET /card 200 13.6 s | db 42 queries 9.8 s, 31 connections (2 new) | web 3 calls 2.1 s | site cpu 0.4 s
"db" = time in database queries (Supabase), "web" = time waiting on outside sites,
"site cpu" = processor time the whole site used meanwhile (all threads, including
background photo checks). Time not covered by those is waiting: connection
checks, or the free plan's small slice of processor.
and sends a Server-Timing header (visible in a browser's developer tools).
"""
import contextvars
import time

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import Pool

_cur = contextvars.ContextVar("timing", default=None)


def _stats():
    return _cur.get()


@event.listens_for(Engine, "before_cursor_execute")
def _before(conn, cursor, statement, params, context, executemany):
    conn.info.setdefault("_t0", []).append(time.perf_counter())


@event.listens_for(Engine, "after_cursor_execute")
def _after(conn, cursor, statement, params, context, executemany):
    t0 = conn.info.get("_t0", [None]).pop() if conn.info.get("_t0") else None
    st = _stats()
    if st is not None and t0 is not None:
        st["db_n"] += 1
        st["db_t"] += time.perf_counter() - t0


@event.listens_for(Pool, "checkout")
def _checkout(dbapi_conn, record, proxy):
    st = _stats()
    if st is not None:
        st["checkouts"] += 1


@event.listens_for(Pool, "connect")
def _connect(dbapi_conn, record):
    st = _stats()
    if st is not None:
        st["new_conns"] += 1


def _patch_requests():
    import requests
    if getattr(requests.Session.send, "_timed", False):
        return
    orig = requests.Session.send

    def send(self, request, **kw):
        t0 = time.perf_counter()
        try:
            return orig(self, request, **kw)
        finally:
            st = _stats()
            if st is not None:
                st["web_n"] += 1
                st["web_t"] += time.perf_counter() - t0
    send._timed = True
    requests.Session.send = send


def install(app):
    _patch_requests()

    @app.middleware("http")
    async def timing_middleware(request, call_next):
        st = {"db_n": 0, "db_t": 0.0, "checkouts": 0, "new_conns": 0, "web_n": 0, "web_t": 0.0}
        token = _cur.set(st)
        from . import db as _db
        memo_token = _db.memo_scope()
        t0 = time.perf_counter()
        c0 = time.process_time()          # CPU used by the whole site meanwhile (all threads)
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            total = time.perf_counter() - t0
            cpu = time.process_time() - c0
            _cur.reset(token)
            _db.memo_end(memo_token)
            path = request.url.path
            if not path.startswith("/static"):
                print(f"[timing] {request.method} {path} {status} {total:.1f} s | "
                      f"db {st['db_n']} queries {st['db_t']:.1f} s, {st['checkouts']} connections"
                      f" ({st['new_conns']} new) | web {st['web_n']} calls {st['web_t']:.1f} s"
                      f" | site cpu {cpu:.1f} s",
                      flush=True)
            try:
                response.headers["Server-Timing"] = (
                    f"total;dur={total * 1000:.0f}, db;dur={st['db_t'] * 1000:.0f};desc=\"{st['db_n']} queries\", "
                    f"web;dur={st['web_t'] * 1000:.0f};desc=\"{st['web_n']} calls\"")
            except Exception:
                pass
