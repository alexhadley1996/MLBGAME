"""Inning-by-inning simulator: plate appearances plus every baserunning rule.

Used to calibrate the baserunning targets so league-average players reproduce
real league rates, and later to sim games and seasons.
"""
import random
from dataclasses import dataclass, field
from collections import Counter
from . import config as C
from .chart import STARS, FLY_OUTS, apply_mods

AIR = {"R": C.FIELDER_RHB["AIR"], "L": C.FIELDER_LHB["AIR"]}
GB = {"R": C.FIELDER_RHB["GB"], "L": C.FIELDER_LHB["GB"]}


@dataclass
class Batter:
    name: str
    chart: dict
    onbase: int
    mods: dict = field(default_factory=dict)     # tiers acting on the pitcher's chart
    bats: str = "R"
    spray: list = None                          # [(zone, lo, hi)] d20
    steal: int = 0
    running: int = 0
    green_light: bool = False
    attempt_rate: float = None                  # steal attempts per opportunity (sim policy)


@dataclass
class Pitcher:
    name: str
    chart: dict
    control: int
    mods: dict = field(default_factory=dict)     # tiers acting on the hitter's chart
    hold: int = 0


@dataclass
class Defense:
    range: dict = field(default_factory=dict)    # pos -> Range
    arm: dict = field(default_factory=dict)      # OF pos -> ARM
    turn: dict = field(default_factory=dict)     # 2B/SS -> TURN
    framing: int = 0
    run_game: int = 0

    def r(self, pos):
        return self.range.get(pos, 0)


DEFAULT_SPRAY = [("Pull line", 1, 3), ("Pull side", 4, 8), ("Middle", 9, 15),
                 ("Oppo side", 16, 18), ("Oppo line", 19, 20)]


def _read(chart, r):
    lo = 1
    for k, n in chart.items():
        if r < lo + n:
            return k
        lo += n


def _zone(b, rng):
    roll = rng.randint(1, 20)
    for i, (_, lo, hi) in enumerate(b.spray or DEFAULT_SPRAY):
        if lo <= roll <= hi:
            return i
    return 2


FIELD_BY_ZONE = {"R": ["LF", "LC", "CF", "RC", "RF"], "L": ["RF", "RC", "CF", "LC", "LF"]}


def _field(b, z):
    """The printed spray zone (LF, LC, CF, RC, RF) for zone index z."""
    return FIELD_BY_ZONE["L" if b.bats == "L" else "R"][z]


def throw_odds(arm_minus_running, safe_on, out_on):
    """(safe, held, out) chances for a throw: d20 + ARM - RUNNING; safe at or under
    safe_on, out at or over out_on, held up in between. No natural 1 or 20."""
    safe = sum(1 for g in range(1, 21) if g + arm_minus_running <= safe_on) / 20
    out = sum(1 for g in range(1, 21) if g + arm_minus_running >= out_on) / 20
    return safe, 1 - safe - out, out


def _air_fielder(b, z, d):
    f = AIR["L" if b.bats == "L" else "R"][z]
    if isinstance(f, tuple):                      # gap: the better Range makes the play
        return max(f, key=d.r)
    return f


def _success(mod, target):
    """P(d20 + mod >= target), natural 1 always fails (steals)."""
    return sum(1 for f in range(2, 21) if f + mod >= target) / 20


class Sim:
    def __init__(self, lineup, pitcher, defense, seed=1, policy=None):
        self.lineup, self.p, self.d = lineup, pitcher, defense
        self.rng = random.Random(seed)
        self.st = Counter()
        self.lg_attempt = (policy or {}).get("attempt_rate", 0.06)
        self.steal3_rate = (policy or {}).get("steal3_rate", 0.10)
        # When the simulated defense plays the infield in: "never" (league runs) or
        # "always" when allowed (to measure what it does).
        self.infield_in = (policy or {}).get("infield_in", "never")
        # "manager": choices made by run value; "auto": no choices, runners always try.
        self.mode = (policy or {}).get("mode", "manager")
        self.ix = 0
        self.steal_events = []       # (runner, base tried, safe?) for box scores

    # ---------------------------------------------------------------- PA ---
    def pa(self, b, bases=None):
        rng, p, d = self.rng, self.p, self.d
        adv = rng.randint(1, 20)
        self.got_away = False
        if (C.BALL_GETS_AWAY and adv == 20 and bases and any(bases)
                and rng.randint(1, 20) + d.run_game <= C.BALL_GETS_AWAY_TARGET):
            self.got_away = True
        hitter_side = adv + p.control <= b.onbase
        if hitter_side:
            chart, other, mods = b.chart, p.chart, p.mods
        else:
            chart, other, mods = p.chart, b.chart, b.mods
        _, _, cut, read = apply_mods(chart, mods)
        r = rng.randint(1, 100)
        k = _read(other, rng.randint(1, 100)) if r in cut else _read(read, r)
        ev = {"type": k}
        if k == "3-2":
            ev["type"] = "SO" if rng.randint(1, 20) + d.framing >= C.FRAMING_TARGET else "BB"
        elif k in STARS:
            z = _zone(b, rng)
            pos = GB["L" if b.bats == "L" else "R"][z] if k == "GB*" else _air_fielder(b, z, d)
            f = rng.randint(1, 20)
            if f == 1:                          # the hit, plus an error: everyone takes an extra base
                ev = {"type": C.STAR_HIT_TYPE[k], "zone": z, "error": True}
                self.st["STAR_E"] += 1
            elif f + d.r(pos) >= C.STAR_OUT_TARGET:
                ev = {"type": {"GB*": "GB out", "LD*": "LD out", "FB*": "FB out (deep)"}[k], "zone": z}
            else:
                ev = {"type": C.STAR_HIT_TYPE[k], "zone": z}
        return ev

    # ------------------------------------------------------------ steals ---
    def try_steals(self, bases, outs):
        rng, d, p = self.rng, self.d, self.p
        r1, r2, r3 = bases
        dice = self.mode == "auto"
        if r1 and not r2:
            rate = r1.attempt_rate if r1.attempt_rate is not None else self.lg_attempt
            if dice:
                rate = C.DICE_STEALS["green_2nd" if r1.green_light else "other_2nd"] / 100
            self.st["SBO2"] += 1
            if rng.random() < rate:
                f = rng.randint(1, 20)
                safe = f != 1 and f + r1.steal - d.run_game - p.hold >= C.STEAL_TARGET
                self.st["SB2" if safe else "CS2"] += 1
                self.steal_events.append((r1, 2, safe))
                if safe:
                    return [None, r1, r3], outs
                return [None, None, r3], outs + 1
        if r2 and not r3 and r2.green_light:
            rate = (r2.attempt_rate or self.lg_attempt) * self.steal3_rate
            if dice:
                rate = C.DICE_STEALS["green_3rd"] / 100
            if rng.random() < rate:
                f = rng.randint(1, 20)
                safe = f != 1 and f + r2.steal - d.run_game - p.hold >= C.STEAL_TARGET
                self.st["SB3" if safe else "CS3"] += 1
                self.steal_events.append((r2, 3, safe))
                if safe:
                    return [r1, None, r2], outs
                return [r1, None, None], outs + 1
        return bases, outs

    # -------------------------------------------------------- extra base ---
    def _throw(self, runner, arm, safe_on, out_on, break_even, rng):
        """The manager decides whether his runner tries; then the fielder throws.
        Returns 'stay' (didn't try), 'safe', 'held' or 'out'."""
        m = arm - runner.running
        safe, _, out = throw_odds(m, safe_on, out_on)
        if safe == 0 or (self.mode == "manager" and out > 0 and safe / (safe + out) < break_even):
            return "stay"
        t = rng.randint(1, 20) + m
        return "safe" if t <= safe_on else "out" if t >= out_on else "held"

    def _tag(self, runner, rule, arm, key, rng):
        """'safe', 'out' or 'hold' for a tag-up (held up counts as 'hold')."""
        if rule == "hold":
            return "hold"
        if rule == "safe":
            return "safe"
        safe_on, out_on = rule
        if self.mode == "auto" and key[0] == "third":
            if key[1] == 1:                  # one out: only where the table says Safe
                return "hold"
            safe_on += C.DICE_TAGS["third_safe"]
            out_on += C.DICE_TAGS["third_out"]
        res = self._throw(runner, arm, safe_on, out_on, C.SEND_BREAK_EVEN[key], rng)
        if res != "stay" and key[0] == "home":
            self.st["TAG_HOME_SENT"] += 1
        return {"stay": "hold", "held": "hold"}.get(res, res)

    def extra_base(self, runner, play, fz, outs, arm, rng):
        """An extra-base try on a hit: 'stay', 'safe', 'held' or 'out'."""
        rule = C.HIT_THROWS[play]
        safe_on, out_on = rule["safe"][fz], rule["out"]
        if outs == 2 and play != "1st_to_3rd_on_1B":
            safe_on += C.TWO_OUTS_HOME["safe"]
            out_on += C.TWO_OUTS_HOME["out"]
        if self.mode == "auto":
            dh = C.DICE_HITS
            out_on += dh["out"]
            if outs == 0 and play != "1st_to_3rd_on_1B":
                safe_on += dh["home_nobody_out"]
            if outs == 2 and play == "1st_to_3rd_on_1B":
                safe_on += dh["third_two_outs"]
        res = self._throw(runner, arm, safe_on, out_on, C.SEND_BY_PLAY[play][outs], rng)
        key = {"1st_to_3rd_on_1B": "1stS", "2nd_to_home_on_1B": "2ndS", "1st_to_home_on_2B": "1stD"}[play]
        for tag in ("", f"_o{outs}", f"_z{fz}"):
            self.st[key + tag] += 1
            self.st[f"{key}_{res}{tag}"] += 1
        return res

    def grounder(self, runner, base, pos, outs, rng, infield_in=False):
        """A runner who isn't forced, on a ground-ball out: 'stay', 'safe', 'held' or 'out'.
        base 'second' = going to third, 'third' = going home. The manager takes whichever
        choice is worth the most runs (2021-24 run expectancy); a runner on third may
        read the grounder or go on contact."""
        rule = (C.GB_SECOND if base == "second" else C.GB_THIRD)[pos]
        key = "GB2" if base == "second" else "GB3"
        if infield_in and base == "third":
            rule = (rule[0] + C.INFIELD_IN["safe"], rule[1] + C.INFIELD_IN["out"])
            key = "GB3IN"
        if rule == "safe":
            res = "safe"
        else:
            after = outs + 1
            if base == "third":
                v_hold, v_safe, v_out = C.re24("__3", after), 1 + C.re24("___", after), C.re24("1__", after)
                cp = C.CONTACT_PLAY
                choices = [("read", rule[0], rule[1]), ("contact", rule[0] + cp["safe"], rule[1] + cp["out"])]
            else:
                v_hold, v_safe, v_out = C.re24("_2_", after), C.re24("__3", after), C.re24("1__", after)
                choices = [("read", rule[0], rule[1])]
            m = self.d.r(pos) - runner.running
            best, best_v = None, v_hold
            if self.mode == "auto":   # read it with nobody out, go on contact with one out
                choices = [choices[min(outs, len(choices) - 1)]]
                best_v = -1
            for name, safe_on, out_on in choices:
                ps, ph, po = throw_odds(m, safe_on, out_on)
                v = ps * v_safe + ph * v_hold + po * v_out
                if v > best_v + 1e-9:
                    best, best_v = (name, safe_on, out_on), v
            if best is None:
                res = "stay"
            else:
                self.st[f"{key}_{best[0]}_o{outs}"] += 1
                t = rng.randint(1, 20) + m
                res = "safe" if t <= best[1] else "out" if t >= best[2] else "held"
        for tag in ("", f"_o{outs}", f"_{pos}", f"_{pos}_o{outs}"):
            self.st[key + tag] += 1
            self.st[f"{key}_{res}{tag}"] += 1
        return res

    def half_inning(self):
        bases, outs, runs = [None, None, None], 0, 0
        mark = None                  # runs when a runner first stood on 3rd, 1st empty, < 2 outs
        while outs < 3:
            bases, outs = self.try_steals(bases, outs)
            if outs >= 3:
                break
            b = self.lineup[self.ix % len(self.lineup)]
            self.ix += 1
            can_play_in = bool(bases[2]) and not bases[0] and outs < 2
            if can_play_in and mark is None:
                mark = runs
            ifin = can_play_in and self.infield_in == "always"
            bases, outs, scored = self.play(b, bases, outs, ifin)
            runs += len(scored)
        self.st["R"] += runs
        if mark is not None:         # from runner on 3rd, 1st empty, < 2 outs: rest of the inning
            self.st["R3_INN"] += 1
            self.st["R3_RUNS"] += runs - mark
            self.st["R3_SCORED"] += runs > mark
        self.st["innings"] += 1
        return runs

    def play(self, b, bases, outs, ifin=False):
        """One plate appearance and everything that follows from it.

        Returns (bases, outs, scored), where scored lists the runners who crossed
        the plate, in order. self.last describes the play for box scores:
        type, plus wild_pitch (runs that scored on it), gdp, sf and error flags."""
        rng, d = self.rng, self.d
        scored = []
        ev = self.pa(b, bases)
        self.last = last = {"wild_pitch": 0}
        if self.got_away:
            self.st["GOT_AWAY"] += 1
            if bases[2]:
                scored.append(bases[2])
                last["wild_pitch"] = 1
            bases = [None, bases[0], bases[1]]
        t = ev["type"]
        self.st["PA"] += 1
        if ifin and t in ("GB out", "LD out"):
            self.st["IFIN_GBO"] += 1
            if rng.randint(1, 20) <= C.INFIELD_IN["single_on"]:
                self.st["IFIN_THROUGH"] += 1
                t = "1B"                      # through the drawn-in infield
        last["type"], last["error"] = t, bool(ev.get("error"))
        r1, r2, r3 = bases
        if t in ("BB", "HBP", "E"):
            if t == "E":
                self.st["ROE"] += 1
                if r3:
                    scored.append(r3)
                bases = [b, r1, r2]
            else:
                if r1 and r2 and r3:
                    scored.append(r3)
                nb3 = r3 if not (r1 and r2) else r2
                nb2 = r2 if not r1 else r1
                bases = [b, nb2, nb3 if (r1 and r2) else r3]
        elif t == "SO":
            outs += 1
        elif t == "HR":
            scored += [x for x in (r3, r2, r1) if x] + [b]
            bases = [None, None, None]
        elif t == "3B":
            scored += [x for x in (r3, r2, r1) if x]
            bases = [None, None, b]
        elif t == "2B" and ev.get("error"):          # double + error: batter to third, all score
            scored += [x for x in (r3, r2, r1) if x]
            bases = [None, None, b]
        elif t == "1B" and ev.get("error"):          # single + error: batter to second, runners +2
            scored += [x for x in (r3, r2) if x]
            bases = [None, b, r1]
        elif t == "2B":
            scored += [x for x in (r3, r2) if x]
            new3 = None
            if r1:
                z = ev.get("zone", _zone(b, rng))
                of = _air_fielder(b, z, d)
                res = self.extra_base(r1, "1st_to_home_on_2B", _field(b, z), outs, d.arm.get(of, 0), rng)
                if res == "safe":
                    scored.append(r1)
                elif res == "out":
                    outs += 1
                else:
                    new3 = r1
            bases = [None, b, new3]
        elif t == "1B":
            z = ev.get("zone", _zone(b, rng))
            of = _air_fielder(b, z, d)
            arm, fz = d.arm.get(of, 0), _field(b, z)
            if r3:
                scored.append(r3)
            new3 = None
            if r2:
                res = self.extra_base(r2, "2nd_to_home_on_1B", fz, outs, arm, rng)
                if res == "safe":
                    scored.append(r2)
                elif res == "out":
                    outs += 1
                else:
                    new3 = r2
            new2 = None
            if r1:
                if new3 is None and outs < 3:
                    res = self.extra_base(r1, "1st_to_3rd_on_1B", fz, outs, arm, rng)
                    if res == "safe":
                        new3 = r1
                    elif res == "out":
                        outs += 1
                    else:
                        new2 = r1
                else:
                    new2 = r1
            bases = [b, new2, new3]
        elif t in FLY_OUTS:
            depth = FLY_OUTS[t]
            before = outs
            outs += 1
            if outs < 3 and (r3 or r2):
                z = ev.get("zone", _zone(b, rng))
                of = _air_fielder(b, z, d)
                arm = d.arm.get(of, 0)
                fz = _field(b, z)
                self._r3_went = False
                if r3:
                    self.st["FLY3"] += 1
                    res = self._tag(r3, C.TAG_HOME[depth], arm, ("home", before), rng)
                    self._r3_went = res != "hold"
                    if res == "safe":
                        scored.append(r3)
                        last["sf"] = True
                        self.st["SF"] += 1
                        r3 = None
                    elif res == "out":
                        outs += 1
                        self.st["TAG_HOME_OUT"] += 1
                        r3 = None
                elif r2:
                    self.st[f"FLY2_{before}_{of}"] += 1
                    res = self._tag(r2, C.TAG_THIRD[depth][fz], arm, ("third", before), rng)
                    if res == "safe":
                        r3, r2 = r2, None
                        self.st[f"FLY2ADV_{before}_{of}"] += 1
                    elif res == "out":
                        outs += 1
                        r2 = None
                        self.st[f"FLY2OUT_{before}_{of}"] += 1
                if r2 and not r3 and outs < 3 and self._r3_went:
                    res = self._tag(r2, C.TAG_THIRD[depth][fz], arm, ("third", before), rng)
                    if res == "safe":
                        r3, r2 = r2, None
                    elif res == "out":
                        outs += 1
                        r2 = None
            bases = [r1, r2, r3]
        elif t == "GB out":
            if r1 and outs < 2:
                turn = (d.turn.get("2B", 0) + d.turn.get("SS", 0)) / 2
                f = rng.randint(1, 20)
                dp = f != 1 and f + turn - b.running >= C.TARGETS["double_play"]
                if dp:
                    self.st["GDP"] += 1
                    last["gdp"] = True
                    outs += 2
                    if outs < 3 and r3:
                        scored.append(r3)
                    bases = [None, None, r2] if outs < 3 else [None] * 3
                else:
                    outs += 1
                    if outs < 3 and r3:
                        scored.append(r3)
                    if rng.randint(1, 20) <= C.GB_FORCE_AT_SECOND:   # forceout at second
                        bases = [b, None, r2]
                    else:                            # out at first, runners move up
                        bases = [None, r1, r2]
            else:
                outs += 1
                if outs < 3 and (r2 or r3):
                    z = ev.get("zone", _zone(b, rng))
                    pos = GB["L" if b.bats == "L" else "R"][z]
                    before, batter_on = outs - 1, False
                    if r3:
                        res = self.grounder(r3, "third", pos, before, rng, ifin)
                        if res == "safe":
                            scored.append(r3)
                            r3 = None
                        elif res == "out":           # fielder's choice at home
                            r3, batter_on = None, True
                            if r2:                   # the throw went home
                                r3, r2 = r2, None
                    if r2 and not r3 and not batter_on:
                        res = self.grounder(r2, "second", pos, before, rng)
                        if res == "safe":
                            r3, r2 = r2, None
                        elif res == "out":           # fielder's choice at third
                            r2, batter_on = None, True
                    bases = [b if batter_on else None, r2, r3]
                else:
                    bases = [r1, r2, r3]
        else:                                         # LD out, PU out
            outs += 1
        return bases, outs, scored

    def run(self, innings):
        for _ in range(innings):
            self.half_inning()
        return self.st


def report(st, team_pa=None):
    g = st["innings"] / 9
    pa = st["PA"]
    out = {
        "R/G": st["R"] / g,
        "SB%2": st["SB2"] / max(1, st["SB2"] + st["CS2"]),
        "SB%3": st["SB3"] / max(1, st["SB3"] + st["CS3"]),
        "1st->3rd on 1B": st["1stS_safe"] / max(1, st["1stS"]),
        "2nd->home on 1B": st["2ndS_safe"] / max(1, st["2ndS"]),
        "1st->home on 2B": st["1stD_safe"] / max(1, st["1stD"]),
        "GDP/PA": st["GDP"] / pa,
        "ROE/PA": st["ROE"] / pa,
        "SF/PA": st["SF"] / pa,
        "PA/G": pa / g,
    }
    return out
