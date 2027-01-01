"""MLBGAME website: build cards, save them to the shared collection."""
import os
import time
import json
import re
from urllib.parse import urlencode
import secrets
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from showdown import players, assemble, config as C
from showdown.engine import build_hitter_card, build_pitcher_card
from showdown import workings
from showdown.render import card_rows
from showdown.sources.fangraphs_csv import read as read_fg
from . import photoimport, salaryimport, db, auth, cardstore, timing
from .cardface import card_face
from . import photos
from . import printsheet
from . import simdata, simjob
from showdown import sims as SIMS

HERE = Path(__file__).resolve().parent
app = FastAPI(title="MLBGAME")
timing.install(app)
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
                   max_age=60 * 60 * 24 * 30, same_site="lax",
                   https_only=os.environ.get("HTTPS_ONLY", "") == "1")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
tpl = Jinja2Templates(directory=HERE / "templates")
tpl.env.filters["capitalize_first"] = lambda s: s[:1].upper() + s[1:]
tpl.env.filters["tag"] = lambda name: C.TRAIT_TAGS.get(name, "")
db.init()
cardstore.install_switch()               # lets single builds skip Baseball Reference
salaryimport.install()                   # salaries after 2016 come from the uploaded table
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


def need_admin(request):
    """Logged in as an admin, or off to the login page / a 403."""
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Admins only.")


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
    lib_count, lib_bytes = db.library_stats()
    return page(request, "admin.html", users=auth.all_users(), message=message, pb=st,
                pb_year=year, pb_ready=db.built_count(year, cardstore.VERSION),
                imp=dict(photoimport.STATE), lib_count=lib_count, lib_mb=lib_bytes / 1e6,
                sal_years=db.salary_summary(), pb_queue=_queue())


@app.post("/admin/salaries")
async def import_salaries(request: Request, file: UploadFile = File(...)):
    """Season salaries (mlbam,year,salary CSV) for years after the bundled 1995-2016 file."""
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Only the site admin can upload salaries.")
    raw = await file.read()
    try:
        out = salaryimport.import_text(raw.decode("utf-8-sig", "replace"))
    except ValueError as e:
        return _admin_page(request, str(e))
    if not out["saved"]:
        return _admin_page(request, "No salaries were found in that file."
                           + (f" First problem: {out['problems'][0]}" if out["problems"] else ""))
    yrs = out["years"]
    msg = (f"Saved {out['saved']:,} salaries for {yrs[0]}" + (f"\u2013{yrs[-1]}" if len(yrs) > 1 else "")
           + f". {out['cards_filled']:,} saved cards updated.")
    if out["duplicates"]:
        msg += f" {out['duplicates']} repeated lines (the later one was kept)."
    if out["problems"]:
        msg += f" {len(out['problems'])} lines skipped, e.g. {out['problems'][0]}."
    return _admin_page(request, msg)


@app.post("/admin/photos")
async def import_library_photos(request: Request, file: UploadFile = File(...)):
    """Bulk-add curated photos: a .zip of images plus manifest.csv."""
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Only the site admin can add library photos.")
    import tempfile, shutil, zipfile
    fd, path = tempfile.mkstemp(suffix=".zip")
    with os.fdopen(fd, "wb") as out:              # stream to disk, not memory
        shutil.copyfileobj(file.file, out, 1024 * 1024)
    if not zipfile.is_zipfile(path):
        os.remove(path)
        return _admin_page(request, "That file isn't a .zip. Zip the photos and manifest.csv together.")
    if not photoimport.start(path):
        os.remove(path)
        return _admin_page(request, "A photo import is already running.")
    return RedirectResponse("/admin", status_code=303)


C_PREBUILD_YEAR = 2026


def start_prebuild(year, force=False, since=None, fast=False, everyone=False):
    reg = C.DEFAULT_REGRESSION
    if force:
        assemble._LEAGUES.pop(int(year), None)      # recalculate the league too
    return cardstore.start(
        year,
        build=lambda kind, pid, y: build(kind, pid, y, reg, fast=fast),
        exists=lambda kind, pid, y: db.get_built(kind, pid, y, reg, cardstore.VERSION) is not None,
        photo=((lambda pid, y, team: bool(photos.lookup(pid, y, team, fetch=True).get("auto")))
               if photos.AUTO_PHOTOS else None),
        remember=lambda data: db.set_job("prebuild", data),
        force=force,
        rebuild=lambda kind, pid, y: build(kind, pid, y, reg, fresh=True, fast=fast),
        done_since=lambda kind, pid, y, t: db.built_since(kind, pid, y, reg, cardstore.VERSION, t),
        since=since, fast=fast, everyone=everyone, on_done=start_next_queued)


QUEUE_JOB = "prebuild_queue"


def _queue():
    try:
        return (db.get_job(QUEUE_JOB) or {}).get("seasons", [])
    except Exception:
        return []


def _save_queue(q):
    try:
        db.set_job(QUEUE_JOB, {"seasons": q} if q else None)
    except Exception:
        pass


def queue_season(year, everyone=True, fast=False):
    """Add a season to the builder's queue (once); it starts when the current run ends."""
    q = _queue()
    if not any(x["year"] == int(year) for x in q):
        q.append({"year": int(year), "everyone": bool(everyone), "fast": bool(fast)})
        _save_queue(q)
    return q


def start_next_queued():
    """Start the first queued season, if the builder is free."""
    q = _queue()
    if not q or cardstore.STATE["running"]:
        return False
    nxt = q.pop(0)
    _save_queue(q)
    return start_prebuild(nxt["year"], fast=nxt.get("fast", False), everyone=nxt.get("everyone", True))


@app.post("/card/rebuild")
def rebuild_card(request: Request, mlbam: int = Form(...), year: int = Form(...),
                 kind: str = Form(...), regression: str = Form(C.DEFAULT_REGRESSION),
                 speed: str = Form("full")):
    """Build this card again from the data sources (replaces the saved one)."""
    need_login(request)
    if kind not in ("hitter", "pitcher") or regression not in dict(REGRESSIONS):
        raise HTTPException(400, "Unknown card options.")
    assemble._LEAGUES.pop(int(year), None)
    url = f"/card?mlbam={mlbam}&year={year}&kind={kind}&regression={regression}"
    try:
        build(kind, mlbam, year, regression, fresh=True, fast=(speed == "fast"))
    except Exception as e:
        return page(request, "nodata.html", mlbam=mlbam, year=year, kind=kind,
                    regression=regression, seasons=_seasons(mlbam, year),
                    reason=f"rebuilding this card failed ({type(e).__name__}: {str(e)[:160]}); "
                           f"the saved card was kept. Try again in a minute")
    return RedirectResponse(url + "&rebuilt=1", status_code=303)


@app.on_event("startup")
def warm_search():
    """Build the player-name index in the background so the first search is quick."""
    import threading
    threading.Thread(target=lambda: players._vocab(), daemon=True).start()


@app.on_event("startup")
def carry_cards_forward():
    """Cards a code change didn't touch keep working without a rebuild."""
    try:
        moved = cardstore.carry_over()
        if moved:
            print(f"[cards] carried {moved} saved cards forward to version {cardstore.VERSION}")
    except Exception as e:
        print(f"[cards] carry-over failed: {e}")


@app.on_event("startup")
def stop_old_sims():
    """A season that was mid-run when the site restarted can't finish."""
    try:
        db.stop_running_sims("Stopped when the site restarted. Start it again.")
    except Exception:
        pass


@app.on_event("startup")
def resume_prebuild():
    """A deploy or restart stops the builder; pick it up again where it left off."""
    try:
        job = db.get_job("prebuild")
    except Exception:
        job = None
    if os.environ.get("NO_RESUME"):
        return
    import threading, time as _t
    # One time each: build every card of these seasons (asked for Dec 2026) so they
    # all open instantly. Each is recorded so it never queues itself again; the
    # admin page can run any season again. Everyone includes the regulars, so an
    # unfinished regulars run of a queued season is folded into it.
    q = _queue()
    if os.environ.get("DATA_MODE") != "fixtures":             # never in test mode
        for year, flag in AUTO_EVERYONE:
            try:
                if db.get_job(flag) is None:
                    db.set_job(flag, {"queued": _t.time()})
                    if not any(x["year"] == year for x in q):
                        q.append({"year": year, "everyone": True, "fast": False})
            except Exception:
                pass
        _save_queue(q)
    if job and job.get("year"):
        year, force, since = int(job["year"]), bool(job.get("force")), job.get("since")
        fast, everyone = bool(job.get("fast")), bool(job.get("everyone"))
        same = next((x for x in q if x["year"] == year), None)
        if same:
            everyone = everyone or same.get("everyone", False)
            q.remove(same)
            _save_queue(q)

        def later():
            _t.sleep(RESUME_DELAY_SECONDS)   # let the site finish starting (and pass Render's
            start_prebuild(year, force=force, since=since, fast=fast, everyone=everyone)
    elif q:
        def later():
            _t.sleep(RESUME_DELAY_SECONDS)
            start_next_queued()
    else:
        return
    threading.Thread(target=later, daemon=True).start()


AUTO_EVERYONE = [(2026, "auto_everyone_2026"), (2001, "auto_everyone_2001"),
                 # Dec 30 2026: swingmen's IP fixed. Hitter cards carry forward
                 # (cardstore.CARRY_OVER), so these runs only rebuild the pitchers.
                 (2026, "auto_pitchers_ip_2026"), (2001, "auto_pitchers_ip_2001"),
                 # Dec 31 2026: pitcher charts no longer carry triples (pitchers only again).
                 (2026, "auto_pitchers_triples_2026"), (2001, "auto_pitchers_triples_2001")]



RESUME_DELAY_SECONDS = int(os.environ.get("RESUME_DELAY_SECONDS", "90"))


@app.post("/admin/prebuild")
def prebuild(request: Request, year: int = Form(...), force: str = Form(""),
             speed: str = Form("full"), who: str = Form("regulars")):
    need_login(request)
    if not user(request)["is_admin"]:
        raise HTTPException(403, "Only the site admin can build ready-made cards.")
    started = start_prebuild(year, force=bool(force), fast=(speed == "fast"), everyone=(who == "everyone"))
    if started:
        return RedirectResponse("/admin", status_code=303)
    queue_season(year, everyone=(who == "everyone"), fast=(speed == "fast"))
    return _admin_page(request, f"The builder is busy, so {year} is queued: it starts on its own "
                                f"when the current run finishes.")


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
        ("MLB season tables (players in each)", lambda: {
            **{g: len(mlb._season_table(year, g) or {}) for g in ("hitting", "pitching", "fielding")},
            "handedness": len(mlb._season_people(year) or {})}),
        ("Savant park factors", lambda: (lambda t: next(iter(t.values()), None))(savant.park_factors(year, ""))),
        ("Savant catcher framing", lambda: savant.catcher_framing(year).get(mlbam)),
        ("Savant catcher throwing", lambda: savant.catcher_throwing(year).get(mlbam)),
        ("Savant catcher blocking", lambda: savant.catcher_blocking(year).get(mlbam)),
    ]
    if C.BREF_ENABLED:          # the page fetch is heavy (700 KB+ pages); only test it when it's on
        checks.append((f"Baseball Reference (curl_cffi) — {bref_status}",
                       lambda: _bref_diagnostic(ids, year, http_get, bref)))
    results = []
    import time as _time
    if not C.BREF_ENABLED:
        up = db.bref_summary().get(int(year), {})
        results.append(("Baseball Reference", True,
                        "page fetching is off (BREF_ENABLED=0); cards use the uploaded season tables. "
                        f"Uploaded for {year}: " + (", ".join(f"{t} ({n})" for t, n in up.items()) or "none")))
    cur, peak = cardstore.memory_mb()
    if cur is not None:
        results.append((f"Memory in use (Render free plan limit 512 MB)", True,
                        f"{cur:.0f} MB now, {peak:.0f} MB peak since the site started"))
    for name, fn in checks:
        if name.startswith("Savant") and year < 2015:
            results.append((name, True, "skipped: Savant data starts in 2015 (cards skip it too)"))
            continue
        t0 = _time.time()
        try:
            out = repr(fn())[:600]
            results.append((f"{name} ({_time.time() - t0:.1f} s)", True, out))
            cardstore.log_memory(f"diagnostics: {name}")
        except Exception:
            results.append((f"{name} ({_time.time() - t0:.1f} s)", False, traceback.format_exc()[-1500:]))
    return page(request, "diagnostics.html", results=results, mlbam=mlbam, year=year,
                who=(ids.get("first", "") + " " + ids.get("last", "")).strip())


# ------------------------------------------------------------ search/card ---
_YEAR_IN_QUERY = re.compile(r"(?:^|\s)'?(18[7-9]\d|19\d\d|20\d\d)(?=\s|$)")


def _split_year(q):
    """("Ken Griffey", 1997) from "Ken Griffey 1997"; (q, None) when there's no year."""
    m = _YEAR_IN_QUERY.search(q or "")
    if not m:
        return (q or "").strip(), None
    return (q[:m.start()] + " " + q[m.end():]).strip(), int(m.group(1))


def _played(row, year):
    return int(row["first_year"] or 0) <= year <= int(row["last_year"] or 0)


def _card_url(row, year=None):
    y = year if year and _played(row, year) else int(row["last_year"] or 0)
    return f"/card?mlbam={row['mlbam']}&year={y}"


def _search(q):
    """(matches, year, the one player meant if there's no doubt)."""
    name, year = _split_year(q)
    found = players.search(name) if name else []
    if year:
        found = [r for r in found if _played(r, year)]
    target = None
    if len(found) == 1:
        target = found[0]
    elif found and name:
        exact = [r for r in found if players._fold(r["full"]) == players._fold(name)]
        if len(exact) == 1:
            target = exact[0]
    return found, year, target


@app.get("/api/players")
def player_suggestions(request: Request, q: str = ""):
    """Suggestions while typing: up to 8 players, each with a link to his card."""
    need_login(request)
    found, year, _ = _search(q)
    return JSONResponse({"players": [
        {"name": r["full"], "years": f"{r['first_year']}–{r['last_year']}", "url": _card_url(r, year),
         "mlbam": r["mlbam"], "year": year if year and _played(r, year) else int(r["last_year"] or 0)}
        for r in found[:8]]})


@app.get("/", response_class=HTMLResponse)
def home(request: Request, q: str = "", all: int = 0):
    need_login(request)
    results = []
    if q:
        found, year, target = _search(q)
        if target and not all:                  # no doubt who's meant: straight to the card
            return RedirectResponse(_card_url(target, year), status_code=303)
        for r in found:
            results.append({**r, "seasons": assemble.seasons_for(r), "url": _card_url(r, year),
                            "pick": year if year and _played(r, year) else int(r["last_year"] or 0)})
    recent = []
    if not q:                                   # a search only needs the results, not the shelf
        recent = db.list_cards()[:8]
        for c in recent:
            c["face"] = card_face(c["card"], c.get("mlbam"))
    return page(request, "home.html", q=q, results=results, recent=recent,
                regressions=REGRESSIONS)


def _teams(mlbam, year, kind):
    """Up to two team abbreviations he played for that season, most playing time first."""
    if assemble.fixtures_mode():
        return []
    from showdown.sources import mlb_statsapi as mlb
    group = "pitching" if kind == "pitcher" else "hitting"
    key = "battersFaced" if kind == "pitcher" else "plateAppearances"
    rows = [sp for sp in mlb.season_splits(mlbam, year, group) if "team" in sp]
    names = mlb.teams(year)
    rows.sort(key=lambda sp: -(sp.get("stat", {}).get(key) or 0))
    out = []
    for sp in rows:
        abbr = (names.get(sp["team"]["id"]) or {}).get("abbr", "")
        if abbr and abbr not in out:
            out.append(abbr)
    return out[:2]


def _with_teams(card, mlbam, kind):
    if "teams" not in card:
        try:
            card["teams"] = _teams(mlbam, card.get("year"), kind) or [card.get("team")]
        except Exception:
            return card, False
        return card, True
    return card, False


@lru_cache(maxsize=256)
def _build(kind, mlbam, year, regression, fast=False):
    import time as _t
    t0 = _t.time()
    try:
        return _build_inner(kind, mlbam, year, regression, fast)
    finally:
        cardstore.log_memory(f"built {kind} {mlbam} {year} in {_t.time() - t0:.1f} s")


def _build_inner(kind, mlbam, year, regression, fast=False):
    store = db.Store()
    had_league = int(year) in assemble._LEAGUES
    with cardstore.fast_mode(fast):
        try:
            lg, B, lg_notes = assemble.league(year, store)
            if kind == "pitcher":
                s = assemble.pitcher(mlbam, year, store)
                card = build_pitcher_card(s, B, regression=regression)
            else:
                s = assemble.hitter(mlbam, year, store)
                card = build_hitter_card(s, B, regression=regression)
        finally:
            if fast and not had_league:
                assemble._LEAGUES.pop(int(year), None)   # don't leave a fast league for full builds
    card["league_notes"] = lg_notes
    card["workings"] = workings.explain(card, s, B, regression)
    if not card.get("salary") and year > 2016:      # say why, now that later salaries can be uploaded
        why = ("no salary listed for him this season" if db.salary_year(year)
               else f"no {year} salaries uploaded yet (Admin \u2192 Salaries)")
        card["flags"] = [why if f in salaryimport.STALE_FLAGS else f for f in card.get("flags") or []]
    card, _ = _with_teams(card, mlbam, kind)
    if fast and C.BREF_ENABLED:
        card["fast"] = True
        card.setdefault("flags", []).append(
            "built fast: Baseball Reference skipped (E slots use the league average, RUNNING "
            "uses sprint speed only). Rebuild for the full version")
    return json.dumps(card)


def build(kind, mlbam, year, regression, fresh=False, fast=False):
    """Saved card if there is one (instant), otherwise build it and save it.
    fresh=True rebuilds from the data sources even if a saved card exists;
    fast=True skips Baseball Reference."""
    if not fresh:
        saved = db.get_built(kind, mlbam, year, regression, cardstore.VERSION)
        if saved:
            card, changed = _with_teams(json.loads(saved), mlbam, kind)   # older saved cards
            if changed:
                try:
                    db.put_built(kind, mlbam, year, regression, cardstore.VERSION, json.dumps(card))
                    _SEASON_ROWS.pop((int(year), regression, cardstore.VERSION), None)
                except Exception:
                    pass
            return card
        j = _build(kind, mlbam, year, regression, fast)
    else:
        j = _build.__wrapped__(kind, mlbam, year, regression, fast)
    try:
        db.put_built(kind, mlbam, year, regression, cardstore.VERSION, j)
        _SEASON_ROWS.pop((int(year), regression, cardstore.VERSION), None)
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
                seasons=_seasons(mlbam, year), **_photo_ctx(request, opts, saved=None,
                                                            team=card.get("team")))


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


# ------------------------------------------------------------- seasons ---
HITTER_POS = ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH"]
SEASON_SORTS = [("best", "Best first"), ("name", "Name"), ("team", "Team"), ("pos", "Position"),
                ("rating", "Rating"), ("traits", "Traits"), ("salary", "Salary")]
# Column headers sort the list; the first tap uses the natural direction for that
# column (names A-Z, ratings and salaries high first), the next tap flips it.
SEASON_COLUMNS = [("name", "Player", "asc"), ("team", "Team", "asc"), ("pos", "Pos", "asc"),
                  ("rating", "Rating", "desc"), ("traits", "Traits", "asc"), ("salary", "Salary", "desc")]


def _money(text):
    """$6.5M -> 6500000 (None when there's no salary)."""
    m = re.match(r"\$?([\d.]+)\s*([MK]?)", (text or "").strip(), re.I)
    if not m:
        return None
    return float(m.group(1)) * {"M": 1e6, "K": 1e3}.get(m.group(2).upper(), 1)


def _season_row(mlbam, kind, card, regression):
    tags = [C.TRAIT_TAGS[t] for t in ((card.get("approach"), card.get("power")) if kind == "hitter"
                                      else (card.get("command"), card.get("gbfb")))
            if t in C.TRAIT_TAGS]
    if kind == "hitter":
        d = sorted(card.get("defense") or [], key=lambda x: -x.get("innings", 0))
        pos = [x["pos"] for x in d] or ["DH"]
        rating, label = card.get("onbase"), "On-Base"
    else:
        pos = [card.get("role") or "P"]
        rating, label = card.get("control"), "Control"
    order = (HITTER_POS + ["SP", "RP", "P"])
    return {"money": _money(card.get("salary")),
            "name": card.get("name", ""), "last": card.get("name", "").split(" ")[-1],
            "team": card.get("team", ""), "kind": kind, "pos": pos,
            "pos_order": order.index(pos[0]) if pos[0] in order else 99,
            "rating": rating, "label": label, "tags": tags, "salary": card.get("salary"),
            "spec": f"{mlbam}-{card.get('year')}-{kind}",
            "href": f"/card?mlbam={mlbam}&year={card.get('year')}&kind={kind}&regression={regression}"}


_SEASON_ROWS = {}            # (year, regression, version) -> (time, rows)
SEASON_CACHE_SECONDS = 120
SEASON_PAGE = 250           # rows shown at first; "Show more" adds this many


def _season_rows(year, regression):
    """Browser rows for one season, kept a couple of minutes so paging and
    sorting don't re-read every saved card."""
    key = (int(year), regression, cardstore.VERSION)
    count = db.built_count(year, cardstore.VERSION)
    hit = _SEASON_ROWS.get(key)
    if hit and hit[1] == count and time.time() - hit[0] < SEASON_CACHE_SECONDS:
        return hit[2]
    rows = [_season_row(m, k, c, regression) for m, k, c in db.list_built(year, regression, cardstore.VERSION)]
    _SEASON_ROWS[key] = (time.time(), count, rows)
    return rows


def _fold(text):
    """Lower-case and drop accents, so 'acuna' finds Acuña."""
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(ch)).lower()


@app.get("/season", response_class=HTMLResponse)
def season(request: Request, year: str = "", show: str = "all", team: str = "", pos: str = "",
           sort: str = "best", dir: str = "", regression: str = C.DEFAULT_REGRESSION, q: str = "",
           n: int = SEASON_PAGE):
    need_login(request)
    if regression not in dict(REGRESSIONS):
        regression = C.DEFAULT_REGRESSION
    years = db.built_years(cardstore.VERSION)
    all_years = year == "all"
    if not all_years:
        year = int(year) if str(year).isdigit() else (years[0] if years else 2026)
    rows = []
    for y in (years if all_years else [year]):
        rows += [dict(r, year=y) for r in _season_rows(y, regression)]
    teams = sorted({r["team"] for r in rows if r["team"]})
    total = len(rows)
    if show in ("hitter", "pitcher"):
        rows = [r for r in rows if r["kind"] == show]
    if team:
        rows = [r for r in rows if r["team"] == team]
    if pos:
        rows = [r for r in rows if pos in r["pos"]]
    if q.strip():
        words = _fold(q).split()
        rows = [r for r in rows if all(w in _fold(r["name"]) for w in words)]
    cols = ([("year", "Season", "desc")] if all_years else []) + SEASON_COLUMNS
    sorts = ([("year", "Season")] if all_years else []) + SEASON_SORTS
    natural = {c: d for c, _l, d in cols}
    if sort not in dict(sorts):
        sort = "best"
    direction = dir if dir in ("asc", "desc") else natural.get(sort, "asc")
    flip = direction != natural.get(sort, "asc")
    keys = {
        "best": lambda r: (r["kind"] != "hitter", -(r["rating"] or 0), r["last"]),
        "name": lambda r: (r["last"], r["name"], -r["year"]),
        "team": lambda r: (r["team"], r["kind"] != "hitter", r["pos_order"], r["last"]),
        "pos": lambda r: (r["pos_order"], -(r["rating"] or 0), r["last"]),
        # hitters' On-Base and pitchers' Control are different scales: hitters first, then pitchers
        "rating": lambda r: (r["kind"] != "hitter", -(r["rating"] or 0), r["last"]),
        "traits": lambda r: (not r["tags"], " ".join(r["tags"]), r["last"]),
        "salary": lambda r: (r["money"] is None, -(r["money"] or 0), r["last"]),
        "year": lambda r: (-r["year"], r["kind"] != "hitter", -(r["rating"] or 0), r["last"]),
    }
    rows.sort(key=keys[sort])
    if flip:
        if sort in ("rating", "salary"):        # flip within hitters/pitchers, blanks stay last
            keys_flip = {
                "rating": lambda r: (r["kind"] != "hitter", r["rating"] or 0, r["last"]),
                "salary": lambda r: (r["money"] is None, r["money"] or 0, r["last"]),
            }
            rows.sort(key=keys_flip[sort])
        else:
            rows.reverse()
    base = {"year": "all" if all_years else year, "show": show, "team": team, "pos": pos,
            "regression": regression, "q": q}
    columns = []
    for key, label, nat in cols:
        active = sort == key
        nxt = ("asc" if direction == "desc" else "desc") if active else nat
        columns.append({"label": label, "active": active,
                        "aria": ("ascending" if direction == "asc" else "descending") if active else None,
                        "arrow": ("▲" if direction == "asc" else "▼") if active else "",
                        "href": "/season?" + urlencode({**base, "sort": key, "dir": nxt})})
    matched = len(rows)
    n = max(SEASON_PAGE, min(int(n or SEASON_PAGE), 20000))
    more = "/season?" + urlencode({**base, "sort": sort, "dir": direction, "n": n + SEASON_PAGE}) if matched > n else None
    return page(request, "season.html", rows=rows[:n], matched=matched, total=total, more=more, step=SEASON_PAGE,
                years=years or [year], year=year, all_years=all_years, q=q,
                show=show, team=team, pos=pos, sort=sort, teams=teams, sorts=sorts,
                columns=columns, direction=direction,
                positions=HITTER_POS + ["SP", "RP"], regression=regression,
                regressions=REGRESSIONS, is_admin=user(request)["is_admin"])


def _spec_side(spec, regression):
    """'683002-2026-hitter' (card type optional) -> one side of the comparison page."""
    parts = (spec or "").split("-")
    mlbam, year = int(parts[0]), int(parts[1])
    kind = parts[2] if len(parts) > 2 and parts[2] in ("hitter", "pitcher") else "auto"
    if kind == "auto":
        ready = db.built_kinds(mlbam, year, regression, cardstore.VERSION)
        kind = ready[0] if len(ready) == 1 else assemble.guess_kind(mlbam, year)
    card = build(kind, mlbam, year, regression)
    return {"spec": f"{mlbam}-{year}-{kind}", "mlbam": mlbam, "year": year, "kind": kind,
            "card": card, "face": card_face(card, mlbam), "seasons": _seasons(mlbam, year),
            "href": f"/card?mlbam={mlbam}&year={year}&kind={kind}&regression={regression}"}


def _compare_rows(a, b):
    """[{"title", "rows": [{"label", "a", "b", "lead"}]}] lined up for the two cards.

    "lead" marks the better number ("a" or "b") when both cards are the same kind.
    """
    from .cardface import _attr_tokens, fmt_rating

    A, B = a["card"], b["card"]
    same = A["kind"] if A["kind"] == B["kind"] else None
    kinds = {A["kind"], B["kind"]}

    def real(card, key):
        return (card.get("validation") or {}).get("real", {}).get(key)

    def show(v, kind):
        if v is None:
            return ""
        if kind == "pct":
            return f"{v * 100:.1f}%"
        if kind == "num":
            return f"{v:.1f}"
        return f"{v:.3f}".lstrip("0") if v < 1 else f"{v:.3f}"

    def lead(va, vb, higher):
        if not same or va is None or vb is None or round(va, 4) == round(vb, 4):
            return None
        return "a" if (va > vb) == higher else "b"

    def traits(card):
        t = ((card.get("approach"), card.get("power")) if card["kind"] == "hitter"
             else (card.get("command"), card.get("gbfb")))
        return " ".join(C.TRAIT_TAGS[x] for x in t if x in C.TRAIT_TAGS) or "None"

    def tokens(card, group):
        return " ".join(it["text"] for it in _attr_tokens(card) if it["group"] == group)

    def rating(card):
        return card["onbase"] if card["kind"] == "hitter" else card["control"]

    def label(card):
        return "On-Base" if card["kind"] == "hitter" else "Control"

    ratings = [{"label": "Rating", "a": f"{label(A)} {rating(A)}", "b": f"{label(B)} {rating(B)}",
                "lead": lead(rating(A), rating(B), True)},
               {"label": "Traits", "a": traits(A), "b": traits(B), "lead": None}]
    if "hitter" in kinds:
        def defense(card):              # one line per position, worded like the card face
            if card["kind"] != "hitter":
                return ""
            lines, cur = [], []
            for it in _attr_tokens(card):
                if it["group"] != "def":
                    continue
                if it["pos"] and cur:
                    lines.append(" ".join(cur))
                    cur = []
                cur.append(it["text"])
            return "\n".join(lines + [" ".join(cur)] if cur else lines)

        def run(card, key):
            return fmt_rating(card.get(key)) if card["kind"] == "hitter" else ""

        def steal(card):
            if card["kind"] != "hitter":
                return ""
            return fmt_rating(card.get("steal")) + (" GREEN LIGHT" if card.get("green_light") else "")
        both = same == "hitter"
        ratings += [{"label": "Defense", "a": defense(A), "b": defense(B), "lead": None},
                    {"label": "RUN", "a": run(A, "running"), "b": run(B, "running"),
                     "lead": lead(A.get("running"), B.get("running"), True) if both else None},
                    {"label": "STL", "a": steal(A), "b": steal(B),
                     "lead": lead(A.get("steal"), B.get("steal"), True) if both else None}]
    if "pitcher" in kinds:
        ratings.append({"label": "Pitching", "a": tokens(A, "pit"), "b": tokens(B, "pit"), "lead": None})
    if A.get("salary") or B.get("salary"):
        ratings.append({"label": "Salary", "a": str(A.get("salary") or ""), "b": str(B.get("salary") or ""),
                        "lead": None})
    # hitters want these high; pitchers want them low (except strikeouts)
    stats = [("AVG", "AVG", "rate"), ("OBP", "OBP", "rate"), ("SLG", "SLG", "rate"), ("wOBA", "wOBA", "rate"),
             ("K%", "K%", "pct"), ("BB%", "BB%", "pct"), ("HR per 650 PA", "HR/650", "num")]
    season = []
    for lab, key, kind in stats:
        va, vb = real(A, key), real(B, key)
        higher = (key != "K%") if same == "hitter" else (key == "K%")
        season.append({"label": lab, "a": show(va, kind), "b": show(vb, kind), "lead": lead(va, vb, higher)})
    groups = [("SO", ["SO"]), ("BB and HBP", ["BB", "HBP"]), ("1B", ["1B"]), ("2B", ["2B"]),
              ("3B", ["3B"]), ("HR", ["HR"]), ("Asterisk plays", ["GB*", "LD*", "FB*"]),
              ("E and 3-2", ["E", "3-2"]),
              ("Outs", ["PU out", "LD out", "GB out", "FB out (shallow)", "FB out (medium)", "FB out (deep)"])]
    slots = [{"label": lab, "a": str(sum(A["chart"].get(k, 0) for k in keys)),
              "b": str(sum(B["chart"].get(k, 0) for k in keys)), "lead": None} for lab, keys in groups]
    season_title = ("Real season, park-adjusted" + (" (against him for pitchers)" if "pitcher" in kinds else ""))
    return [{"title": "Card ratings", "rows": ratings}, {"title": season_title, "rows": season},
            {"title": "Chart: slots out of 100", "rows": slots}]


def _compare_url(a="", b="", regression=C.DEFAULT_REGRESSION, **extra):
    params = {"a": a, "b": b, **extra}
    if regression != C.DEFAULT_REGRESSION:
        params["regression"] = regression
    return "/compare?" + urlencode({k: v for k, v in params.items() if v})


@app.get("/compare", response_class=HTMLResponse)
def compare(request: Request, a: str = "", b: str = "", q: str = "", side: str = "b",
            regression: str = C.DEFAULT_REGRESSION, pick: list[str] = Query([])):
    """Two cards side by side; a hitter against a pitcher also shows how they'd match up."""
    need_login(request)
    if regression not in dict(REGRESSIONS):
        regression = C.DEFAULT_REGRESSION
    if pick and not (a or b):                      # checked rows from the card browser
        return RedirectResponse(_compare_url(pick[0], pick[1] if len(pick) > 1 else "", regression), 303)
    side = "a" if side == "a" else "b"
    if side == "a" and a and not b:
        side = "b"
    matches, message = [], None
    if q.strip():
        found, year, target = _search(q)

        def spec(r):
            return f"{r['mlbam']}-{year if year and _played(r, year) else int(r['last_year'] or 0)}"
        if target:
            return RedirectResponse(_compare_url(spec(target) if side == "a" else a,
                                                 spec(target) if side == "b" else b, regression), 303)
        matches = [{"name": r["full"], "years": f"{r['first_year']}–{r['last_year']}",
                    "href": _compare_url(spec(r) if side == "a" else a, spec(r) if side == "b" else b, regression)}
                   for r in found[:12]]
        if not matches:
            message = f"No player matches “{q}”. Try just a last name."
    sides = {}
    for key, spec_text in (("a", a), ("b", b)):
        if spec_text:
            try:
                sides[key] = _spec_side(spec_text, regression)
            except (ValueError, IndexError):
                message = "That link doesn't name a card. Pick a player below."
            except assemble.NoData as e:
                message = f"No card for that season: {e}."
            except Exception as e:                  # a stats site down or changed its format
                message = f"A stats source failed while building that card ({type(e).__name__}). Try again in a minute."
    for key, other in (("a", "b"), ("b", "a")):
        if key in sides:
            s_ = sides[key]
            o = sides[other]["spec"] if other in sides else ""
            s_["clear"] = _compare_url(o if key == "b" else "", o if key == "a" else "", regression, side=key)
            s_["other"] = o
    sections = _compare_rows(sides["a"], sides["b"]) if len(sides) == 2 else []
    swap = _compare_url(sides["b"]["spec"], sides["a"]["spec"], regression) if len(sides) == 2 else None
    matchup = None
    if len(sides) == 2 and {sides["a"]["kind"], sides["b"]["kind"]} == {"hitter", "pitcher"}:
        from showdown.matchup import expected, stats, p_hitter
        h = sides["a"] if sides["a"]["kind"] == "hitter" else sides["b"]
        p = sides["b"] if h is sides["a"] else sides["a"]
        hc, pc = h["card"], p["card"]
        line = stats(expected(hc["chart"], pc["chart"], hc["onbase"], pc["control"], hc["mods"], pc["mods"]))
        wins = round(p_hitter(hc["onbase"], pc["control"]) * C.ADVANTAGE_DIE)
        matchup = {"hitter": hc["name"], "pitcher": pc["name"], "onbase": hc["onbase"], "control": pc["control"],
                   "wins": wins, "die": C.ADVANTAGE_DIE,
                   "line": [("AVG", f"{line['AVG']:.3f}".lstrip("0")), ("OBP", f"{line['OBP']:.3f}".lstrip("0")),
                            ("SLG", f"{line['SLG']:.3f}".lstrip("0")), ("K%", f"{line['K%'] * 100:.1f}%"),
                            ("BB%", f"{line['BB%'] * 100:.1f}%"), ("HR per 650 PA", f"{line['HR/650']:.1f}")]}
    return page(request, "compare.html", sides=sides, sections=sections, matchup=matchup, matches=matches,
                side=side, q=q, message=message, a=a, b=b, regression=regression, regressions=REGRESSIONS,
                swap=swap)


# ---------------------------------------------------------------- sims ---
SIM_GAMES = (162, 81, 40)


def _sim_year(text, years):
    return int(text) if str(text).isdigit() else (years[0] if years else 2026)


def _sim_team(teams, abbr, avoid=None):
    for t in teams:
        if t.abbr == abbr:
            return t
    return next((t for t in teams if t.abbr != avoid), teams[0] if teams else None)


def _rotation(team):
    """Starters for the picker, most starts first."""
    if not team:
        return []
    sp = sorted(((m, p) for m, p in team.pitchers.items() if p["gs"] > 0), key=lambda mp: -mp[1]["gs"])
    return [{"mlbam": m, "name": p["card"].get("name", ""), "gs": p["gs"]} for m, p in sp[:8]]


@app.get("/sims", response_class=HTMLResponse)
def sims_home(request: Request, ay: str = "", at: str = "", hy: str = "", ht: str = "", busy: int = 0):
    need_login(request)
    years = db.built_years(cardstore.VERSION)
    ay, hy = _sim_year(ay, years), _sim_year(hy, years)
    away_teams, _, away_notes = simdata.season_teams(ay, C.DEFAULT_REGRESSION, cardstore.VERSION)
    home_teams, _, home_notes = (simdata.season_teams(hy, C.DEFAULT_REGRESSION, cardstore.VERSION)
                                 if hy != ay else (away_teams, None, away_notes))
    away = _sim_team(away_teams, at)
    home = _sim_team(home_teams, ht, avoid=away.abbr if away and hy == ay else None)
    return page(request, "sims.html", years=years, ay=ay, hy=hy, away_teams=away_teams, home_teams=home_teams,
                away=away, home=home, away_rot=_rotation(away), home_rot=_rotation(home),
                notes=sorted(set(away_notes + home_notes)), seasons=db.list_sims(), job=simjob.STATE,
                busy=busy, game_counts=SIM_GAMES)


def _box_view(box):
    """Box score extras for the template: innings columns, IP text, batting notes."""
    n = max(len(box["away"]["line"]), len(box["home"]["line"]), 9)
    for key in ("away", "home"):
        side = box[key]
        side["cells"] = [("" if i >= len(side["line"]) else "X" if side["line"][i] is None else side["line"][i])
                         for i in range(n)]
        for p in side["pitching"]:
            p["ip"] = SIMS.ip_text(p["outs"])
        notes = []
        for label, k in (("2B", "2B"), ("3B", "3B"), ("HR", "HR"), ("SB", "sb"), ("CS", "cs"), ("SF", "sf")):
            who = [(b["name"].split(" ")[-1] + (f" {b[k]}" if b[k] > 1 else "")) for b in side["batting"] if b[k]]
            if who:
                notes.append((label, ", ".join(who)))
        side["notes"] = notes
    box["columns"] = list(range(1, n + 1))
    return box


@app.get("/sims/game", response_class=HTMLResponse)
def sim_game(request: Request, ay: str = "", at: str = "", hy: str = "", ht: str = "",
             asp: str = "", hsp: str = "", seed: str = ""):
    need_login(request)
    years = db.built_years(cardstore.VERSION)
    ay, hy = _sim_year(ay, years), _sim_year(hy, years)
    if not seed.isdigit():
        params = {"ay": ay, "at": at, "hy": hy, "ht": ht, "asp": asp, "hsp": hsp,
                  "seed": secrets.randbelow(10 ** 6) + 1}
        return RedirectResponse("/sims/game?" + urlencode({k: v for k, v in params.items() if v}), 303)
    away_teams, away_cards, _ = simdata.season_teams(ay, C.DEFAULT_REGRESSION, cardstore.VERSION)
    home_teams, home_cards, _ = simdata.season_teams(hy, C.DEFAULT_REGRESSION, cardstore.VERSION)
    away, home = _sim_team(away_teams, at), _sim_team(home_teams, ht)
    if not away or not home:
        return page(request, "sim_game.html", box=None, error="No team has enough cards for that season yet.")
    plans = []
    for team, pick in ((away, asp), (home, hsp)):
        plan = SIMS.plan_game(team)
        if pick.isdigit() and int(pick) in team.pitchers:
            plan["starter"] = int(pick)
            plan["bullpen"], plan["closer"] = SIMS.pick_bullpen(team, int(pick))
        plans.append(plan)
    box = SIMS.play_game(away, home, plans[0], plans[1], away_cards, seed=int(seed), home_cards=home_cards)
    base = {"ay": ay, "at": away.abbr, "hy": hy, "ht": home.abbr, "asp": asp, "hsp": hsp}
    links = {"again": "/sims/game?" + urlencode({k: v for k, v in base.items() if v}),
             "swap": "/sims/game?" + urlencode({k: v for k, v in {"ay": hy, "at": home.abbr, "hy": ay,
                                                                  "ht": away.abbr, "asp": hsp, "hsp": asp}.items() if v}),
             "change": "/sims?" + urlencode({"ay": ay, "at": away.abbr, "hy": hy, "ht": home.abbr})}
    return page(request, "sim_game.html", box=_box_view(box), links=links, seed=seed, error=None)


@app.post("/sims/season")
def sim_season_start(request: Request, year: int = Form(...), games: int = Form(162)):
    need_login(request)
    if games not in SIM_GAMES:
        games = 162
    sim_id = simjob.start_season(year, games, C.DEFAULT_REGRESSION, cardstore.VERSION, user(request)["username"])
    if sim_id is None:
        return RedirectResponse("/sims?busy=1#season", 303)
    return RedirectResponse(f"/sims/season/{sim_id}", 303)


def _sim_or_404(sim_id, with_log=False):
    s = db.get_sim(sim_id, with_log=with_log)
    if not s:
        raise HTTPException(404, "No sim with that number.")
    return s


@app.get("/sims/season/{sim_id}", response_class=HTMLResponse)
def sim_season(request: Request, sim_id: int):
    need_login(request)
    s = _sim_or_404(sim_id)
    if s["status"] != "done":
        live = simjob.STATE if simjob.STATE.get("id") == sim_id else None
        return page(request, "sim_season.html", sim=s, live=live, summary=None)
    summary = json.loads(s["summary"])
    return page(request, "sim_season.html", sim=s, live=None, summary=summary,
                standings=SIMS.standings(summary), leaders=SIMS.leaders(summary, n=5),
                labels=summary.get("labels", {}))


@app.get("/sims/season/{sim_id}/team/{abbr}", response_class=HTMLResponse)
def sim_season_team(request: Request, sim_id: int, abbr: str):
    need_login(request)
    s = _sim_or_404(sim_id, with_log=True)
    if s["status"] != "done":
        return RedirectResponse(f"/sims/season/{sim_id}", 303)
    summary = json.loads(s["summary"])
    team = next((t for t in summary["teams"] if t["abbr"] == abbr), None)
    if not team:
        raise HTTPException(404, "That team wasn't in this season.")
    bat = [dict(b, **SIMS.slash(b)) for b in summary["batting"] if b["abbr"] == abbr]
    bat.sort(key=lambda b: -b["pa"])
    pit = [dict(p, era=SIMS.era(p), whip=SIMS.whip(p), ip=SIMS.ip_text(p.get("outs", 0)))
           for p in summary["pitching"] if p["abbr"] == abbr]
    pit.sort(key=lambda p: (-p.get("gs", 0), -p.get("outs", 0)))
    games = []
    for g in json.loads(s["log"]):
        if abbr in (g["away"], g["home"]):
            home = g["home"] == abbr
            us, them = (g["hr"], g["ar"]) if home else (g["ar"], g["hr"])
            games.append({"n": g["n"], "opp": g["away"] if home else g["home"], "home": home,
                          "us": us, "them": them, "won": us > them, "inn": g["inn"]})
    return page(request, "sim_team.html", sim=s, summary=summary, team=team, bat=bat, pit=pit, games=games,
                labels=summary.get("labels", {}))


@app.get("/sims/season/{sim_id}/game/{n}", response_class=HTMLResponse)
def sim_season_game(request: Request, sim_id: int, n: int):
    need_login(request)
    s = _sim_or_404(sim_id, with_log=True)
    if s["status"] != "done":
        return RedirectResponse(f"/sims/season/{sim_id}", 303)
    log = json.loads(s["log"])
    if not 0 <= n < len(log):
        raise HTTPException(404, "No game with that number.")
    g = log[n]
    teams, cards, _ = simdata.season_teams(s["year"], s["regression"], cardstore.VERSION)
    by = {t.abbr: t for t in teams}
    note = None
    try:
        box = SIMS.play_game(by[g["away"]], by[g["home"]], g["plan"][g["away"]], g["plan"][g["home"]], cards,
                             seed=s["seed"] * 100003 + n)
        if (box["away"]["runs"], box["home"]["runs"]) != (g["ar"], g["hr"]):
            note = (f"This replay ended {box['away']['runs']}–{box['home']['runs']}, not {g['ar']}–{g['hr']} "
                    "as in the season: cards or rules have changed since it was simmed.")
    except (KeyError, TypeError):
        return page(request, "sim_game.html", box=None, error="The cards for this game have changed too much to replay it.")
    links = {"season": f"/sims/season/{sim_id}",
             "prev": f"/sims/season/{sim_id}/game/{n - 1}" if n > 0 else None,
             "next": f"/sims/season/{sim_id}/game/{n + 1}" if n + 1 < len(log) else None}
    return page(request, "sim_game.html", box=_box_view(box), links=links, seed=None, error=None,
                replay={"n": n, "day": g["day"], "note": note, "sim": s})


# ---------------------------------------------------------------- logos ---
@app.get("/logo/{team_id}/{year}.svg")
def team_logo(team_id: int, year: int, t: str = ""):
    """A club's corner logo for a season: era logo, today's logo, or a badge (logos.py)."""
    from . import logos
    svg, kind = logos.logo_svg(team_id or None, year or None, t)
    return Response(svg, media_type="image/svg+xml", headers={
        "Cache-Control": "public, max-age=2592000" if kind != "badge" else "public, max-age=86400",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:",
        "X-Content-Type-Options": "nosniff",
        "X-Logo-Source": kind})


@app.get("/admin/logos", response_class=HTMLResponse)
def admin_logos(request: Request):
    need_admin(request)
    from . import logos
    return page(request, "admin_logos.html", eras=logos.review())


@app.post("/admin/logos/check")
def admin_logos_check(request: Request, again: str = Form("")):
    """Fetch every era logo now (and, with 'again', forget earlier answers first)."""
    need_admin(request)
    from . import logos
    if again:
        db.forget_logos()
        logos._MEM.clear()
    seen = set()
    for era in logos.review():
        for s in era["spans"]:
            for key in s["refs"]:                      # every candidate, so the page shows them all
                if key not in seen:
                    seen.add(key)
                    kind, ref = key.split(":", 1)
                    logos.cached(kind, int(ref) if kind == "mlb" else ref)
    return RedirectResponse("/admin/logos", 303)


@app.get("/rules", response_class=HTMLResponse)
def rules(request: Request, v: str = ""):
    need_login(request)
    return page(request, "rules.html", version="dice" if v == "dice" else "manager")


@app.get("/ratings", response_class=HTMLResponse)
def ratings_page(request: Request):
    need_login(request)
    return page(request, "ratings.html")


@app.get("/rules/cards", response_class=HTMLResponse)
def rules_cards(request: Request, v: str = "", sets: int = 2, layout: str = printsheet.DEFAULT_LAYOUT):
    """Card-sized rules cheat sheets (four cards, front and back), one set per player."""
    need_login(request)
    from webapp import rulecards
    lo = printsheet.get_layout(layout)
    sets = max(1, min(6, int(sets or 2)))
    pages = printsheet.paginate(rulecards.items(sets), lo.key, include_backs=True, include_cut_marks=True)
    return page(request, "rules_cards.html", rc=rulecards.content("dice" if v == "dice" else "manager"),
                sets=sets, layout=lo, layouts=printsheet.LAYOUTS, pages=pages,
                sheet_count=len([p for p in pages if p.side == "front"]))


@app.get("/rules/cheatsheet", response_class=HTMLResponse)
def cheatsheet(request: Request, v: str = ""):
    need_login(request)
    return page(request, "cheatsheet.html", version="dice" if v == "dice" else "manager")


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


def _parse_id_list(values):
    """Parse ?ids=1,2&ids=3 into a deduplicated ordered list of positive ints."""
    out = []
    seen = set()
    for raw in values or []:
        for part in str(raw).split(","):
            part = part.strip()
            if part.isdigit():
                val = int(part)
                if val > 0 and val not in seen:
                    seen.add(val)
                    out.append(val)
    return out


def _flag_on(values, default=True):
    """HTML checkbox pattern uses a hidden '0' followed by checkbox '1'; last value wins."""
    if not values:
        return default
    last = str(values[-1]).strip().lower()
    return last not in ("0", "false", "no", "off", "")


@app.get("/collection/print")
def collection_print_redirect(request: Request):
    need_login(request)
    qs = request.url.query
    return RedirectResponse(f"/print?{qs}" if qs else "/print", 307)


@app.get("/print", response_class=HTMLResponse)
def print_sheets(request: Request, layout: str = printsheet.DEFAULT_LAYOUT,
                 who: str = "", team: str = "", copies: int = 1):
    need_login(request)
    lo = printsheet.get_layout(layout)
    include_backs = _flag_on(request.query_params.getlist("backs"), default=True)
    include_cuts = _flag_on(request.query_params.getlist("cuts"), default=True)
    selected_ids = _parse_id_list(request.query_params.getlist("ids"))
    copies = max(1, min(19, int(copies or 1)))

    all_cards = db.list_cards()
    people = sorted({c["by"] for c in all_cards if c.get("by")})
    teams = sorted({(c.get("team") or "").upper() for c in all_cards if c.get("team")})

    cards = all_cards
    if selected_ids:
        by_id = {c["id"]: c for c in all_cards}
        cards = [by_id[cid] for cid in selected_ids if cid in by_id]
    else:
        if who:
            cards = [c for c in cards if c["by"] == who]
        if team:
            team_up = team.strip().upper()
            cards = [c for c in cards if (c.get("team") or "").upper() == team_up]

    for c in cards:
        c["face"] = card_face(c["card"], c.get("mlbam"))

    expanded = []
    for c in cards:
        for _ in range(copies):
            expanded.append(c)

    pages = printsheet.paginate(
        expanded,
        lo.key,
        include_backs=include_backs,
        include_cut_marks=include_cuts,
    )
    sheet_count = len([p for p in pages if p.side == "front"])

    return page(
        request,
        "print_sheet.html",
        layout=lo,
        layouts=printsheet.LAYOUTS,
        pages=pages,
        total_cards=len(expanded),
        sheet_count=sheet_count,
        include_backs=include_backs,
        include_cuts=include_cuts,
        who=who,
        team=team.strip().upper(),
        people=people,
        teams=teams,
        selected_ids=selected_ids,
        copies=copies,
    )


@app.get("/collection/{cid}", response_class=HTMLResponse)
def saved_card(request: Request, cid: int, saved: int = 0):
    need_login(request)
    r = db.get_card(cid)
    if not r:
        raise HTTPException(404, "That card isn't in the collection.")
    opts = {**r["options"], "mlbam": r["mlbam"]}
    saved_info = {"id": cid, "by": r["by"], "just": bool(saved),
                  "mine": r["user_id"] == user(request)["id"]}
    return page(request, "card.html", card=r["card"], rows=card_rows(r["card"]), opts=opts,
                face=card_face(r["card"], r["mlbam"]),
                regressions=REGRESSIONS, saved=saved_info,
                **_photo_ctx(request, opts, saved=saved_info, team=r["card"].get("team")))


def _photo_ctx(request, opts, saved, team=None):
    if saved:
        nxt = f"/collection/{saved['id']}"
    else:
        nxt = (f"/card?mlbam={opts['mlbam']}&year={opts['year']}"
               f"&kind={opts['kind']}&regression={opts.get('regression', C.DEFAULT_REGRESSION)}")
    err = request.query_params.get("photo_error")
    ok = request.query_params.get("photo_ok")
    return {
        "picker": photos.picker_state(opts["mlbam"], opts["year"], opts["kind"],
                                      team=team, fetch=False),
        "photo_next": nxt,
        "photo_error": err,
        "photo_ok": ok,
        "photo_team": (team or "").strip().upper(),
    }


def _safe_next(nxt, mlbam, year, kind):
    nxt = (nxt or "").strip()
    if nxt.startswith("/collection/") or nxt.startswith("/card?"):
        return nxt
    return f"/card?mlbam={mlbam}&year={year}&kind={kind}"


def _photo_redirect(nxt, error=None, ok=None):
    sep = "&" if "?" in nxt else "?"
    if error:
        from urllib.parse import quote
        return RedirectResponse(f"{nxt}{sep}photo_error={quote(error)}", 303)
    if ok:
        from urllib.parse import quote
        return RedirectResponse(f"{nxt}{sep}photo_ok={quote(ok)}", 303)
    return RedirectResponse(nxt, 303)


@app.get("/card/photo/candidates")
def photo_candidates(request: Request, mlbam: int, year: int, kind: str = "hitter",
                     team: str = ""):
    """Load auto-photo candidates after the card HTML has already been sent."""
    need_login(request)
    if kind not in ("hitter", "pitcher"):
        raise HTTPException(400, "Unknown card options.")
    if not photos.AUTO_PHOTOS:                 # automatic photo search is off
        return JSONResponse({"candidates": [], "auto_label": "", "auto": {},
                             "framing": photos.card_framing(mlbam, year, kind, team or None),
                             "offline": photos.fixtures_mode(), "pending": False})
    found = photos.lookup(mlbam, year, team or None, fetch=True)
    return JSONResponse({
        "candidates": found.get("candidates") or [],
        "auto_label": ((found.get("auto") or {}).get("label") or ""),
        "auto": found.get("auto") or {},
        "framing": photos.card_framing(mlbam, year, kind, team or None),
        "offline": photos.fixtures_mode(),
        "pending": False,
    })


@app.get("/card/photo/framing")
def photo_framing(request: Request, mlbam: int, year: int, kind: str = "hitter",
                  team: str = ""):
    """Cached framing for the card face. Does not start a network photo lookup."""
    need_login(request)
    if kind not in ("hitter", "pitcher"):
        raise HTTPException(400, "Unknown card options.")
    return JSONResponse(photos.card_framing(mlbam, year, kind, team or None))


@app.get("/photo/{mlbam}/{year}/{kind}")
def card_photo(request: Request, mlbam: int, year: int, kind: str, team: str = ""):
    need_login(request)
    if kind not in ("hitter", "pitcher"):
        raise HTTPException(400, "Unknown card options.")
    found = photos.resolve(mlbam, year, kind, team=team or None)
    if found["kind"] == "upload":
        return Response(found["data"], media_type=found["mime"],
                        headers={"Cache-Control": "private, max-age=60"})
    if found["kind"] == "library":
        # Revalidate each time (cheap 304) so a newly picked photo shows at once.
        if request.headers.get("if-none-match") == found["etag"]:
            return Response(status_code=304, headers={"ETag": found["etag"]})
        data, mime, _created = db.library_data(found["id"])
        if data:
            return Response(data, media_type=mime,
                            headers={"ETag": found["etag"], "Cache-Control": "private, no-cache"})
    if found["kind"] == "redirect":
        return RedirectResponse(found["url"], status_code=302)
    # never cached: once a photo is picked, the card must show it right away
    return Response(photos.silhouette_svg(kind), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-store"})


@app.get("/card/photo/search")
def photo_search(request: Request, q: str = "", mlbam: int = 0, year: int = 0):
    """'Find more': photos for a typed search, for someone to pick from."""
    need_login(request)
    found, notes = photos.find_more(q, mlbam=mlbam or None, year=year or None)
    return JSONResponse({"candidates": found, "notes": notes})


def _card_team(mlbam, year, kind):
    """The card's team when a form didn't send one (from its saved card)."""
    saved = db.get_built(kind, mlbam, year, C.DEFAULT_REGRESSION, cardstore.VERSION)
    try:
        return (json.loads(saved).get("team") or "") if saved else ""
    except Exception:
        return ""


@app.post("/card/photo")
async def save_card_photo(request: Request, mlbam: int = Form(...), year: int = Form(...),
                          kind: str = Form(...), action: str = Form(...),
                          next: str = Form(""), url: str = Form(""),
                          focus: str = Form("auto"), team: str = Form(""),
                          focus_x: str = Form(""), focus_y: str = Form(""),
                          zoom: str = Form(""),
                          file: UploadFile | None = File(None)):
    need_login(request)
    if kind not in ("hitter", "pitcher"):
        raise HTTPException(400, "Unknown card options.")
    nxt = _safe_next(next, mlbam, year, kind)
    team = (team or _card_team(mlbam, year, kind) or "").strip().upper()
    try:
        if action == "url":
            clean = photos.validate_image_url(url)
            try:
                # Copy it into the photo library: instant from then on, and reused
                # for this player's other cards.
                photos.save_url_to_library(mlbam, year, team, clean, source="picked")
                db.reset_card_photo(mlbam, year, kind)
                return _photo_redirect(nxt, ok="Photo saved to your photo library.")
            except ValueError:
                # Some sites refuse copies but allow showing the image: keep it as a link.
                cached = (photos.lookup(mlbam, year, team or None, fetch=False)
                          if photos.AUTO_PHOTOS else {})
                framing = photos.framing_for_url(clean, (cached or {}).get("candidates") or [])
                db.save_card_photo(mlbam, year, kind, "url", url=clean, focus="auto",
                                   focus_x=framing["focus_x"], focus_y=framing["focus_y"],
                                   zoom=framing["zoom"])
                return _photo_redirect(nxt, ok="Saved as a link (that site wouldn't let us keep a copy).")
        if action == "upload":
            if file is None:
                raise ValueError("Choose a JPEG, PNG, or WebP photo.")
            raw = await file.read()
            photos.process_upload(raw, file.content_type or "")       # size and type checks
            photos.save_to_library(mlbam, year, team, raw, "upload",
                                   f"uploaded by {user(request)['username']}")
            db.reset_card_photo(mlbam, year, kind)
            return _photo_redirect(nxt, ok="Photo uploaded to your photo library.")
        if action == "reset":
            db.delete_library_photo(mlbam, year, team)
            db.reset_card_photo(mlbam, year, kind)
            return _photo_redirect(nxt, ok="Back to the auto photo.")
        if action == "focus":
            norm = photos.normalize_focus(focus, "auto")
            if norm == "auto":
                db.save_photo_framing(mlbam, year, kind, None, None, None, focus="auto")
            else:
                db.save_photo_focus(mlbam, year, kind, norm)
            return _photo_redirect(nxt, ok="Framing saved.")
        if action == "reframe":
            try:
                fx = max(0.0, min(100.0, float(focus_x)))
                fy = max(0.0, min(100.0, float(focus_y)))
                zm = max(1.0, min(3.0, float(zoom or 1.0)))
            except (TypeError, ValueError):
                raise ValueError("Invalid framing values.")
            db.save_photo_framing(mlbam, year, kind, round(fx, 1), round(fy, 1), round(zm, 2), focus="custom")
            return _photo_redirect(nxt, ok="Custom framing saved.")
        raise ValueError("Unknown photo action.")
    except ValueError as e:
        return _photo_redirect(nxt, error=str(e))


@app.post("/collection/{cid}/delete")
def remove(request: Request, cid: int):
    need_login(request)
    r = db.get_card(cid)
    if r and (r["user_id"] == user(request)["id"] or user(request)["is_admin"]):
        db.delete_card(cid)
    return RedirectResponse("/collection", 303)


# -------------------------------------------------------------- uploads ---
@app.get("/uploads", response_class=HTMLResponse)
def uploads(request: Request, year: int = 0):
    need_login(request)
    return _uploads_page(request, bref_year=year or None)


def _uploads_page(request, message=None, bref_year=None):
    from showdown.sources import bref_csv
    year = bref_year or C_PREBUILD_YEAR
    return page(request, "uploads.html", summary=db.fg_summary(), message=message,
                bref_summary=db.bref_summary(), bref_tables=bref_csv.TABLES,
                bref_year=year, bref_pages={t: u.format(year=year) for t, u in bref_csv.PAGES.items()})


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
    return _uploads_page(request, " ".join(msgs))


@app.post("/uploads/bref", response_class=HTMLResponse)
async def upload_bref(request: Request, year: int = Form(...), pasted: str = Form(""),
                      files: list[UploadFile] = File(default=[])):
    """Baseball Reference season tables (CSV export, or the table copied and pasted)."""
    from showdown.sources import bref_csv
    need_login(request)
    u = user(request)
    texts = [(f.filename, (await f.read()).decode("utf-8", "replace")) for f in files if f and f.filename]
    if pasted.strip():
        texts.append(("pasted table", pasted))
    if not texts:
        return _uploads_page(request, "Choose a file or paste a table first.", year)
    msgs = []
    for label, text in texts:
        table, rows = bref_csv.read(text)
        if not table or not rows:
            msgs.append(f"{label}: not a Baseball Reference table I know (see the list below).")
            continue
        n = db.save_bref(year, table, rows, u["id"])
        msgs.append(f"{label}: {bref_csv.LABELS[table]} for {year}, {n} players.")
    db.clear_built_year(year)                   # that season's saved cards rebuild with it
    _build.cache_clear()
    assemble._LEAGUES.pop(int(year), None)
    return _uploads_page(request, " ".join(msgs), year)
