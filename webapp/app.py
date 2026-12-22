"""MLBGAME website: build cards, save them to the shared collection."""
import os
import json
import secrets
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from showdown import players, assemble, config as C
from showdown.engine import build_hitter_card, build_pitcher_card
from showdown.render import card_rows
from showdown.sources.fangraphs_csv import read as read_fg
from . import db, auth, cardstore
from .cardface import card_face

HERE = Path(__file__).resolve().parent
app = FastAPI(title="MLBGAME")
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
                   max_age=60 * 60 * 24 * 30, same_site="lax",
                   https_only=os.environ.get("HTTPS_ONLY", "") == "1")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
tpl = Jinja2Templates(directory=HERE / "templates")
tpl.env.filters["capitalize_first"] = lambda s: s[:1].upper() + s[1:]
tpl.env.filters["tag"] = lambda name: C.TRAIT_TAGS.get(name, "")
db.init()
try:
    db.clear_built(cardstore.VERSION)        # saved cards from older card math
except Exception:
    pass

REGRESSIONS = [("small_sample", "Small sample"), ("as_happened", "As it happened"),
               ("true_talent", "True talent")]


def user(request):
    return request.session.get("user")


def page(request, name, **ctx):
    return tpl.TemplateResponse(request, name, {"user": user(request), **ctx})


def need_login(request):
    if not user(request):
        raise HTTPException(status_code=303, headers={"Location": "/login"})


def _bref_diagnostic(ids, year, http_get, bref):
    """Live Baseball Reference probe via curl_cffi. Cards use B-Ref unless BREF_ENABLED=0."""
    bref_id = ids.get("bbref")
    if not bref_id:
        raise RuntimeError("no Baseball Reference id for this player")
    url = bref.player_url(bref_id, "bat")
    html = http_get(url, max_age_days=0)
    tables = bref.tables(html)
    return {
        "BREF_ENABLED": C.BREF_ENABLED,
        "cards": "on" if C.BREF_ENABLED else "off",
        "bref_id": bref_id,
        "url": url,
        "html_bytes": len(html),
        "tables": sorted(tables),
        "ops_plus": bref.find(tables, year, "onbase_plus_slugging_plus",
                              "b_onbase_plus_slugging_plus"),
    }


@app.exception_handler(HTTPException)
async def redirect_handler(request, exc):
    if exc.status_code == 303:
        return RedirectResponse(exc.headers["Location"], status_code=303)
    return HTMLResponse(f"<p>{exc.detail}</p>", status_code=exc.status_code)


# ---------------------------------------------------------------- setup ---
@app.get("/setup", response_class=HTMLResponse)
def setup_form(request: Request):
    if auth.user_count():
        return RedirectResponse("/login", 303)
    return page(request, "setup.html", error=None)


@app.post("/setup")
def setup(request: Request, code: str = Form(...), username: str = Form(...),
          password: str = Form(...)):
    if auth.user_count():
        return RedirectResponse("/login", 303)
    expected = os.environ.get("SETUP_CODE")
    if not expected or not secrets.compare_digest(code, expected):
        return page(request, "setup.html", error="That setup code doesn't match SETUP_CODE.")
    if len(password) < 8:
        return page(request, "setup.html", error="Use at least 8 characters for the password.")
    auth.create_user(username, password, is_admin=True)
    request.session["user"] = auth.login(username, password)
    return RedirectResponse("/", 303)


# ---------------------------------------------------------------- login ---
@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    if not auth.user_count():
        return RedirectResponse("/setup", 303)
    return page(request, "login.html", error=None)


@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...)):
    u = auth.login(username, password)
    if not u:
        return page(request, "login.html", error="Username or password is wrong.")
    request.session["user"] = u
    return RedirectResponse("/", 303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", 303)


@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request):
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Only the site admin can add players to the site.")
    return _admin_page(request)


def _admin_page(request, message=None):
    st = dict(cardstore.STATE)
    year = st["year"] or C_PREBUILD_YEAR
    return page(request, "admin.html", users=auth.all_users(), message=message, pb=st,
                pb_year=year, pb_ready=db.built_count(year, cardstore.VERSION))


C_PREBUILD_YEAR = 2026


@app.post("/admin/prebuild")
def prebuild(request: Request, year: int = Form(...)):
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Only the site admin can build ready-made cards.")
    reg = C.DEFAULT_REGRESSION
    started = cardstore.start(
        year,
        build=lambda kind, pid, y: build(kind, pid, y, reg),
        exists=lambda kind, pid, y: db.get_built(kind, pid, y, reg, cardstore.VERSION) is not None)
    return RedirectResponse("/admin", status_code=303) if started else _admin_page(
        request, "The builder is already running.")


@app.post("/admin/users")
def add_user(request: Request, username: str = Form(...), password: str = Form(...)):
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Only the site admin can add accounts.")
    msg = f"Added {username.strip().lower()}. Send them the password you set."
    try:
        auth.create_user(username, password)
    except Exception:
        msg = f"{username} already has an account."
    return _admin_page(request, msg)


@app.get("/admin/diagnostics", response_class=HTMLResponse)
def diagnostics(request: Request, mlbam: int = 683002, year: int = 2026):
    """Run every data source for one player and show exactly what happened."""
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Only the site admin can run diagnostics.")
    import traceback
    from showdown.sources import mlb_statsapi as mlb, savant, bref
    from showdown.sources.http import get as http_get
    ids = players.by_mlbam(mlbam) or {}
    bref_status = "on by default for cards" if C.BREF_ENABLED else "off for cards (BREF_ENABLED=0)"
    checks = [
        ("MLB season stats", lambda: mlb.season_splits(mlbam, year, "hitting")),
        ("MLB league totals", lambda: mlb.league_totals(year)),
        ("Savant batted balls", lambda: savant.batted_ball(year, "batter").get(mlbam)),
        ("Savant sprint speed", lambda: savant.sprint_speed(year).get(mlbam)),
        ("Savant expected stats", lambda: savant.expected_stats(year, "batter").get(mlbam)),
        ("Savant OAA", lambda: savant.outs_above_average(year).get(mlbam)),
        ("Savant arm strength", lambda: savant.arm_strength(year).get(mlbam)),
        ("MLB fielding (positions)", lambda: mlb.fielding(mlbam, year)),
        ("Savant park factors", lambda: (lambda t: next(iter(t.values()), None))(savant.park_factors(year, ""))),
        ("Savant catcher framing", lambda: savant.catcher_framing(year).get(mlbam)),
        ("Savant catcher throwing", lambda: savant.catcher_throwing(year).get(mlbam)),
        ("Savant catcher blocking", lambda: savant.catcher_blocking(year).get(mlbam)),
        (f"Baseball Reference (curl_cffi) — {bref_status}",
         lambda: _bref_diagnostic(ids, year, http_get, bref)),
    ]
    results = []
    import time as _time
    for name, fn in checks:
        if name.startswith("Savant") and year < 2015:
            results.append((name, True, "skipped: Savant data starts in 2015 (cards skip it too)"))
            continue
        t0 = _time.time()
        try:
            out = repr(fn())[:600]
            results.append((f"{name} ({_time.time() - t0:.1f} s)", True, out))
        except Exception:
            results.append((f"{name} ({_time.time() - t0:.1f} s)", False, traceback.format_exc()[-1500:]))
    return page(request, "diagnostics.html", results=results, mlbam=mlbam, year=year,
                who=(ids.get("first", "") + " " + ids.get("last", "")).strip())


# ------------------------------------------------------------ search/card ---
@app.get("/", response_class=HTMLResponse)
def home(request: Request, q: str = ""):
    need_login(request)
    results = []
    if q:
        for r in players.search(q):
            results.append({**r, "seasons": assemble.seasons_for(r)})
    return page(request, "home.html", q=q, results=results, recent=db.list_cards()[:8],
                regressions=REGRESSIONS)


@lru_cache(maxsize=256)
def _build(kind, mlbam, year, regression):
    store = db.Store()
    lg, B, lg_notes = assemble.league(year, store)
    if kind == "pitcher":
        s = assemble.pitcher(mlbam, year, store)
        card = build_pitcher_card(s, B, regression=regression)
    else:
        s = assemble.hitter(mlbam, year, store)
        card = build_hitter_card(s, B, regression=regression)
    card["league_notes"] = lg_notes
    return json.dumps(card)


def build(kind, mlbam, year, regression):
    """Saved card if there is one (instant), otherwise build it and save it."""
    saved = db.get_built(kind, mlbam, year, regression, cardstore.VERSION)
    if saved:
        return json.loads(saved)
    j = _build(kind, mlbam, year, regression)
    try:
        db.put_built(kind, mlbam, year, regression, cardstore.VERSION, j)
    except Exception:
        pass                                    # saving is a bonus; the card still shows
    return json.loads(j)


@app.get("/card", response_class=HTMLResponse)
def card_page(request: Request, mlbam: int, year: int, kind: str = "auto",
              regression: str = C.DEFAULT_REGRESSION):
    need_login(request)
    if kind not in ("hitter", "pitcher", "auto") or regression not in dict(REGRESSIONS):
        raise HTTPException(400, "Unknown card options.")
    if kind == "auto":
        ready = db.built_kinds(mlbam, year, regression, cardstore.VERSION)
        kind = ready[0] if len(ready) == 1 else assemble.guess_kind(mlbam, year)
    try:
        card = build(kind, mlbam, year, regression)
    except assemble.NoData as e:
        return page(request, "nodata.html", reason=str(e), mlbam=mlbam, year=year, kind=kind,
                    regression=regression, seasons=_seasons(mlbam, year))
    except Exception as e:                      # a stats site down or changed its format
        return page(request, "nodata.html", mlbam=mlbam, year=year, kind=kind,
                    regression=regression, seasons=_seasons(mlbam, year),
                    reason=f"a stats source failed while building this card "
                           f"({type(e).__name__}: {str(e)[:160]}). Try again in a minute")
    opts = {"mlbam": mlbam, "year": year, "kind": kind, "regression": regression}
    return page(request, "card.html", card=card, rows=card_rows(card), opts=opts,
                face=card_face(card, mlbam), regressions=REGRESSIONS, saved=None,
                seasons=_seasons(mlbam, year))


def _seasons(mlbam, year):
    """Season list for the card page's switcher (always includes the current one)."""
    row = players.by_mlbam(mlbam)
    ys = assemble.seasons_for(row) if row else []
    return ys if year in ys else sorted(set(ys) | {year}, reverse=True)


@app.post("/collection")
def save(request: Request, mlbam: int = Form(...), year: int = Form(...),
         kind: str = Form(...), regression: str = Form(...)):
    need_login(request)
    card = build(kind, mlbam, year, regression)
    cid = db.save_card(user(request)["id"], card, mlbam,
                       {"kind": kind, "regression": regression, "year": year})
    return RedirectResponse(f"/collection/{cid}?saved=1", 303)


@app.get("/collection", response_class=HTMLResponse)
def collection(request: Request, who: str = ""):
    need_login(request)
    cards = db.list_cards()
    people = sorted({c["by"] for c in cards})
    if who:
        cards = [c for c in cards if c["by"] == who]
    for c in cards:
        c["face"] = card_face(c["card"], c.get("mlbam"))
    return page(request, "collection.html", cards=cards, people=people, who=who)


@app.get("/collection/{cid}", response_class=HTMLResponse)
def saved_card(request: Request, cid: int, saved: int = 0):
    need_login(request)
    r = db.get_card(cid)
    if not r:
        raise HTTPException(404, "That card isn't in the collection.")
    opts = {**r["options"], "mlbam": r["mlbam"]}
    return page(request, "card.html", card=r["card"], rows=card_rows(r["card"]), opts=opts,
                face=card_face(r["card"], r["mlbam"]),
                regressions=REGRESSIONS, saved={"id": cid, "by": r["by"], "just": bool(saved),
                                                "mine": r["user_id"] == user(request)["id"]})


@app.post("/collection/{cid}/delete")
def remove(request: Request, cid: int):
    need_login(request)
    r = db.get_card(cid)
    if r and (r["user_id"] == user(request)["id"] or user(request)["is_admin"]):
        db.delete_card(cid)
    return RedirectResponse("/collection", 303)


# -------------------------------------------------------------- uploads ---
@app.get("/uploads", response_class=HTMLResponse)
def uploads(request: Request):
    need_login(request)
    return page(request, "uploads.html", summary=db.fg_summary(), message=None)


@app.post("/uploads", response_class=HTMLResponse)
async def upload(request: Request, files: list[UploadFile] = File(...)):
    need_login(request)
    msgs = []
    for f in files:
        text = (await f.read()).decode("utf-8", errors="replace")
        kind, rows = read_fg(text)
        if not kind:
            msgs.append(f"{f.filename}: not a FanGraphs export this site recognizes.")
            continue
        n = db.save_fg(kind, rows, user(request)["id"])
        msgs.append(f"{f.filename}: {n} {kind} rows saved.")
    _build.cache_clear()
    assemble._LEAGUES.clear()
    db.clear_built()                            # new uploads can change any saved card
    return page(request, "uploads.html", summary=db.fg_summary(), message=" ".join(msgs))
