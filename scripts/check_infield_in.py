"""Check the infield-in rule: what it costs and what it buys.

Rule (showdown/rules.py, INFIELD_IN): the defense may bring the infield in with a
runner on 3rd, first base empty and fewer than two outs. Every grounder out gets
through for a single on a d20 roll of 1-2, and a runner on 3rd on a grounder is
safe on 6 lower and out on 2 lower.

Plays the same games twice, infield always back and always in (when allowed),
with the usual mix of runners and fielders.

Real benchmarks
  More grounders get through: batting average .366 with the infield in vs .296 back
  on grounders and short liners (SIS, 2015-18); .348 vs .265 overall (John Walsh).
  Runner on 3rd: the batting team scored on 49% of grounders and short liners with
  the infield in vs 63% back (SIS). Infield back lowers expected runs, while infield
  in lowers the batting team's chances of winning (Paraball Notes, Statcast, 2015-25):
  it trades more runs on average for less chance of that one run scoring.
    python scripts/check_infield_in.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from check_tagups import run

from showdown import config as C


def gb3(st, key, o):
    n = st[f"{key}_o{o}"]
    if not n:
        return "-"
    s, o_ = st[f"{key}_safe_o{o}"] / n, st[f"{key}_out_o{o}"] / n
    return f"scores {s:.0%}, out {o_:.0%}"


if __name__ == "__main__":
    print("Infield in:", C.INFIELD_IN)
    back, _ = run(games=20000)
    inn, _ = run(games=20000, policy={"infield_in": "always"})
    print(f"\nGrounder outs that get through the drawn-in infield: "
          f"{inn['IFIN_THROUGH'] / max(1, inn['IFIN_GBO']):.1%}")
    print("Runner on 3rd, grounder out (first base empty):")
    for o in (0, 1):
        print(f"  {o} out:  back {gb3(back, 'GB3', o):22}  in {gb3(inn, 'GB3IN', o)}")
    for name, st in (("back", back), ("in", inn)):
        n = st["R3_INN"]
        print(f"From runner on 3rd (1st empty, < 2 outs) to the end of the inning, infield {name}: "
              f"{st['R3_RUNS'] / n:.3f} runs, scored at least once {st['R3_SCORED'] / n:.1%}")
