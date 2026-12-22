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
_SKIP = {"players.py", "fixtures.py", "__init__.py"}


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


# ------------------------------------------------------------- builder ---
STATE = {"running": False, "year": None, "total": 0, "done": 0, "built": 0,
         "skipped": 0, "failed": [], "current": "", "started": None, "finished": None}
_lock = threading.Lock()


def _ip(v):
    whole, _, outs = str(v or "0").partition(".")
    return int(whole or 0) + int(outs or 0) / 3


def regulars(year, min_pa, min_ip, fetch=None):
    """[(kind, mlbam, name)] for hitters with min_pa+ PA and pitchers with min_ip+ IP.
    Biggest workloads first, so the stars are ready soonest."""
    from showdown.sources.http import get
    fetch = fetch or (lambda url: get(url, max_age_days=1, as_json=True))
    out = []
    for group, kind in (("hitting", "hitter"), ("pitching", "pitcher")):
        d = fetch("https://statsapi.mlb.com/api/v1/stats?stats=season&group="
                  f"{group}&season={year}&sportId=1&playerPool=ALL&limit=5000")
        per = {}
        for sp in (d.get("stats") or [{}])[0].get("splits", []):
            pid = (sp.get("player") or {}).get("id")
            if not pid:
                continue
            st = sp.get("stat", {})
            amount = st.get("plateAppearances", 0) if kind == "hitter" else _ip(st.get("inningsPitched"))
            rec = per.setdefault(pid, {"name": sp["player"].get("fullName", ""), "total": [], "teams": []})
            (rec["teams"] if "team" in sp else rec["total"]).append(float(amount or 0))
        need = min_pa if kind == "hitter" else min_ip
        rows = []
        for pid, rec in per.items():
            amount = max(rec["total"]) if rec["total"] else sum(rec["teams"])
            if amount >= need:
                rows.append((amount, kind, pid, rec["name"]))
        out += [(k, pid, name) for _, k, pid, name in sorted(rows, reverse=True)]
    return out


def start(year, build, exists, min_pa=300, min_ip=80):
    """Build every regular's default card in a background thread (skips ones
    already saved, so running it again picks up where it stopped)."""
    with _lock:
        if STATE["running"]:
            return False
        STATE.update(running=True, year=year, total=0, done=0, built=0, skipped=0, failed=[],
                     current="finding regulars", started=time.time(), finished=None)

    def run():
        try:
            todo = regulars(year, min_pa, min_ip)
            STATE["total"] = len(todo)
            for kind, pid, name in todo:
                STATE["current"] = f"{name} ({kind})"
                try:
                    if exists(kind, pid, year):
                        STATE["skipped"] += 1
                    else:
                        build(kind, pid, year)
                        STATE["built"] += 1
                except Exception as e:
                    STATE["failed"].append(f"{name} ({kind}): {type(e).__name__}: {str(e)[:100]}")
                STATE["done"] += 1
        except Exception as e:
            STATE["failed"].append(f"couldn't get the list of regulars: {type(e).__name__}: {str(e)[:150]}")
        finally:
            STATE.update(running=False, current="", finished=time.time())

    threading.Thread(target=run, daemon=True).start()
    return True
