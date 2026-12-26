"""Check runners moving up on ground-ball outs against real baseball.

Rule (showdown/rules.py): ground-ball out, fewer than two outs, runner not forced.
The infielder throws d20 + Range - runner's RUNNING: safe at or under the first
number, out at or over the second, held in between (GB_SECOND, GB_THIRD). A runner
on third may read the grounder or go on contact (safe +2, out on 3 lower); the
simulated manager picks whatever is worth the most runs (2021-24 run expectancy).

Real benchmarks: Retrosheet play-by-play, 2021-24 regular seasons, ground-ball
outs (not bunts) with fewer than two outs, counted by the fielder who handled it.
    python scripts/check_grounders.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from check_tagups import run   # same mixed-player setup (plus infield Range)

from showdown import config as C

REAL_2ND = {"1B": (97.5, 1.6, 0.9), "2B": (96.1, 3.1, 0.7), "SS": (49.1, 42.8, 8.0), "3B": (15.7, 82.1, 2.2)}
REAL_3RD = {0: {"1B": (41, 53, 6), "2B": (57, 41, 2), "SS": (47, 48, 5), "3B": (31, 62, 8), "all": (43, 52, 5)},
            1: {"1B": (56, 28, 17), "2B": (62, 25, 13), "SS": (57, 24, 19), "3B": (41, 32, 27), "all": (51, 29, 20)}}


def line(st, key, tag):
    n = st[key + tag]
    if not n:
        return "  -"
    s, h, o = (st[f"{key}_{r}{tag}"] / n * 100 for r in ("safe", "held", "out"))
    h += st[f"{key}_stay{tag}"] / n * 100
    return f"{s:3.0f}/{h:3.0f}/{o:3.0f}"


def report(st, title):
    print(title)
    print("  Runner on 2nd, moves up / stays / out:")
    for pos, real in REAL_2ND.items():
        print(f"    to {pos}: game {line(st, 'GB2', '_' + pos)}   real {real[0]:.0f}/{real[1]:.0f}/{real[2]:.0f}")
    for o in (0, 1):
        print(f"  Runner on 3rd, {o} out, scores / holds / out:"
              f"  (went on contact {st[f'GB3_contact_o{o}'] / max(1, st[f'GB3_o{o}']):.0%} of the time)")
        for pos in ("1B", "2B", "SS", "3B"):
            r = REAL_3RD[o][pos]
            print(f"    to {pos}: game {line(st, 'GB3', f'_{pos}_o{o}')}   real {r[0]}/{r[1]}/{r[2]}")
        r = REAL_3RD[o]["all"]
        print(f"    all:   game {line(st, 'GB3', f'_o{o}')}   real {r[0]}/{r[1]}/{r[2]}")
    print(f"  runs per game {st['R'] / (st['innings'] / 9):.2f}")


if __name__ == "__main__":
    print("Runner on 2nd:", C.GB_SECOND, "\nRunner on 3rd:", C.GB_THIRD, " contact play:", C.CONTACT_PLAY)
    st, _ = run(games=30000)
    report(st, "\nMixed runners (RUN -3..+3), infield Range -2..+2:")
