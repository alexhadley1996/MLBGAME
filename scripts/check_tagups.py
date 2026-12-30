"""Check the tag-up rule against real baseball, using the game simulator.

Rule (showdown/rules.py): caught outfield flies come in three depths on the chart.
  The manager decides whether to send the runner; the outfielder throws
  d20 + OF ARM - runner's RUNNING: safe at or under the first number, out at
  or over the second, held up in between.
  Runner on 3rd: FB no tag, FBm safe 17 or less / out 19+, FBd scores.
  Runner on 2nd, 3rd open: by depth and spray zone (TAG_THIRD).
The simulated manager sends when the odds beat real break-even rates.

Real benchmarks
  Runner on 3rd, caught outfield flies, 2023-24 (Kato & Yanai 2025, Statcast):
    75% tried, 72.5% scored, 2.1% thrown out (2,492 and 73 of 3,439).
    2000-2005 (Baseball Prospectus): about 78% scored, under 3% thrown out.
  Runner on 2nd, nobody out, caught fly, 2000-2005 (BP): takes 3rd 11.8% to LF,
    46.7% to CF, 55.3% to RF; about 2% thrown out.
  Sacrifice flies 2026: 1,298 in 183,849 PA.

    python scripts/check_tagups.py
"""
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from showdown import config as C, fixtures
from showdown.baseline import build_baseline
from showdown.game import Batter, Defense, Pitcher, Sim

RUN_MIX = {-3: .05, -2: .10, -1: .20, 0: .30, 1: .20, 2: .10, 3: .05}   # realistic spread of RUN
ARM_MIX = {-2: .10, -1: .20, 0: .40, 1: .20, 2: .10}                    # and of outfield ARM


def pick(rng, mix):
    r, acc = rng.random(), 0.0
    for k, w in mix.items():
        acc += w
        if r < acc:
            return k
    return k


def run(games=1500, innings=18, average_only=False, policy=None, green_light=False):
    league, _, _ = fixtures.load(2026)
    B = build_baseline(league)
    br = league.baserunning
    attempt = (br["SB2"] + br["CS2"] + br["SB3"] + br["CS3"]) / br["SBO"]
    p = Pitcher("avg", B.pitcher_chart, C.BASE_CONTROL)
    st = Counter()
    for g in range(games):
        rng = random.Random(g)
        lineup = [Batter(f"a{i}", B.hitter_chart, C.BASE_ONBASE, bats="R" if i % 5 < 3 else "L",
                         running=0 if average_only else pick(rng, RUN_MIX),
                         green_light=green_light and i == 0) for i in range(9)]
        d = Defense(arm={} if average_only else {of: pick(rng, ARM_MIX) for of in ("LF", "CF", "RF")},
                    range={} if average_only else {pos: pick(rng, ARM_MIX) for pos in ("1B", "2B", "3B", "SS")})
        st.update(Sim(lineup, p, d, seed=g, policy={"attempt_rate": attempt, **(policy or {})}).run(innings))
    return st, br


def report(st, br, title):
    f3 = st["FLY3"]
    tried = st["SF"] and (st["SF"] + st["TAG_HOME_OUT"])
    print(title)
    print(f"  Runner on 3rd, caught outfield fly: tried {tried / f3:.0%}, scored {st['SF'] / f3:.1%}, thrown out {st['TAG_HOME_OUT'] / f3:.1%}"
          f"   (real 2023-24: 75%, 72.5%, 2.1%;  2000-05: about 78% scored)")
    for o in (0, 1):
        row = []
        for of in ("LF", "CF", "RF"):
            n = st[f"FLY2_{o}_{of}"]
            row.append(f"{of} {st[f'FLY2ADV_{o}_{of}'] / n:.0%}" if n else f"{of} -")
        outs = sum(st[f"FLY2OUT_{o}_{of}"] for of in ("LF", "CF", "RF"))
        opp = sum(st[f"FLY2_{o}_{of}"] for of in ("LF", "CF", "RF"))
        print(f"  Runner on 2nd, 3rd open, {o} out: takes 3rd {'  '.join(row)}, thrown out {outs / opp:.1%}"
              + ("   (real: LF 12%  CF 47%  RF 55%, about 2%)" if o == 0 else ""))
    print(f"  Sac flies per PA {st['SF'] / st['PA']:.4f} (real {1298 / 183849:.4f});  runs per game "
          f"{st['R'] / (st['innings'] / 9):.2f} (real {br['R_per_G']:.2f})")


if __name__ == "__main__":
    print(f"Throw home (safe, out): {C.TAG_HOME}\nThrow to third (safe, out): {C.TAG_THIRD}")
    print(f"Fly outs: {C.FB_DEPTH_SHARE}\n")
    report(*run(), "MIXED RUNNERS AND ARMS")
    report(*run(average_only=True), "\nALL-AVERAGE PLAYERS")
