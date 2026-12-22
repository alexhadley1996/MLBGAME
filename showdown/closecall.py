"""Settle toss-ups between near-equal charts with process stats."""
from collections import OrderedDict
from . import config as C
from .chart import OUTS
from .matchup import stats, rates_to_dist
from .adjust import per_pa

X_FOR = {"xBA": "AVG", "xSLG": "SLG", "xwOBA": "wOBA"}


def process_targets(real, line, xstats, weights=None, kind="hitter", mix=None, lg_rates=None,
                    lg_mix=None):
    """Targets shifted by luck: target + (expected - actual) for each process stat.

    The shift uses the player's raw (unadjusted) actual stat, so it works the
    same in any park or era. Pitchers without Statcast data get a home-run
    target from their fly-ball rate instead.
    """
    raw = stats(rates_to_dist(per_pa(line)), weights)
    raw["AVG"] = line.H / max(1, line.PA - line.BB - line.HBP - line.SF - line.SH)
    tb = line.singles + 2 * line.D + 3 * line.T + 4 * line.HR
    raw["SLG"] = tb / max(1, line.PA - line.BB - line.HBP - line.SF - line.SH)
    out, used = {}, []
    for x, k in X_FOR.items():
        if xstats.get(x) is not None and k in real and k in raw:
            out[k] = real[k] + (xstats[x] - raw[k])
            used.append(x)
    if not out and kind == "pitcher" and mix and lg_rates and lg_mix:
        r = per_pa(line)
        bbe = 1 - r["SO"] - r["BB"] - r["HBP"]
        lg_bbe = 1 - lg_rates["SO"] - lg_rates["BB"] - lg_rates["HBP"]
        fb = mix["FB"] / sum(mix.values())
        lg_fb = lg_mix["FB"] / sum(lg_mix.values())
        exp_hr = lg_rates["HR"] / (lg_fb * lg_bbe) * fb * bbe
        out["HR/650"] = real["HR/650"] + (exp_hr - r["HR"]) * 650
        used.append("fly-ball rate")
    return out, used


def settle(chart, err_fn, stat_fn, targets, used):
    """Among one-slot changes within TIE_WINDOW of the best accuracy, pick the
    chart closest to the process targets. Returns (chart, note or None)."""
    if not targets:
        return chart, None
    best = err_fn(chart)
    cands = [(chart, None)]
    for a in chart:
        if not chart[a] or a == "3-2":
            continue
        for b in chart:
            if a == b or b == "3-2" or (a in OUTS and b in OUTS):
                continue
            c = OrderedDict(chart)
            c[a] -= 1
            c[b] += 1
            if err_fn(c) <= best * C.TIE_WINDOW + 1e-12:
                cands.append((c, (a, b)))

    def proc(c):
        s = stat_fn(c)
        return sum(C.PROCESS_WEIGHTS[k] * (s[k] - v) ** 2 for k, v in targets.items())

    pick, move = min(cands, key=lambda cm: proc(cm[0]))
    if move is None or proc(pick) >= proc(chart) - 1e-12:
        return chart, None
    return pick, (f"Close call settled by {', '.join(used)}: one slot moved "
                  f"from {move[0]} to {move[1]}")
