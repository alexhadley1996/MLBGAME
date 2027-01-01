"""Exact matchup math, a dice-level simulator, and the log5 yardstick.

`hit_mods` are the hitter's tiers acting on the PITCHER's chart
({"SO": Approach, "HR": Power}); `pit_mods` are the pitcher's tiers acting on
the HITTER's chart ({"BB": Command, "HR": Groundball/Flyball}).
"""
import random
from collections import Counter
from . import config as C
from .chart import STARS, OUTS, apply_mods


def p_hitter(onbase, control):
    """Chance the hitter wins the advantage roll (pitcher wins if d20 + Control > On-Base)."""
    return min(max((onbase - control) / C.ADVANTAGE_DIE, 0.0), 1.0)


def star_probs(def_range=0):
    """(hit, of which hit-plus-error, out) for a star play vs a fielder with this Range.

    Natural 1 is always a hit plus an error (extra base); 11+ is an out.
    """
    out = sum(1 for f in range(2, 21) if f + def_range >= C.STAR_OUT_TARGET)
    return (20 - out) / 20, 1 / 20, out / 20


def framing_k_share(framing=0):
    """Share of 3-2 results that become strikeouts with this catcher."""
    return sum(1 for f in range(1, 21) if f + framing >= C.FRAMING_TARGET) / 20


def resolve(chart, def_range=0, framing=0):
    """Outcome distribution from one chart's counts."""
    hit_p, err_p, out_p = star_probs(def_range)
    k_share = framing_k_share(framing)
    res = Counter()
    for k, n in chart.items():
        p = n / 100.0
        if not p:
            continue
        if k in STARS:
            res[C.STAR_HIT_TYPE[k]] += p * hit_p        # includes hit-plus-error
            res["OUT"] += p * out_p
        elif k == "E":
            res["ROE"] += p
        elif k == "3-2":
            res["SO"] += p * k_share
            res["BB"] += p * (1 - k_share)
        elif k in OUTS:
            res["OUT"] += p
        else:
            res[k] += p
    return res


def expected(hit_chart, pit_chart, onbase, control, hit_mods=None, pit_mods=None,
             def_range=0):
    """Exact per-PA outcome distribution for one batter vs one pitcher."""
    P = p_hitter(onbase, control)
    h_eff, h_cut, _, _ = apply_mods(hit_chart, pit_mods)
    p_eff, p_cut, _, _ = apply_mods(pit_chart, hit_mods)
    h_raw, p_raw = resolve(hit_chart, def_range), resolve(pit_chart, def_range)
    h_side, p_side = resolve(h_eff, def_range), resolve(p_eff, def_range)
    res = Counter()
    for k in set(h_raw) | set(p_raw) | set(h_side) | set(p_side):
        res[k] = (P * (h_side[k] + h_cut * p_raw[k])
                  + (1 - P) * (p_side[k] + p_cut * h_raw[k]))
    return res


def stats(dist, weights=None):
    """Slash line etc. from an outcome distribution (SF/SH ignored; ROE = out)."""
    pa = sum(dist.values())
    d = {k: v / pa for k, v in dist.items()}
    h = d.get("1B", 0) + d.get("2B", 0) + d.get("3B", 0) + d.get("HR", 0)
    ab = max(1 - d.get("BB", 0) - d.get("HBP", 0), 1e-9)     # all walks: no at-bats, AVG and SLG 0
    tb = d.get("1B", 0) + 2 * d.get("2B", 0) + 3 * d.get("3B", 0) + 4 * d.get("HR", 0)
    s = {"AVG": h / ab, "OBP": h + d.get("BB", 0) + d.get("HBP", 0), "SLG": tb / ab,
         "K%": d.get("SO", 0), "BB%": d.get("BB", 0), "HR/650": d.get("HR", 0) * 650,
         "ROE%": d.get("ROE", 0)}
    if weights:
        s["wOBA"] = (weights["wBB"] * d.get("BB", 0) + weights["wHBP"] * d.get("HBP", 0)
                     + weights["w1B"] * d.get("1B", 0) + weights["w2B"] * d.get("2B", 0)
                     + weights["w3B"] * d.get("3B", 0) + weights["wHR"] * d.get("HR", 0))
    return s


def rates_to_dist(rates):
    """Turn per-PA real rates (SO/BB/HBP/1B/2B/3B/HR/OUT) into a dist for stats()."""
    return Counter({k: v for k, v in rates.items()})


def log5(bat, pit, lg):
    """Odds-ratio matchup expectation over the base outcomes (normalized)."""
    keys = ["SO", "BB", "HBP", "1B", "2B", "3B", "HR", "OUT"]
    raw = {k: bat[k] * pit[k] / lg[k] for k in keys if lg[k] > 0}
    t = sum(raw.values())
    return Counter({k: v / t for k, v in raw.items()})


def simulate(hit_chart, pit_chart, onbase, control, hit_mods=None, pit_mods=None,
             def_range=0, n=10000, seed=1):
    """Roll the actual dice n times. Returns (outcome Counter, rolls-used Counter)."""
    rng = random.Random(seed)
    _, _, h_cutnums, h_read = apply_mods(hit_chart, pit_mods)
    _, _, p_cutnums, p_read = apply_mods(pit_chart, hit_mods)
    res, rolls = Counter(), Counter()

    def read(chart, r):
        lo = 1
        for k, n_ in chart.items():
            if r < lo + n_:
                return k
            lo += n_

    for _ in range(n):
        used = 2
        hitter_side = rng.randint(1, 20) + control <= onbase
        if hitter_side:
            read_chart, other, cutnums = h_read, pit_chart, h_cutnums
        else:
            read_chart, other, cutnums = p_read, hit_chart, p_cutnums
        r = rng.randint(1, 100)
        if r in cutnums:
            used += 1
            k = read(other, rng.randint(1, 100))
        else:
            k = read(read_chart, r)
        if k == "3-2":
            used += 1
            k = "SO" if rng.randint(1, 20) >= C.FRAMING_TARGET else "BB"
        if k in STARS:
            used += 1
            f = rng.randint(1, 20)
            if f != 1 and f + def_range >= C.STAR_OUT_TARGET:
                k = "OUT"
            else:
                k = C.STAR_HIT_TYPE[k]          # natural 1: the hit, plus an error
        elif k == "E":
            k = "ROE"
        elif k in OUTS:
            k = "OUT"
        res[k] += 1
        rolls[used] += 1
    return res, rolls
