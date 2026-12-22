"""Chart categories, layouts, rounding and the shrink/stretch mechanic."""
from collections import OrderedDict

OUTS = ["GB out", "FB out (shallow)", "FB out (deep)", "LD out", "PU out"]
STARS = ["GB*", "LD*", "FB*"]
HITS = ["1B", "2B", "3B", "HR"]

# Hitter charts lead with BB (so a pitcher's Command can shrink/stretch it),
# followed by the outs (so a stretch eats outs, not strikeouts).
HITTER_LAYOUT = ["BB"] + OUTS + ["E", "SO", "HBP"] + STARS + HITS
# Pitcher charts lead with SO, then outs, then BB further down.
PITCHER_LAYOUT = ["SO"] + OUTS + ["BB", "HBP"] + STARS + HITS
CATEGORIES = sorted(set(HITTER_LAYOUT) | set(PITCHER_LAYOUT))


def empty(layout):
    return OrderedDict((k, 0.0) for k in layout)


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


def ranges(chart):
    """[(label, result, count)] using d100 numbering where 100 shows as 00."""
    rows, lo = [], 1
    for k, n in chart.items():
        if not n:
            continue
        hi = lo + n - 1
        label = _num(lo) if n == 1 else f"{_num(lo)}-{_num(hi)}"
        rows.append((label, k, n, lo, hi))
        lo = hi + 1
    return rows


def _num(n):
    return "00" if n == 100 else f"{n:02d}"


def reshape(chart, key, mult):
    """Apply an opponent's Approach/Command to the range `key` (first on the card).

    Returns (new_chart, reroll_share). Shrinking cuts the top of the range and
    those rolls re-roll on the other card; stretching takes the numbers right
    after the range, which by layout are the in-play outs.
    """
    c = OrderedDict(chart)
    n = c[key]
    target = round(n * mult)
    if target <= n:
        c[key] = target
        return c, (n - target) / 100.0
    extra = target - n
    for k in OUTS:
        take = min(c.get(k, 0), extra)
        c[k] -= take
        c[key] += take
        extra -= take
        if not extra:
            break
    return c, 0.0


def tier_range(chart, key, mult):
    """The printed range for a tier, e.g. SO 01-19 -> Contact Hitter 01-12."""
    n = chart[key]
    return 1, round(n * mult)
