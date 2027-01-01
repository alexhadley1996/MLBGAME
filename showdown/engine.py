"""Build hitter and pitcher cards.

Calibration idea: a card's real stat line is the blend of its own chart (when
it wins the advantage roll) and the average opponent's chart (when it loses),
so the chart is solved for directly:

  hitter:  real = P*h + (1-P)*(pitcher_after_hitter_tiers + reroll_share*h)
  pitcher: real = P*(hitter_after_pitcher_tiers + reroll_share*pc) + (1-P)*pc

Pipeline: real line -> park-neutral -> regression option -> (neutral era) ->
card-space targets -> solve -> round -> polish.
"""
from collections import OrderedDict
from . import config as C
from . import ratings as R
from .adjust import per_pa, park_neutral, mix_park_neutral, era_convert, card_targets, take_out_from
from .chart import HITTER_LAYOUT, PITCHER_LAYOUT, round_to_slots, apply_mods, OUTS, add_full_count
from .matchup import p_hitter, expected, stats, rates_to_dist, simulate
from .regress import regress
from . import running as RUN
from .closecall import process_targets, settle

# Pitcher charts carry no triples: see config.PITCHER_TRIPLES_FROM_HITTERS.
PITCHER_LOCKED = ("3B",) if C.PITCHER_TRIPLES_FROM_HITTERS else ()

W = {"AVG": 1, "OBP": 3, "SLG": 2, "K%": 1, "BB%": 1, "HR/650": 4 / 650 ** 2,
     "wOBA": 3, "ROE%": 1}


def _err(got, want):
    return sum(w * (got[k] - want[k]) ** 2 for k, w in W.items() if k in want and k in got)


def polish(chart, err_fn, moves=10, locked=()):
    """Shift single slots while it improves accuracy (fixes rounding losses).
    Nothing moves into a locked result."""
    c, best = OrderedDict(chart), err_fn(chart)
    for _ in range(moves):
        move = None
        for a in c:
            if not c[a]:
                continue
            for b in c:
                if a == b or b in locked:
                    continue
                c[a] -= 1; c[b] += 1
                e = err_fn(c)
                if e < best - 1e-12:
                    best, move = e, (a, b)
                c[a] += 1; c[b] -= 1
        if not move:
            break
        c[move[0]] -= 1; c[move[1]] += 1
    return c


def _solve(target, opp, P, cut, side):
    """Card-space chart solve. side='H' (hitter) or 'P' (pitcher)."""
    out = {}
    for k in target:
        o = opp.get(k, 0.0)
        if side == "H":
            out[k] = (target[k] - (1 - P) * o) / (P + (1 - P) * cut)
        else:
            out[k] = (target[k] - P * o) / ((1 - P) + P * cut)
    # Solve the in-play outs as one pool, then spread it by the player's own
    # out mix: which kind of out matters far less than how many.
    pool = sum(out[k] for k in OUTS)
    mix = sum(target[k] for k in OUTS)
    if mix > 0:
        for k in OUTS:
            out[k] = pool * target[k] / mix
    neg = -sum(min(0.0, v) for v in out.values())
    return out, neg


def _clean(raw, layout):
    pos = {k: max(0.0, raw.get(k, 0.0)) for k in layout}
    t = sum(pos.values())
    return {k: v / t for k, v in pos.items()}


def _shifts():
    return [0] + [d for s in range(1, C.MAX_LEVEL_SHIFT + 1) for d in (-s, s)]


def _woba(r, w):
    return (w["wBB"] * r["BB"] + w["wHBP"] * r["HBP"] + w["w1B"] * r["1B"]
            + w["w2B"] * r["2B"] + w["w3B"] * r["3B"] + w["wHR"] * r["HR"])


def _fip_core(r):
    outs = 1 - (r["BB"] + r["HBP"] + r["1B"] + r["2B"] + r["3B"] + r["HR"])
    outs = max(outs, 0.01)        # everyone he faced reached base: FIP is sky-high, not a crash
    return (13 * r["HR"] + 3 * (r["BB"] + r["HBP"]) - 2 * r["SO"]) / (outs / 3)


def _prepare(line, mix, park, baseline, mode, ref, regression, kind, is_reliever=False):
    raw = park_neutral(per_pa(line), park)
    lg_mix = vars(baseline.league.batted_ball)
    if sum(mix.values()) <= 0:                   # never put a ball in play (3 PA, 3 strikeouts)
        mix = dict(lg_mix)
    mix = mix_park_neutral(mix, park)
    rates, note = regress(raw, line.PA, baseline.league_rates, kind, regression,
                          is_reliever=is_reliever, mix=mix, lg_mix=lg_mix)
    B = baseline
    if mode == "neutral":
        rates = era_convert(rates, baseline.league_rates, ref.league_rates)
        B = ref
    return raw, rates, mix, B, note


# ------------------------------------------------------------- hitters ---
def build_hitter_card(s, baseline, mode="as_played", ref=None, regression=None):
    regression = regression or C.DEFAULT_REGRESSION
    flags = list(s.notes)
    raw, rates, mix, B, note = _prepare(s.line, vars(s.batted_ball), s.park, baseline,
                                        mode, ref, regression, "hitter")
    if note:
        flags.append(note)
    lg = B.league

    if s.line.ROE is not None:
        roe = s.line.ROE / s.line.PA
    else:
        roe = lg.roe_rate if lg.roe_rate is not None else C.DEFAULT_ROE_RATE
        flags.append("ROE unknown: league average used")
    if mode == "neutral" and baseline.league.roe_rate and ref.league.roe_rate:
        roe *= ref.league.roe_rate / baseline.league.roe_rate

    ifh = s.line.IFH / s.line.PA if s.line.IFH is not None else None
    lg_ifh_share = None
    if ifh is not None and lg.ifh_rate_of_gb:
        lr = B.league_rates
        bbe = 1 - lr["SO"] - lr["BB"] - lr["HBP"]
        gb_share = lg.batted_ball.GB / sum(vars(lg.batted_ball).values())
        lg_ifh_share = lg.ifh_rate_of_gb * gb_share * bbe / (C.HIT_SPLIT["1B"]["GB"] * lr["1B"])

    T = card_targets(rates, mix, roe_rate=roe, ifh=ifh, league_ifh_share=lg_ifh_share)

    lg_obp = stats(rates_to_dist(B.league_rates))["OBP"]
    real = stats(rates_to_dist(rates), B.weights)
    real["ROE%"] = roe

    # On-Base follows overall offense; if regression changed his stats, move
    # his wRC+ (or OPS+) by the same amount.
    wrc, opsp = s.wrc_plus, s.ops_plus
    if wrc is None and baseline.weights:
        # Calculate wRC+ the FanGraphs way from his park-neutral line.
        w = baseline.weights
        wrc = ((_woba(raw, w) - _woba(baseline.league_rates, w)) / w["wOBAScale"]
               + w["R/PA"]) / w["R/PA"] * 100
        flags.append(f"wRC+ calculated by the site ({wrc:.0f}); upload FanGraphs data to use theirs")
    if regression != "as_happened" and baseline.weights:
        w = baseline.weights
        if wrc is not None:
            wrc += (_woba(rates, w) - _woba(raw, w)) / w["wOBAScale"] / w["R/PA"] * 100
        elif opsp is not None:
            a, b = stats(rates_to_dist(raw)), stats(rates_to_dist(rates))
            lgs = stats(rates_to_dist(baseline.league_rates))
            opsp += 100 * ((b["OBP"] - a["OBP"]) / lgs["OBP"] + (b["SLG"] - a["SLG"]) / lgs["SLG"])
    natural, src = R.natural_onbase(wrc, opsp, real["OBP"], lg_obp)
    if src != "wRC+":
        flags.append(f"On-Base from {src} (no wRC+)")

    approach, a_mult = R.tier(C.APPROACH_TIERS, rates["SO"] / B.league_rates["SO"])
    power, p_mult = R.tier(C.POWER_TIERS, rates["HR"] / B.league_rates["HR"])
    mods = {"SO": a_mult, "HR": p_mult}
    p_eff, cut, _, _ = apply_mods(B.pitcher_chart, mods)
    p_eff = {k: v / 100 for k, v in p_eff.items()}

    tries = []
    for shift in _shifts():
        ob = R.clamp(natural + shift, C.ONBASE_MIN, C.ONBASE_MAX)
        P = p_hitter(ob, C.BASE_CONTROL)
        sol, neg = _solve(T, p_eff, P, cut, "H")
        tries.append((neg > C.INFEASIBLE_TOLERANCE, abs(shift), neg, ob, sol))
        if shift == 0 and neg <= C.INFEASIBLE_TOLERANCE:
            break
    tries.sort(key=lambda t: (t[0], t[1], t[2]))
    infeasible, _, neg, ob, sol = tries[0]
    if ob != natural:
        flags.append(f"On-Base moved {natural} -> {ob} so the chart could be built")
    if infeasible:
        flags.append(f"chart needed {neg:.1%} impossible slots even after shifting; clipped")

    chart = round_to_slots(_clean(sol, HITTER_LAYOUT), HITTER_LAYOUT)

    def err(c):
        got = stats(expected(c, B.pitcher_chart, ob, C.BASE_CONTROL, mods, None), B.weights)
        return _err(got, real)

    chart = polish(chart, err)
    tg, used = process_targets(real, s.line, s.xstats, B.weights, "hitter")
    stat_fn = lambda c: stats(expected(c, B.pitcher_chart, ob, C.BASE_CONTROL, mods, None), B.weights)
    chart, note = settle(chart, err, stat_fn, tg, used)
    if note:
        flags.append(note)

    card = OrderedDict(
        kind="hitter", name=s.name, year=s.year, team=s.team, bats=s.bats,
        mode=mode, regression=regression,
        onbase=ob, natural_onbase=natural, onbase_source=src,
        approach=approach, power=power, mods=mods, chart=chart,
        salary=R.salary_text(s.salary, s.year), flags=flags,
    )
    lgl = lg.line
    lg_att = (lgl.SB + lgl.CS) / max(1, lgl.singles + lgl.BB + lgl.HBP)
    lg_sb = lg.sb_pct if lg.sb_pct is not None else 0.75
    st, green, _, st_src = RUN.steal(s.line, s.sprint_speed, lg_sb, lg_att)
    rn, rn_src = RUN.running(s.xbt_pct, getattr(lg, "baserunning", {}).get("XBT"),
                             s.sprint_speed, s.line)
    card["steal"], card["green_light"], card["running"] = st, green, rn
    card["running_source"] = rn_src
    sp = s.spray or _league_spray()
    card["spray"] = _d20(R.spray_zones(sp.pull, sp.center, sp.oppo))
    chances = R.star_chances(B)
    card["defense"] = []
    fc_share = (1 - p_hitter(C.BASE_ONBASE, C.BASE_CONTROL)) * B.pitcher_chart.get("3-2", 0) / 100
    for f in R.eligible_positions(s.fielding):
        d = {"pos": f.position, "innings": f.innings}
        if f.position == "C":
            d["framing"] = RUN.framing(f.framing_runs, f.innings, fc_share)
            d["run_game"] = RUN.run_game(f.sb_against, f.cs, 1 - lg_sb, f.blocking_runs,
                                         f.throwing_runs, f.innings)
        else:
            d["range"], d["range_source"] = R.range_rating(f, chances)
            if f.position in ("LF", "CF", "RF"):
                d["arm"] = RUN.of_arm(f.arm_mph, f.arm_pos_avg_mph, f.arm_runs, f.innings)
            if f.position in ("2B", "SS"):
                d["turn"] = RUN.turn(f.dp_runs, f.innings)
        card["defense"].append(d)
    card["validation"] = validate(card, B, real)
    if wrc is not None and B.weights:
        card["validation"]["wRC+"] = _wrc_check(wrc, card["validation"], B.weights)
    return card


# ------------------------------------------------------------ pitchers ---
def build_pitcher_card(s, baseline, mode="as_played", ref=None, regression=None):
    regression = regression or C.DEFAULT_REGRESSION
    flags = list(s.notes)
    reliever = not (s.GS and s.GS / max(s.G, 1) >= 0.5)
    raw, rates, mix, B, note = _prepare(s.allowed, vars(s.batted_ball), s.park, baseline,
                                        mode, ref, regression, "pitcher", reliever)
    if note:
        flags.append(note)
    T = card_targets(rates, mix, roe_rate=None)

    lg_obp = stats(rates_to_dist(B.league_rates))["OBP"]
    real = stats(rates_to_dist(rates), B.weights)

    fipm, eram = s.fip_minus, s.era_minus
    if fipm is None:
        c = (baseline.weights or {}).get("cFIP", 3.1)
        fipm = (_fip_core(raw) + c) / (_fip_core(baseline.league_rates) + c) * 100
        flags.append(f"FIP- calculated by the site ({fipm:.0f}); upload FanGraphs data to use theirs")
    if regression != "as_happened":
        c = (baseline.weights or {}).get("cFIP", 3.1)
        ratio = (_fip_core(rates) + c) / (_fip_core(raw) + c)
        fipm = fipm * ratio if fipm is not None else None
        eram = eram * ratio if eram is not None else None
    natural, src = R.natural_control(fipm, eram, real["OBP"], lg_obp)
    if src != "FIP-":
        flags.append(f"Control from {src} (no FIP-)")

    command, c_mult = R.tier(C.COMMAND_TIERS, rates["BB"] / B.league_rates["BB"])
    if regression == "true_talent":
        lg_mix = vars(B.league.batted_ball)
        fb_ratio = (mix["FB"] / sum(mix.values())) / (lg_mix["FB"] / sum(lg_mix.values()))
        gbfb, g_mult = R.tier(C.GBFB_TIERS_TRUE_TALENT, fb_ratio)
    else:
        gbfb, g_mult = R.tier(C.GBFB_TIERS, rates["HR"] / B.league_rates["HR"])
    mods = {"BB": c_mult, "HR": g_mult}
    b_eff, cut, _, _ = apply_mods(B.hitter_chart, mods)
    b_eff = {k: v / 100 for k, v in b_eff.items()}

    tries = []
    for shift in _shifts():
        ctrl = R.clamp(natural + shift, C.CONTROL_MIN, C.CONTROL_MAX)
        P = p_hitter(C.BASE_ONBASE, ctrl)
        Tp = OrderedDict(T)
        take_out_from(Tp, P * b_eff.get("E", 0.0), "E")   # hitters bring their own E results
        if C.PITCHER_TRIPLES_FROM_HITTERS:                 # his triples above (or below) what
            extra = Tp.get("3B", 0.0) - P * b_eff.get("3B", 0.0)   # hitters bring become doubles
            Tp["3B"] = Tp.get("3B", 0.0) - extra
            Tp["2B"] = Tp.get("2B", 0.0) + extra
        sol, neg = _solve(Tp, b_eff, P, cut, "P")
        sol["E"] = 0.0
        tries.append((neg > C.INFEASIBLE_TOLERANCE, abs(shift), neg, ctrl, sol))
        if shift == 0 and neg <= C.INFEASIBLE_TOLERANCE:
            break
    tries.sort(key=lambda t: (t[0], t[1], t[2]))
    infeasible, _, neg, ctrl, sol = tries[0]
    if ctrl != natural:
        flags.append(f"Control moved {natural} -> {ctrl} so the chart could be built")
    if infeasible:
        flags.append(f"chart needed {neg:.1%} impossible slots even after shifting; clipped")

    chart = round_to_slots(_clean(sol, PITCHER_LAYOUT), PITCHER_LAYOUT)
    want = {k: v for k, v in real.items() if k != "ROE%"}

    def err(c):
        got = stats(expected(B.hitter_chart, c, C.BASE_ONBASE, ctrl, None, mods), B.weights)
        return _err(got, want)

    chart = polish(chart, err, locked=PITCHER_LOCKED)
    tg, used = process_targets(real, s.allowed, s.xstats, B.weights, "pitcher", mix,
                               B.league_rates, vars(B.league.batted_ball))
    stat_fn = lambda c: stats(expected(B.hitter_chart, c, C.BASE_ONBASE, ctrl, None, mods), B.weights)
    chart, note = settle(chart, err, stat_fn, tg, used)
    if note:
        flags.append(note)
    chart = add_full_count(chart, C.FULL_COUNT_SHARE_OF_BB)
    real.pop("ROE%", None)
    card = OrderedDict(
        kind="pitcher", name=s.name, year=s.year, team=s.team, throws=s.throws,
        mode=mode, regression=regression,
        control=ctrl, natural_control=natural, control_source=src,
        command=command, gbfb=gbfb, mods=mods, chart=chart,
        ip=R.innings_rating(s.G, s.GS, s.IP, s.start_IP, s.relief_IP),
        role="RP" if reliever else "SP",
        hold=RUN.hold(s.sb_against, s.cs_against,
                      B.league.sb_pct if B.league.sb_pct is not None else 0.75, s.pickoffs),
        salary=R.salary_text(s.salary, s.year), flags=flags,
    )
    card["validation"] = validate(card, B, real)
    return card


# ---------------------------------------------------------- validation ---
def validate(card, B, real, sims=10000):
    if card["kind"] == "hitter":
        args = (card["chart"], B.pitcher_chart, card["onbase"], C.BASE_CONTROL,
                card["mods"], None)
    else:
        args = (B.hitter_chart, card["chart"], C.BASE_ONBASE, card["control"],
                None, card["mods"])
    exact = stats(expected(*args), B.weights)
    res, rolls = simulate(*args, n=sims, seed=7)
    sim = stats(res, B.weights)
    return {"real": real, "exact": exact, "sim": sim,
            "two_roll_share": rolls[2] / sims}


def _wrc_check(wrc_real, v, w):
    """Card wRC+ implied by its wOBA vs the target (park-neutral) wOBA."""
    d = (v["exact"]["wOBA"] - v["real"]["wOBA"]) / w["wOBAScale"] / w["R/PA"] * 100
    return {"real": wrc_real, "card": wrc_real + d}


def _d20(zones):
    raw = [z * 20 for z in zones]
    out = [max(1, int(r)) for r in raw]
    while sum(out) > 20:
        i = max(range(5), key=lambda i: out[i] - raw[i])
        out[i] -= 1
    while sum(out) < 20:
        i = max(range(5), key=lambda i: raw[i] - out[i])
        out[i] += 1
    rows, lo = [], 1
    for name, n in zip(C.ZONES, out):
        rows.append((name, lo, lo + n - 1))
        lo += n
    return rows


def _league_spray():
    from .models import Spray
    return Spray(0.40, 0.35, 0.25)
