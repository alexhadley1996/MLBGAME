"""Card-math version and the ready-made card builder.

Every built card is saved in the database (table built_cards) so it opens
instantly next time. Saved cards are tagged with a version made from the
files that decide a card's numbers; when any of them changes, old cards are
ignored (and pruned at startup) and rebuilt on demand or by the builder.
"""
import hashlib
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Files whose changes alter card numbers. Search, fixtures and data-source
# plumbing are left out so tweaking them doesn't throw away every saved card.
# game.py (simulator), rules.py (table-play rules) and workings.py (the
# "how this card was built" explanation) don't change cards.
_SKIP = {"players.py", "fixtures.py", "__init__.py", "game.py", "rules.py", "workings.py", "sims.py"}


def card_version():
    h = hashlib.sha1()
    files = sorted(p for p in (ROOT / "showdown").glob("*.py") if p.name not in _SKIP)
    files += [ROOT / "data" / n for n in ("fg_constants.csv", "lahman_parks.csv", "salaries.csv")]
    for p in files:
        if p.exists():
            h.update(p.name.encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


VERSION = card_version()


# -------------------------------------------------------------- memory ---
def memory_mb():
    """(current, peak) memory of this process in MB, from Linux's /proc (None off Linux)."""
    cur = peak = None
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    cur = int(line.split()[1]) / 1024
                elif line.startswith("VmHWM:"):
                    peak = int(line.split()[1]) / 1024
    except OSError:
        pass
    return cur, peak


def log_memory(label):
    cur, peak = memory_mb()
    if cur is not None:
        print(f"[memory] {label}: {cur:.0f} MB now, {peak:.0f} MB peak", flush=True)


# ------------------------------------------------------- fast building ---
class BrefSwitch:
    """Stands in for config.BREF_ENABLED: true when Baseball Reference is on for
    the site AND the current thread isn't building in fast mode. Lets one
    build skip Baseball Reference without changing the card-math files."""

    def __init__(self, on):
        self.on = bool(on)
        self.local = threading.local()

    def __bool__(self):
        return self.on and not getattr(self.local, "fast", False)

    def __repr__(self):
        return repr(bool(self))


def install_switch():
    from showdown import config as C
    if not isinstance(C.BREF_ENABLED, BrefSwitch):
        C.BREF_ENABLED = BrefSwitch(C.BREF_ENABLED)
    return C.BREF_ENABLED


class fast_mode:
    """with fast_mode(True): ... builds skip Baseball Reference in this thread."""

    def __init__(self, fast):
        self.fast = bool(fast)

    def __enter__(self):
        sw = install_switch()
        self.prev = getattr(sw.local, "fast", False)
        sw.local.fast = self.fast or self.prev
        return self

    def __exit__(self, *exc):
        install_switch().local.fast = self.prev
        return False


# ------------------------------------------------------------- builder ---
STATE = {"running": False, "year": None, "everyone": False, "total": 0, "done": 0, "built": 0,
         "skipped": 0, "photos": 0, "no_photo": 0, "failed": [], "current": "",
         "started": None, "finished": None}
PHOTO_GAP_SECONDS = 0.5      # be gentle with MLB and Wikimedia between photo lookups
_lock = threading.Lock()


def _ip(v):
    whole, _, outs = str(v or "0").partition(".")
    return int(whole or 0) + int(outs or 0) / 3


# Older card versions whose cards of these kinds come out identical under the
# current code: they're retagged instead of rebuilt. Checked by building every
# fixture card, in every stat version, under both versions of the code.
CARRY_OVER = {
    "86143f9c370f": ("hitter",),      # 2026-12-30: only pitchers' IP changed (swingmen)
    "578b8ea8e8a9": ("hitter",),      # 2026-12-31: pitcher charts stop carrying triples;
}                                     # cards that used to crash (no balls in play) now build


def carry_over():
    """At startup: move cards forward from versions listed in CARRY_OVER."""
    from . import db
    moved = 0
    for old, kinds in CARRY_OVER.items():
        if old != VERSION:
            moved += db.carry_over(old, VERSION, kinds)
    return moved


def regulars(year, min_pa, min_ip, fetch=None, min_relief_ip=45, everyone=False, pitchers_hitting=False):
    """[(kind, mlbam, name)]: hitters with min_pa+ PA, pitchers with min_ip+ IP,
    and relievers (fewer starts than half their games) with min_relief_ip+ IP.
    everyone=True: every hitter with a plate appearance and every pitcher who got
    an out. Position players who pitched and pitchers who batted are left out;
    pitchers' hitting cards only when asked for (pitchers_hitting=True).
    Biggest workloads first, so the stars are ready soonest."""
    from showdown.sources.http import get
    from showdown.sources.http import season_age
    fetch = fetch or (lambda url: get(url, max_age_days=season_age(year), as_json=True))
    out = []
    for group, kind in (("hitting", "hitter"), ("pitching", "pitcher")):
        d = fetch("https://statsapi.mlb.com/api/v1/stats?stats=season&group="
                  f"{group}&season={year}&sportId=1&playerPool=ALL&limit=10000")
        per = {}
        for sp in (d.get("stats") or [{}])[0].get("splits", []):
            pid = (sp.get("player") or {}).get("id")
            if not pid:
                continue
            st = sp.get("stat", {})
            amount = st.get("plateAppearances", 0) if kind == "hitter" else _ip(st.get("inningsPitched"))
            part = (float(amount or 0), int(st.get("gamesStarted") or 0),
                    int(st.get("gamesPitched") or st.get("gamesPlayed") or 0))
            rec = per.setdefault(pid, {"name": sp["player"].get("fullName", ""), "total": [], "teams": [],
                                       "pos": (sp.get("position") or {}).get("abbreviation")})
            (rec["teams"] if "team" in sp else rec["total"]).append(part)
        rows = []
        for pid, rec in per.items():
            parts = rec["total"][:1] or rec["teams"]
            amount, gs, g = (sum(x[i] for x in parts) for i in range(3))
            if everyone:
                pos = rec["pos"]
                if kind == "hitter":
                    ok = amount >= 1 and (pos != "P" or pitchers_hitting)
                else:
                    ok = amount > 0 and (pos is None or pos in ("P", "TWP"))
            elif kind == "hitter":
                ok = amount >= min_pa
            else:
                reliever = g > 0 and gs < g / 2
                ok = amount >= min_ip or (reliever and amount >= min_relief_ip)
            if ok:
                rows.append((amount, kind, pid, rec["name"]))
        out += [(k, pid, name) for _, k, pid, name in sorted(rows, reverse=True)]
    return out


def start(year, build, exists, min_pa=300, min_ip=80, min_relief_ip=45, photo=None,
          remember=None, force=False, rebuild=None, done_since=None, since=None, fast=False,
          everyone=False, on_done=None):
    """Build every regular's default card in a background thread (skips ones
    already saved, so running it again picks up where it stopped). With
    photo(mlbam, year, team) -> bool, each card's automatic photo is found too.
    remember(data_or_None) records the job so a site restart can resume it.
    force=True rebuilds every card with rebuild(kind, mlbam, year), even saved
    ones; after a restart, cards rebuilt since the run began (done_since) are
    skipped."""
    with _lock:
        if STATE["running"]:
            return False
        STATE.update(running=True, year=year, force=force, fast=fast, everyone=everyone, total=0, done=0,
                     built=0, skipped=0, photos=0, no_photo=0, failed=[],
                     current="finding " + ("every player" if everyone else "regulars"),
                     started=time.time(), finished=None)

    began = since or time.time()

    def run():
        if remember:
            try:
                remember({"year": year, "force": force, "since": began, "fast": fast, "everyone": everyone})
            except Exception:
                pass
        finished = False
        try:
            STATE["current"] = "downloading the season's MLB tables"
            try:
                from showdown.sources import mlb_statsapi
                mlb_statsapi.warm_season(year)
            except Exception:
                pass
            todo = regulars(year, min_pa, min_ip, min_relief_ip=min_relief_ip, everyone=everyone)
            STATE["total"] = len(todo)
            for kind, pid, name in todo:
                STATE["current"] = f"{name} ({kind})"
                card = None
                try:
                    if force and rebuild and not (done_since and done_since(kind, pid, year, began)):
                        card = rebuild(kind, pid, year)
                        STATE["built"] += 1
                    else:
                        ready = exists(kind, pid, year)
                        card = build(kind, pid, year)      # instant when already saved
                        STATE["skipped" if ready else "built"] += 1
                except Exception as e:
                    STATE["failed"].append(f"{name} ({kind}): {type(e).__name__}: {str(e)[:100]}")
                if card and photo:
                    STATE["current"] = f"{name} ({kind}): photo"
                    try:
                        if photo(pid, year, card.get("team")):
                            STATE["photos"] += 1
                        else:
                            STATE["no_photo"] += 1
                    except Exception:
                        STATE["no_photo"] += 1
                    time.sleep(PHOTO_GAP_SECONDS)
                STATE["done"] += 1
            finished = True
        except Exception as e:
            STATE["failed"].append(f"couldn't get the list of players: {type(e).__name__}: {str(e)[:150]}")
        finally:
            if remember and finished:
                try:
                    remember(None)               # done: nothing to resume
                except Exception:
                    pass
            STATE.update(running=False, current="", finished=time.time())
        if finished and on_done:
            try:
                on_done()                        # e.g. start the next queued season
            except Exception:
                pass

    threading.Thread(target=run, daemon=True).start()
    return True
