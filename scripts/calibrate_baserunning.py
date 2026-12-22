"""Play an all-average lineup vs an average pitcher and compare to real 2026 rates.

    python scripts/calibrate_baserunning.py            # report with current targets
    python scripts/calibrate_baserunning.py --search   # grid-search the targets
"""
import sys, itertools
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from showdown import fixtures, config as C
from showdown.baseline import build_baseline
from showdown.game import Sim, Batter, Pitcher, Defense, report

league, _, _ = fixtures.load(2026)
B = build_baseline(league)
br = league.baserunning
REAL = {
    "R/G": br["R_per_G"],
    "SB%2": br["SB2"] / (br["SB2"] + br["CS2"]),
    "1st->3rd on 1B": br["1stS3"] / br["1stS"],
    "2nd->home on 1B": br["2ndSH"] / br["2ndS"],
    "1st->home on 2B": br["1stDH"] / br["1stD"],
    "GDP/PA": br["GDP"] / br["PA"],
    "ROE/PA": league.roe_rate,
    "SF/PA": 1298 / 183849,
}
ATTEMPT = (br["SB2"] + br["CS2"] + br["SB3"] + br["CS3"]) / br["SBO"]


def play(innings=30000, seed=None):
    """Average over several seeds: run totals are noisy."""
    if seed is None:
        rs = [play(innings // 5, seed=s) for s in (3, 5, 11, 21, 33)]
        return {k: sum(r[k] for r in rs) / len(rs) for k in rs[0]}
    lineup = [Batter(name=f"avg{i}", chart=B.hitter_chart, onbase=C.BASE_ONBASE,
                     bats="R" if i % 5 < 3 else "L") for i in range(9)]
    p = Pitcher(name="avg", chart=B.pitcher_chart, control=C.BASE_CONTROL)
    sim = Sim(lineup, p, Defense(), seed=seed, policy={"attempt_rate": ATTEMPT})
    return report(sim.run(innings))


def show(r):
    print(f"  {'':18}{'real':>8}{'sim':>8}")
    for k, v in REAL.items():
        fmt = "{:8.2f}" if k == "R/G" else "{:8.3f}"
        print(f"  {k:18}" + fmt.format(v) + fmt.format(r[k]))


if __name__ == "__main__":
    if "--search" in sys.argv:
        best = {}
        plays = {"1st_to_3rd_on_1B": "1st->3rd on 1B", "2nd_to_home_on_1B": "2nd->home on 1B",
                 "1st_to_home_on_2B": "1st->home on 2B", "double_play": "GDP/PA"}
        for play_key, metric in plays.items():
            rows = []
            for t in range(4, 19):
                C.TARGETS[play_key] = t
                r = play(innings=12000)
                rows.append((abs(r[metric] - REAL[metric]), t, r[metric]))
            rows.sort()
            C.TARGETS[play_key] = rows[0][1]
            best[play_key] = rows[0][1]
            print(f"{play_key}: target {rows[0][1]} -> {rows[0][2]:.3f} (real {REAL[metric]:.3f})")
        print("best targets:", best)
    show(play())
