"""Chart categories, layouts, rounding and the shrink/stretch mechanic."""
import math
from collections import OrderedDict

OUTS = ["GB out", "FB out (shallow)", "FB out (medium)", "FB out (deep)", "LD out", "PU out"]
FLY_OUTS = {"FB out (shallow)": "shallow", "FB out (medium)": "medium", "FB out (deep)": "deep"}
# Outs that follow BB / SO, in order. Popouts come first: like a strikeout, a
# popout moves no runner and needs no real play, so a stretched SO or BB range
# eats popouts before anything that affects defense or baserunning.
FRONT_OUTS = ["PU out", "LD out", "FB out (shallow)", "GB out"]
STARS = ["GB*", "LD*", "FB*"]
HITS = ["1B", "2B", "3B", "HR"]

# Each card leads with the range its opponent's walk/strikeout tier changes,
# followed by outs (so a stretch eats outs), and ends with medium and deep fly
# balls and then HR (so a home-run stretch turns deep flies into homers).
HITTER_LAYOUT = (["BB"] + FRONT_OUTS + ["E", "SO", "HBP"] + STARS
                 + ["1B", "2B", "3B", "FB out (medium)", "FB out (deep)", "HR"])
PITCHER_LAYOUT = (["SO"] + FRONT_OUTS + ["BB", "3-2", "HBP"] + STARS
                  + ["1B", "2B", "3B", "FB out (medium)", "FB out (deep)", "HR"])

FULL_COUNT = "3-2"   # pitcher charts: d20 + catcher FRAMING, 11+ = SO, else BB

# Which ranges an opponent's tiers act on, and where the range sits on the card.
FRONT_KEYS = ("SO", "BB")     # first on the card; the top of the range is cut
BACK_KEYS = ("HR",)           # last on the card; the bottom of the range is cut


def add_full_count(chart, share):
    """Carve equal slots from SO and BB into a 3-2 range (pitcher charts)."""
    c = OrderedDict(chart)
    if "3-2" not in c or c.get("BB", 0) < 1:
        return c
    n = max(1, round(share * c["BB"]))
    n = min(n, c["BB"], c["SO"])
    c["SO"] -= n
    c["BB"] -= n
    c["3-2"] += 2 * n
    return c


def round_to_slots(rates, layout, slots=100):
    """Largest-remainder rounding so the chart is exactly `slots` whole numbers."""
    raw = {k: max(0.0, rates.get(k, 0.0)) * slots for k in layout}
    total = sum(raw.values()) or 1.0
    raw = {k: v * slots / total for k, v in raw.items()}
    out = {k: int(v) for k, v in raw.items()}
    left = slots - sum(out.values())
    for k in sorted(layout, key=lambda k: raw[k] - out[k], reverse=True)[:left]:
        out[k] += 1
    return OrderedDict((k, out[k]) for k in layout)


def positions(chart):
    """{result: (lo, hi)} on the d100 (empty results omitted)."""
    pos, lo = {}, 1
    for k, n in chart.items():
        if n:
            pos[k] = (lo, lo + n - 1)
        lo += n
    return pos


def ranges(chart):
    """[(label, result, count, lo, hi)] using d100 numbering where 100 shows as 00."""
    rows = []
    for k, (lo, hi) in positions(chart).items():
        label = _num(lo) if lo == hi else f"{_num(lo)}-{_num(hi)}"
        rows.append((label, k, hi - lo + 1, lo, hi))
    return rows


def _num(n):
    return "00" if n == 100 else f"{n:02d}"


def tier_count(n, mod):
    """Slots after a tier: a multiplier (shrinks round down, stretches round)
    or a flat change like {"add": 1}."""
    if isinstance(mod, dict):
        return max(0, n + mod.get("add", 0))
    if mod < 1:
        return math.floor(n * mod + 1e-9)
    return round(n * mod)


def is_neutral(mod):
    return mod == 1 or (isinstance(mod, dict) and not mod.get("add"))


def tier_range(chart, key, mod):
    """(first, last) d100 numbers of `key` against this tier, or None if it has none."""
    n = chart.get(key, 0)
    target = tier_count(n, mod)
    if target <= n:
        if target == 0:
            return None
        lo, hi = positions(chart)[key]
        return (lo, lo + target - 1) if key in FRONT_KEYS else (hi - target + 1, hi)
    return positions(apply_mods(chart, {key: mod})[3]).get(key)


def apply_mods(chart, mods):
    """Apply an opponent's tiers, e.g. {"SO": 0.55, "HR": 1.25}.

    Returns (effective_chart, reroll_share, cut_numbers, stretched_chart):
      effective_chart  counts after shrinks and stretches (shrunk slots removed)
      reroll_share     share of rolls that re-roll on the other card
      cut_numbers      set of d100 numbers (as printed) that re-roll
      stretched_chart  printed chart with only the stretches applied (for reading rolls)
    """
    eff = OrderedDict(chart)
    stretched = OrderedDict(chart)
    pos = positions(chart)
    cut_numbers = set()
    for key, mult in (mods or {}).items():
        n = chart.get(key, 0)
        if is_neutral(mult):
            continue
        target = tier_count(n, mult)
        if target == n:
            continue
        if target <= n:
            cut = n - target
            eff[key] -= cut
            lo, hi = pos[key]
            if key in FRONT_KEYS:
                cut_numbers |= set(range(hi - cut + 1, hi + 1))
            else:
                cut_numbers |= set(range(lo, lo + cut))
        else:
            extra = target - n
            donors = FRONT_OUTS if key in FRONT_KEYS else ["FB out (deep)"]
            for d in donors:
                take = min(stretched.get(d, 0), extra)
                if not take:
                    continue
                for c in (eff, stretched):
                    c[d] -= take
                    c[key] += take
                extra -= take
                if not extra:
                    break
    return eff, len(cut_numbers) / 100.0, cut_numbers, stretched
