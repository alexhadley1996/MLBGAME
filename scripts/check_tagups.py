"""Check tag-up rules against real baseball, using the game simulator.

Real benchmarks
  Caught fly balls, 2000-2005 (Baseball Prospectus, "Schrodinger's Bat: An Air of Advancement"):
    runner on 3rd tags and scores about 78% of the time, thrown out under 3%;
    runner on 2nd, nobody out, caught fly: takes 3rd 11.8% to LF, 46.7% to CF,
    55.3% to RF, thrown out about 2%.
  Runner on 3rd, fewer than 2 outs, scores during the plate appearance:
    50.7% in the 2010s (FanGraphs, from Baseball Reference). This also counts
    wild pitches, passed balls and errors, which the simulator leaves out.
  Sacrifice flies 2026: 1,298 in 183,849 PA.

    python scripts/check_tagups.py

The proposed rule (on the rules page since Dec 2026) is tested here by patching
the simulator; showdown/game.py still plays the old tag-ups, because editing it
changes the card version. Fold NEW_FLY into game.py with the next card-math change.
"""
import inspect
import os
import sys
import textwrap
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from showdown import config as C, fixtures, game
from showdown.baseline import build_baseline
from showdown.game import Batter, Defense, Pitcher, Sim

# Proposed rule: one roll that covers both the coach's decision and the play.
#   3rd: deep fly scores; shallow fly: d20 + RUN - OF ARM >= TAG3 scores, natural 1 out, else holds.
#   2nd (3rd open): any outfield fly: d20 + RUN - OF ARM + field + depth >= TAG2 takes 3rd,
#   natural 1 out, else holds.
TAG3 = 10
TAG2 = 11
FIELD2 = {"LF": -8, "CF": -1, "RF": 0}
DEPTH2 = 3            # deep fly +3, shallow fly -3

NEW_FLY = '''
    elif t in ("FB out (deep)", "FB out (shallow)"):
        deep = t == "FB out (deep)"
        outs += 1
        if outs < 3:
            z = _zone(b, rng)
            of = _air_fielder(b, z, d)
            arm = d.arm.get(of, 0)
            if r3:
                if deep:
                    runs += 1
                    self.st["SF"] += 1
                    r3 = None
                else:
                    f = rng.randint(1, 20)
                    if f == 1:
                        outs += 1
                        r3 = None
                    elif f + r3.running - arm >= TAG3:
                        runs += 1
                        self.st["SF"] += 1
                        r3 = None
            if r2 and not r3 and outs < 3:
                f = rng.randint(1, 20)
                self.st["T2_" + of] += 1
                if f == 1:
                    outs += 1
                    r2 = None
                elif f + r2.running - arm + FIELD2[of] + (DEPTH2 if deep else -DEPTH2) >= TAG2:
                    r3, r2 = r2, None
                    self.st["T2adv_" + of] += 1
        bases = [r1, r2, r3]
'''


SIMPLE_FLY = NEW_FLY.replace(
    "elif f + r2.running - arm + FIELD2[of] + (DEPTH2 if deep else -DEPTH2) >= TAG2:",
    "elif f + r2.running - arm >= TAG3:").replace(
    "            if r2 and not r3 and outs < 3:",
    "            if r2 and not r3 and outs < 3 and of != 'LF':")


# Zone targets for 2nd to 3rd (the five spray zones printed on the card); None = he holds.
ZONE2 = {"LF": None, "LC": 17, "CF": 12, "RC": 11, "RF": 10}
ZONE_FLY = SIMPLE_FLY.replace(
    "            if r2 and not r3 and outs < 3 and of != 'LF':",
    "            fz = (['LF', 'LC', 'CF', 'RC', 'RF'] if b.bats != 'L' else ['RF', 'RC', 'CF', 'LC', 'LF'])[z]\n"
    "            if r2 and not r3 and outs < 3:\n"
    "                self.st['T2_' + of] += 1\n"
    "            if r2 and not r3 and outs < 3 and ZONE2[fz] is not None:").replace(
    '                self.st["T2_" + of] += 1\n', '').replace(
    "elif f + r2.running - arm >= TAG3:", "elif f + r2.running - arm >= ZONE2[fz]:")


# Close-play version: one roll; at/above target he makes it, 1-4 below is a close play the
# manager may send on (second roll: d20 + RUN - ARM >= CLOSE2), lower he holds. No natural-1 rule.
S3 = 13
ZONEC = {"LF": None, "LC": 20, "CF": 15, "RC": 14, "RF": 13}
CLOSE2 = 6
# Break-even success rates for sending (run expectancy): from 3rd by outs, from 2nd by outs.
BE3 = {0: 0.73, 1: 0.40}
BE2 = {0: 0.68, 1: 0.84}


def p_close(mod):
    return sum(1 for g in range(1, 21) if g + mod >= CLOSE2) / 20


CLOSE_FLY = '''
    elif t in ("FB out (deep)", "FB out (shallow)"):
        deep = t == "FB out (deep)"
        before = outs
        outs += 1
        if outs < 3:
            z = _zone(b, rng)
            of = _air_fielder(b, z, d)
            arm = d.arm.get(of, 0)
            fz = (['LF', 'LC', 'CF', 'RC', 'RF'] if b.bats != 'L' else ['RF', 'RC', 'CF', 'LC', 'LF'])[z]
            if r3:
                if deep:
                    runs += 1
                    self.st["SF"] += 1
                    r3 = None
                else:
                    m = r3.running - arm
                    f = rng.randint(1, 20)
                    if f + m >= S3:
                        runs += 1; self.st["SF"] += 1; r3 = None
                    elif f + m >= S3 - 4 and p_close(m) >= BE3[before]:
                        self.st["C3_send"] += 1
                        g = rng.randint(1, 20)
                        if g + m >= CLOSE2:
                            runs += 1; self.st["SF"] += 1; r3 = None
                        else:
                            outs += 1; r3 = None; self.st["C3_out"] += 1
            if r2 and not r3 and outs < 3:
                self.st["T2_" + of] += 1
                target = ZONEC[fz]
                if target is not None:
                    m = r2.running - arm
                    f = rng.randint(1, 20)
                    if f + m >= target:
                        r3, r2 = r2, None; self.st["T2adv_" + of] += 1
                    elif f + m >= target - 4 and p_close(m) >= BE2[before]:
                        g = rng.randint(1, 20)
                        if g + m >= CLOSE2:
                            r3, r2 = r2, None; self.st["T2adv_" + of] += 1
                        else:
                            outs += 1; r2 = None
        bases = [r1, r2, r3]
'''


def _patched(new_rules):
    src = textwrap.dedent(inspect.getsource(Sim.half_inning))
    hooks = (("    while outs < 3:\n", "    while outs < 3:\n        self._check(bases, outs, runs)\n"),
             ("        ev = self.pa(b, bases)\n",
              "        ev = self.pa(b, bases)\n        self._pend = (list(bases), outs, runs, ev['type'])\n"),
             ('    self.st["R"] += runs\n', '    self._check(bases, outs, runs)\n    self.st["R"] += runs\n'))
    for a, b in hooks:
        assert a in src, a
        src = src.replace(a, b, 1)
    if new_rules:
        body = {"simple": SIMPLE_FLY, "zones": ZONE_FLY, "close": CLOSE_FLY}.get(new_rules, NEW_FLY)
        start = src.index('        elif t == "FB out (deep)":')
        end = src.index('        elif t == "GB out":')
        src = src[:start] + textwrap.indent(textwrap.dedent(body).strip("\n"), "        ") + "\n" + src[end:]
    ns = {}
    env = dict(vars(game), TAG3=TAG3, TAG2=TAG2, FIELD2=FIELD2, DEPTH2=DEPTH2, ZONE2=ZONE2,
               S3=S3, ZONEC=ZONEC, CLOSE2=CLOSE2, BE3=BE3, BE2=BE2, p_close=p_close)
    exec(src, env, ns)
    return ns["half_inning"]


class TagSim(Sim):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._pend = None
        self.t = Counter()

    def _check(self, bases, outs, runs):
        p, self._pend = self._pend, None
        if not p:
            return
        before, outs0, runs0, typ = p
        r1, r2, r3 = before
        if r3 and outs0 < 2:
            self.t["r3_opp"] += 1
            self.t["r3_scored"] += runs > runs0
        if typ not in ("FB out (deep)", "FB out (shallow)") or outs0 >= 2:
            return
        extra_out = outs - outs0 >= 2
        if r3:
            self.t["F3"] += 1
            if runs > runs0:
                self.t["F3_score"] += 1
            elif extra_out:
                self.t["F3_out"] += 1
        elif r2:
            key = "F2_0out" if outs0 == 0 else "F2_1out"
            self.t[key] += 1
            if bases[2] is r2:
                self.t[key + "_adv"] += 1
            elif extra_out and r2 not in bases:
                self.t[key + "_out"] += 1


def run(new_rules, innings=40000, seeds=(3, 5, 11, 21, 33)):
    league, _, _ = fixtures.load(2026)
    B = build_baseline(league)
    br = league.baserunning
    attempt = (br["SB2"] + br["CS2"] + br["SB3"] + br["CS3"]) / br["SBO"]
    cls = type("S", (TagSim,), {"half_inning": _patched(new_rules)})
    lineup = [Batter(f"a{i}", B.hitter_chart, C.BASE_ONBASE, bats="R" if i % 5 < 3 else "L") for i in range(9)]
    p = Pitcher("avg", B.pitcher_chart, C.BASE_CONTROL)
    t, st = Counter(), Counter()
    for sd in seeds:
        s = cls(lineup, p, Defense(), seed=sd, policy={"attempt_rate": attempt})
        st.update(s.run(innings // len(seeds)))
        t.update(s.t)
    return t, st, br


def report(name, t, st, br):
    print(f"\n{name}")
    print(f"  Runner on 3rd, caught outfield fly: scores {t['F3_score'] / t['F3']:.0%}, thrown out {t['F3_out'] / t['F3']:.0%}"
          f"   (real: about 78%, under 3%)")
    for k, label in (("F2_0out", "0 outs"), ("F2_1out", "1 out")):
        print(f"  Runner on 2nd, 3rd open, {label}: takes 3rd {t[k + '_adv'] / t[k]:.0%}, thrown out {t[k + '_out'] / t[k]:.1%}"
              + ("   (real, 0 outs: LF 12% / CF 47% / RF 55%, about 2% out)" if k == "F2_0out" else ""))
    if st["T2_CF"]:
        print("    by field: " + "  ".join(f"{of} {st['T2adv_' + of] / st['T2_' + of]:.0%}" if st["T2_" + of] else f"{of} 0% (holds)"
                                        for of in ("LF", "CF", "RF")))
    print(f"  Runner on 3rd, <2 outs, scores during the PA: {t['r3_scored'] / t['r3_opp']:.1%}   (real 50.7%, which also counts wild pitches etc.)")
    print(f"  Sac flies per PA {st['SF'] / st['PA']:.4f} (real {1298 / 183849:.4f});  runs per game {st['R'] / (st['innings'] / 9):.2f} (real {br['R_per_G']:.2f})")


if __name__ == "__main__":
    report("CURRENT RULES (deep fly from 3rd scores; shallow: >= 4; from 2nd on deep flies only: >= 6)", *run(False))
    report(f"SIMPLE (3rd: shallow fly >= {TAG3}, else holds; 2nd: same roll, except he holds on flies to LF)", *run("simple"))
    report("CLOSE PLAYS (3rd: shallow 13+; 2nd: RF 13+, RC 14+, CF 15+, LC 20+, LF holds; 1-4 short = close play, send = second roll 6+, no natural 1)", *run("close"))
    report("ZONES (3rd: shallow fly >= 10, else holds; 2nd by spray zone: RF 10+, RC 11+, CF 12+, LC 17+, LF holds)", *run("zones"))
    report(f"DETAILED (3rd: shallow fly >= {TAG3}, else holds; 2nd: >= {TAG2}, LF {FIELD2["LF"]:+d}, CF {FIELD2["CF"]:+d}, RF {FIELD2["RF"]:+d}, deep +{DEPTH2} / shallow -{DEPTH2}, else holds)", *run(True))
