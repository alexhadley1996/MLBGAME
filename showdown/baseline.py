"""Average opponents for a season: the charts every card is calibrated against."""
from dataclasses import dataclass
from collections import OrderedDict
from . import config as C
from .adjust import per_pa, card_targets
from .chart import OUTS, STARS, HITTER_LAYOUT, PITCHER_LAYOUT, round_to_slots, add_full_count
from .matchup import p_hitter


@dataclass
class Baseline:
    year: int
    league_rates: dict        # per-PA SO/BB/HBP/1B/2B/3B/HR/OUT
    league_targets: dict      # card-space league mix
    pitcher_rates: dict       # card-space average pitcher (unrounded)
    hitter_rates: dict        # card-space average hitter (unrounded)
    pitcher_chart: OrderedDict
    hitter_chart: OrderedDict
    weights: dict
    league: object


def build_baseline(league):
    lr = per_pa(league.line)
    mix = vars(league.batted_ball)
    roe = league.roe_rate if league.roe_rate is not None else C.DEFAULT_ROE_RATE
    L = card_targets(lr, mix, roe_rate=roe)

    # Average pitcher: league mix tilted toward the pitcher (relative to the league).
    p = OrderedDict((k, 0.0) for k in L)
    t = C.PITCHER_TILT
    for k in ("SO", "BB", "HBP", "HR"):
        p[k] = L[k] * t[k]
    for k in ("1B", "2B", "3B") + tuple(STARS):
        p[k] = L[k] * t["hits"]
    p["E"] = 0.0
    rest = 1 - sum(p.values())
    out_total = sum(L[k] for k in OUTS)
    for k in OUTS:
        p[k] = L[k] / out_total * rest

    P0 = p_hitter(C.BASE_ONBASE, C.BASE_CONTROL)
    h = OrderedDict((k, (L[k] - (1 - P0) * p[k]) / P0) for k in L)
    bad = {k: v for k, v in h.items() if v < -1e-9}
    if bad:
        raise ValueError(f"{league.year}: baseline hitter impossible: {bad}")

    return Baseline(
        year=league.year, league_rates=lr, league_targets=L,
        pitcher_rates=p, hitter_rates=h,
        pitcher_chart=add_full_count(round_to_slots(p, PITCHER_LAYOUT), C.FULL_COUNT_SHARE_OF_BB),
        hitter_chart=round_to_slots(h, HITTER_LAYOUT),
        weights=league.woba_weights, league=league,
    )
