"""Season sims run in a background thread, one at a time; results go to the database."""
import json
import random
import threading
import time
import traceback

from showdown import sims
from . import db, simdata

STATE = {"running": False, "id": None, "year": None, "done": 0, "total": 0, "started": None, "stage": ""}
_lock = threading.Lock()


def start_season(year, games, regression, version, by, seed=None):
    """Start a season sim; returns its id, or None if one is already running."""
    with _lock:
        if STATE["running"]:
            return None
        seed = seed or random.randrange(1, 10 ** 6)
        sim_id = db.create_sim(year, games, regression, version, seed, by)
        STATE.update(running=True, id=sim_id, year=year, done=0, total=0, started=time.time(),
                     stage="getting the teams ready")

    def run():
        try:
            teams, cards, notes = simdata.season_teams(year, regression, version)
            if len(teams) < 2:
                raise RuntimeError(f"only {len(teams)} team{'s' if len(teams) != 1 else ''} with enough cards for {year}. "
                                   "Build that season's cards first (Accounts → Ready-made cards)")
            STATE["stage"] = "playing"

            def progress(done, total):
                STATE["done"], STATE["total"] = done, total
            season = sims.Season(teams, cards, games=games, seed=seed, progress=progress)
            result = season.run()
            log = result.pop("log")
            result["notes"] = notes + [f"{t.abbr}: {n}" for t in teams for n in t.notes]
            result["labels"] = {t.abbr: t.label() for t in teams}
            db.update_sim(sim_id, status="done", summary=json.dumps(result), log=json.dumps(log),
                          message=f"{len(log)} games in {time.time() - STATE['started']:.0f} s")
        except Exception as e:
            traceback.print_exc()
            db.update_sim(sim_id, status="failed", message=f"{type(e).__name__}: {str(e)[:300]}")
        finally:
            with _lock:
                STATE.update(running=False, stage="")

    threading.Thread(target=run, daemon=True, name=f"season-sim-{sim_id}").start()
    return sim_id
