"""Regression options: As it happened / Small sample / True talent.

Works on park-neutral per-PA rates (SO/BB/HBP/1B/2B/3B/HR/OUT).
"""
from . import config as C

BASE = ["SO", "BB", "HBP", "1B", "2B", "3B", "HR"]


def replacement(lg, kind):
    mult = C.REPLACEMENT_HITTER if kind == "hitter" else C.REPLACEMENT_PITCHER
    r = {k: lg[k] * mult[k] for k in BASE}
    r["OUT"] = 1 - sum(r.values())
    return r


def _finish(r):
    r["OUT"] = 1 - sum(r[k] for k in BASE)
    return r


def regress(rates, n, lg, kind, mode, is_reliever=False, mix=None, lg_mix=None):
    """Returns (rates, note or None)."""
    if mode == "as_happened":
        return dict(rates), None

    if mode == "small_sample":
        full = C.SMALL_SAMPLE_FULL_PA
        if is_reliever:
            full = round(C.RELIEVER_FULL_IP * C.BF_PER_IP)
        w = min(1.0, n / full)
        if w >= 1.0:
            return dict(rates), None
        target = replacement(lg, kind) if C.SMALL_SAMPLE_TARGET == "replacement" else lg
        r = _finish({k: w * rates[k] + (1 - w) * target[k] for k in BASE})
        label = "replacement level" if C.SMALL_SAMPLE_TARGET == "replacement" else "league average"
        return r, (f"Small sample: {n:.0f} {'BF' if kind == 'pitcher' else 'PA'} of {full} "
                   f"-> {w:.0%} real stats, {1 - w:.0%} {label}")

    if mode == "true_talent":
        stab = C.STABILIZE_HITTER if kind == "hitter" else C.STABILIZE_PITCHER
        target = {k: lg[k] for k in BASE}
        if kind == "pitcher" and mix and lg_mix:
            # Pull home runs toward what his fly-ball rate predicts, not toward
            # the league rate (the idea behind xFIP).
            lg_bbe = 1 - lg["SO"] - lg["BB"] - lg["HBP"]
            bbe = 1 - rates["SO"] - rates["BB"] - rates["HBP"]
            hr_per_fb = lg["HR"] / (_share(lg_mix, "FB") * lg_bbe)
            target["HR"] = hr_per_fb * _share(mix, "FB") * bbe
        r = {}
        for k in BASE:
            kk = stab[k] * (1 - C.STABILIZE_R) / C.STABILIZE_R
            r[k] = (rates[k] * n + target[k] * kk) / (n + kk)
        return _finish(r), "True talent: each stat regressed by how quickly it becomes reliable"

    raise ValueError(f"unknown regression mode {mode}")


def _share(mix, key):
    t = sum(mix.values())
    return mix[key] / t
