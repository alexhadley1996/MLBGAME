"""Chart categories, layouts, rounding and the shrink/stretch mechanic."""
import math
from collections import OrderedDict

OUTS = ["GB out", "FB out (shallow)", "FB out (deep)", "LD out", "PU out"]
FRONT_OUTS = ["GB out", "FB out (shallow)", "LD out", "PU out"]   # follow BB / SO
STARS = ["GB*", "LD*", "FB*"]
HITS = ["1B", "2B", "3B", "HR"]

# Each card leads with the range its opponent's walk/strikeout tier changes,
# followed by outs (so a stretch eats outs), and ends with deep fly balls and
# then HR (so a home-run stretch turns deep flies into homers).
HITTER_LAYOUT = (["BB"] + FRONT_OUTS + ["E", "SO", "HBP"] + STARS
                 + ["1B", "2B", "3B", "FB out (deep)", "HR"])
PITCHER_LAYOUT = (["SO"] + FRONT_OUTS + ["BB", "HBP"] + STARS
                  + ["1B", "2B", "3B", "FB out (deep)", "HR"])

# Which ranges an opponent's tiers act on, and where the range sits on the card.
FRONT_KEYS = ("SO", "BB")     # first on the card; the top of the range is cut
BACK_KEYS = ("HR",)           # last on the card; the bottom of the range is cut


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


def tier_count(n, mult):
    """Slots kept (shrink, rounded down) or reached (stretch, rounded) for a tier."""
    if mult < 1:
        return math.floor(n * mult + 1e-9)
    return round(n * mult)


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
        if mult == 1 or n == 0:
            continue
        target = tier_count(n, mult)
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
                for c in (eff, stretched):
                    c[d] -= take
                    c[key] += take
                extra -= take
                if not extra:
                    break
    return eff, len(cut_numbers) / 100.0, cut_numbers, stretched
