"""Check the pitcher fatigue rule against real baseball, using the game simulator.

Real benchmarks
  Starters by time through the order, MLB 2016-2025 (MLB.com glossary):
    1st .713 OPS, 2nd .747, 3rd .780  (raw; about +9 wOBA points per time
    through once hitter/pitcher quality is controlled, Lichtman / BP 2013).
  Relievers who threw two complete innings, 2011-2015 (BP, "Stop, Miller Time"):
    RA9 1.77 in the first inning, 2.20 in the second (+0.43, +24%), and the
    real decline is probably a bit smaller (only relievers who did well are
    sent back out).

    python scripts/check_fatigue.py
"""
import dataclasses
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from showdown import config as C, fixtures
from showdown.baseline import build_baseline
from showdown.engine import build_pitcher_card
from showdown.game import Batter, Defense, Pitcher, Sim
from showdown.matchup import stats
from showdown.models import BattingLine

REAL_STARTER_OPS = {1: 0.713, 2: 0.747, 3: 0.780}
REAL_RELIEF_RA9 = (1.77, 2.20)


class FatigueSim(Sim):
    """One pitcher's outing; his Control changes batter by batter under `rule(inning, tto)`."""

    def __init__(self, lineup, pitcher, rule, seed, start_ix=0):
        super().__init__(lineup, dataclasses.replace(pitcher), Defense(), seed=seed)
        self.base = pitcher.control
        self.rule, self.bf, self.inning, self.ix = rule, 0, 1, start_ix
        self.by_tto = Counter()

    def pa(self, b, bases=None):
        self.bf += 1
        tto = (self.bf - 1) // 9 + 1
        self.p.control = self.base - self.rule(self.inning, tto)
        ev = super().pa(b, bases)
        self.by_tto[(tto, ev["type"])] += 1
        return ev

    def outing(self, innings):
        runs = []
        for _ in range(innings):
            runs.append(self.half_inning())
            self.inning += 1
        return runs


def ops_by_tto(counter, tto, weights):
    dist = Counter({k: v for (t, k), v in counter.items() if t == tto})
    if not sum(dist.values()):
        return None, 0
    s = stats(dist, weights)
    return s["OBP"] + s["SLG"], sum(dist.values())


def main(games=6000, outings=20000):
    league, _, pitchers = fixtures.load(2026)
    B = build_baseline(league)
    lineup = [Batter(f"Avg {i}", B.hitter_chart, C.BASE_ONBASE) for i in range(9)]

    # ------------------------------------------------------------ starters
    starter = Pitcher("Average starter", B.pitcher_chart, C.BASE_CONTROL)
    ip = 5                                      # 2026 starters averaged 5.05 innings per start
    starter_rules = {
        "No fatigue at all": lambda inn, t: 0,
        "Current rule (innings + order, added)": lambda inn, t: max(0, inn - ip) + max(0, t - 2),
        "Order rule only": lambda inn, t: max(0, t - 2),
        "Bigger of the two (not added)": lambda inn, t: max(max(0, inn - ip), max(0, t - 2)),
    }
    print(f"STARTERS: average starter (Control 3, IP {ip}) left in for 9 innings vs an average lineup, {games:,} games")
    print(f"  {'':40}  1st time   2nd time   3rd time   4th time  (OPS)")
    print(f"  {'Real MLB 2016-2025':40}  " + "   ".join(f"{REAL_STARTER_OPS[t]:.3f}   " for t in (1, 2, 3)) + "   (n/a)")
    for name, rule in starter_rules.items():
        tot = Counter()
        for g in range(games):
            s = FatigueSim(lineup, starter, rule, seed=g)
            s.outing(9)
            tot.update(s.by_tto)
        row = [ops_by_tto(tot, t, B.weights)[0] for t in (1, 2, 3, 4)]
        print(f"  {name:40}  " + "   ".join(f"{x:.3f}   " for x in row))
    print("  Real jumps: 1st->2nd +.034, 2nd->3rd +.033 OPS (raw; about 9 wOBA points each after controls).")

    # ------------------------------------------------------------ relievers
    base = pitchers[0]
    def closer(fipm, line):
        s = dataclasses.replace(base, name="RP", G=68, GS=0, IP=68.0, fip_minus=fipm, era_minus=fipm, allowed=line)
        c = build_pitcher_card(s, B, regression="as_happened")
        return Pitcher(f"Control {c['control']}", c["chart"], c["control"], c["mods"])
    relievers = {
        "Elite closer": closer(38, BattingLine(PA=260, H=36, D=7, T=0, HR=3, BB=18, SO=99, HBP=2)),
        "Good closer": closer(60, BattingLine(PA=260, H=48, D=9, T=1, HR=5, BB=22, SO=78, HBP=2)),
        "Average reliever": closer(100, BattingLine(PA=260, H=58, D=12, T=1, HR=8, BB=24, SO=60, HBP=3)),
    }
    relief_rules = {
        "Current rule (x3)": lambda inn, t: 3 * max(0, inn - 1) + 3 * max(0, t - 1),
        "Same as starters (-1/inning)": lambda inn, t: max(0, inn - 1) + max(0, t - 2),
        "-1/inning, order -1 from 2nd time": lambda inn, t: max(0, inn - 1) + max(0, t - 1),
        "Bigger of the two (order from 2nd time)": lambda inn, t: max(max(0, inn - 1), max(0, t - 1)),
    }
    print(f"\nRELIEVERS: IP 1, entering at a random spot in the order, {outings:,} three-inning outings each")
    r1, r2 = REAL_RELIEF_RA9
    print(f"  Real (BP, 2011-15): runs per 9 innings, 1st inning {r1:.2f} -> 2nd {r2:.2f}  (+{(r2 / r1 - 1) * 100:.0f}%)")
    for rname, p in relievers.items():
        print(f"  {rname} ({p.name}):")
        for name, rule in relief_rules.items():
            runs = [0, 0, 0]
            rng = random.Random(7)
            for o in range(outings):
                s = FatigueSim(lineup, p, rule, seed=o + 1, start_ix=rng.randrange(9))
                for i, r in enumerate(s.outing(3)):
                    runs[i] += r
            ra9 = [9 * r / outings for r in runs]
            print(f"    {name:36} RA9 {ra9[0]:.2f} -> {ra9[1]:.2f} (+{(ra9[1] / ra9[0] - 1) * 100:.0f}%) -> {ra9[2]:.2f} (+{(ra9[2] / ra9[0] - 1) * 100:.0f}%)")


if __name__ == "__main__":
    main()
