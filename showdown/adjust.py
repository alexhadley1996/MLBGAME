"""Turn a real stat line into target rates in card space.

Steps: per-PA rates -> park-neutral -> (optional) era conversion ->
split by batted-ball type -> star plays and reached-on-error.
"""
from collections import OrderedDict
from . import config as C
from .chart import OUTS, STARS, HITS

BASE = ["SO", "BB", "HBP", "1B", "2B", "3B", "HR"]
PARK_KEY = {"1B": "single", "2B": "double", "3B": "triple", "HR": "HR", "SO": "SO", "BB": "BB"}


def per_pa(line):
    pa = line.PA
    r = {"SO": line.SO / pa, "BB": line.BB / pa, "HBP": line.HBP / pa,
         "1B": line.singles / pa, "2B": line.D / pa, "3B": line.T / pa, "HR": line.HR / pa}
    r["OUT"] = 1 - sum(r.values())
    return r


def park_neutral(rates, park):
    r = dict(rates)
    for k, pk in PARK_KEY.items():
        r[k] = rates[k] / (getattr(park, pk) / 100.0)
    r["OUT"] = 1 - sum(r[k] for k in BASE)
    return r


def mix_park_neutral(mix, park):
    m = {"GB": mix["GB"] / (park.GB / 100), "LD": mix["LD"] / (park.LD / 100),
         "FB": mix["FB"] / (park.FB / 100), "PU": mix["PU"]}
    t = sum(m.values())
    return {k: v / t for k, v in m.items()}


def _odds(p):
    return p / (1 - p)


def era_convert(rates, from_lg, to_lg):
    """Odds-ratio conversion of each component into another league's environment."""
    r = {}
    for k in BASE:
        o = _odds(rates[k]) * _odds(to_lg[k]) / _odds(from_lg[k])
        r[k] = o / (1 + o)
    r["OUT"] = 1 - sum(r.values())
    return r


def card_targets(rates, mix, roe_rate=None, ifh=None, league_ifh_share=None):
    """Card-space target rates (sum to 1).

    rates: per-PA SO/BB/HBP/1B/2B/3B/HR/OUT (OUT includes ROE, SF, SH)
    mix:   batted-ball shares {GB, LD, FB, PU}
    roe_rate: reached-on-error per PA (None = no E results, e.g. pitchers)
    ifh: infield hits per PA; league_ifh_share: share of league GB singles that are infield hits
    """
    t = sum(mix.values())
    mix = {k: v / t for k, v in mix.items()}
    bbe = 1 - rates["SO"] - rates["BB"] - rates["HBP"]

    split = {h: dict(C.HIT_SPLIT[h]) for h in HITS}
    if ifh is not None and league_ifh_share is not None and rates["1B"] > 0:
        # Put the player's own infield hits on ground balls, the rest at league shares.
        lg_gb = C.HIT_SPLIT["1B"]["GB"]
        through = max(0.0, (lg_gb - league_ifh_share) / (1 - league_ifh_share))
        gb = min(1.0, (ifh + (rates["1B"] - ifh) * through) / rates["1B"])
        rest = 1 - gb
        other = {k: v for k, v in C.HIT_SPLIT["1B"].items() if k != "GB"}
        ot = sum(other.values())
        split["1B"] = {"GB": gb, **{k: rest * v / ot for k, v in other.items()}}

    hits = {(bt, h): rates[h] * split[h][bt] for h in HITS for bt in mix}
    outs = {bt: mix[bt] * bbe - sum(hits[(bt, h)] for h in HITS) for bt in mix}
    # A player with lots of hits of one type can push that type's outs below 0:
    # clamp and spread the shortfall over the other types.
    if min(outs.values()) < 0:
        total = sum(outs.values())
        pos = {k: max(0.0, v) for k, v in outs.items()}
        s = sum(pos.values()) or 1.0
        outs = {k: v * total / s for k, v in pos.items()}

    c = OrderedDict((k, 0.0) for k in ["SO", "BB", "HBP", "E"] + OUTS + STARS + HITS)
    c["SO"], c["BB"], c["HBP"] = rates["SO"], rates["BB"], rates["HBP"]
    for bt in ["GB", "LD", "FB", "PU"]:
        o = outs[bt]
        for h in HITS:
            v = hits[(bt, h)]
            if bt in C.STAR_SHARE and C.STAR_SHARE[bt][0] == h:
                moved = v * C.STAR_SHARE[bt][1]
                out_part = 1 - C.STAR_HIT_SHARE
                moved = min(moved, o * C.STAR_HIT_SHARE / out_part)
                star = moved / C.STAR_HIT_SHARE
                c[f"{bt}*"] += star
                o -= star - moved
                v -= moved
            c[h] += v
        if bt == "FB":
            c["FB out (shallow)"] += o * (1 - C.FB_DEEP_SHARE)
            c["FB out (deep)"] += o * C.FB_DEEP_SHARE
        else:
            c[f"{bt} out"] += o

    if roe_rate is not None:
        # Errors on star plays count as hits, so all reached-on-error comes from E.
        take_out_from(c, max(0.0, roe_rate), "E")
    return c


def take_out_from(c, amount, into):
    """Move `amount` from the out categories (proportionally) into `into`."""
    pool = sum(c[k] for k in OUTS)
    amount = min(amount, pool)
    if amount <= 0:
        return
    for k in OUTS:
        c[k] -= amount * c[k] / pool
    c[into] += amount
