"""Check extra bases on hits against real baseball, using the game simulator.

Rule (showdown/rules.py, HIT_THROWS): the manager decides whether his runner
tries; the outfielder throws d20 + ARM - runner's RUNNING. At or under the
spray zone's safe number he makes it, at or over the out number he's thrown
out, in between the coach holds him up. Two outs, going home: safe on 4 higher.

Real benchmarks
  2023 actual plays (through July 4; PudnerSports tally):
    1st->3rd on a single  30.3% made, 1.3% thrown out (8,324 chances)
    2nd->home on a single 60.3% made, 4.0% thrown out (4,785)
    1st->home on a double 41.7% made, 2.4% thrown out (2,544)
  By fielder (THT, 2000-04, one out): 1st->3rd LF 13.5% CF 28.1% RF 41.9%;
    2nd->home LF 51.5% CF 72.5% RF 57.8%; 1st->home on a double LF 29% CF 58.5% RF 28.8%.
  1980-83 (Levitt): 1st->3rd LF 19.1% CF 34.6% RF 49.4%; 1st->home on a double
    LF 40.5% CF 58.6% RF 37.7%.
  By outs (Beyond the Box Score, 2012): scoring from 2nd on a single 51% with one
    out, 76% with two; with nobody out under 1% of runners thrown out.
  Two outs, runner on 1st, double (THT): about 80% score on a ball to CF, 43% to LF.

    python scripts/check_running.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from check_tagups import run   # same mixed-player setup

from showdown import config as C

PLAYS = [("1stS", "1st->3rd on a single ", "30.3%", "1.3%"),
         ("2ndS", "2nd->home on a single", "60.3%", "4.0%"),
         ("1stD", "1st->home on a double", "41.7%", "2.4%")]
ZONES = ("LF", "LC", "CF", "RC", "RF")


def pct(st, key, res, tag=""):
    n = st[key + tag]
    return st[f"{key}_{res}{tag}"] / n if n else 0.0


def report(st, title):
    print(title)
    for key, name, real_made, real_out in PLAYS:
        tried = 1 - pct(st, key, "stay")
        print(f"  {name}: made {pct(st, key, 'safe'):.1%}  held {pct(st, key, 'held'):.1%}  "
              f"out {pct(st, key, 'out'):.1%}  (tried {tried:.0%})   real: made {real_made}, out {real_out}")
        print("      by zone: " + "  ".join(f"{z} {pct(st, key, 'safe', '_z' + z):.0%}" for z in ZONES)
              + "      by outs: " + "  ".join(f"{o}: {pct(st, key, 'safe', f'_o{o}'):.0%} "
                                             f"(out {pct(st, key, 'out', f'_o{o}'):.1%})" for o in (0, 1, 2)))
    print(f"  runs per game {st['R'] / (st['innings'] / 9):.2f}")


if __name__ == "__main__":
    print("Safe numbers / out:", {k: (v['safe'], v['out']) for k, v in C.HIT_THROWS.items()})
    st, br = run()
    report(st, "\nMixed runners (RUN -3..+3) and arms (ARM -2..+2):")
    st, br = run(average_only=True)
    report(st, "\nAll average:")
