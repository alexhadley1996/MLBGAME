"""'Show our work': a short, plain-language breakdown of how each rating on a
card was built, from the same inputs and formulas the engine used.

Kept out of the card version (webapp/cardstore._SKIP): it explains numbers,
it doesn't change them. Every function here is best-effort; a missing input
just leaves that line out.
"""
from . import config as C
from . import ratings as R
from . import running as RUN
from .engine import _prepare, _fip_core
from .matchup import p_hitter


def _pct(x, d=1):
    return f"{x * 100:.{d}f}%"


def _signed(v):
    return f"+{v}" if v > 0 else str(v).replace("-", "−")


def _f(x, d=1):
    return f"{x:.{d}f}".replace("-", "−")


def _tier_line(what, mine, league, name, tiers):
    """'K% 14.1% vs league 22.0% = 64% of average -> CON (82.5% or less)'."""
    ratio = mine / league if league else 1.0
    t = tiers.get(name, {})
    if "max_ratio" in t:
        rule = f"{t['abbr']}: {t['max_ratio'] * 100:g}% of average or less"
    elif "min_ratio" in t:
        rule = f"{t['abbr']}: {t['min_ratio'] * 100:g}% of average or more"
    else:
        lo = next((x["max_ratio"] for x in tiers.values() if "max_ratio" in x), None)
        hi = next((x["min_ratio"] for x in tiers.values() if "min_ratio" in x), None)
        rule = f"No tag: that takes under {lo * 100:g}% or over {hi * 100:g}% of average"
    return f"{what} {_pct(mine)} against a league {_pct(league)}: {ratio * 100:.0f}% of average. {rule}."


def _speed(s):
    if s.sprint_speed is not None:
        return s.sprint_speed, f"sprint speed {_f(s.sprint_speed)} ft/sec"
    line = s.line
    on_first = max(1, line.singles + line.BB + line.HBP)
    in_play = max(1, line.PA - line.BB - line.HBP - line.SO - line.HR)
    est = min(30.5, 26.0 + 12 * (line.SB + line.CS) / on_first + 120 * line.T / in_play)
    return est, f"no sprint speed, so speed is estimated from steals and triples ({_f(est)} ft/sec)"


def _defense(card, s, B):
    out = []
    by_pos = {f.position: f for f in s.fielding}
    chances = R.star_chances(B)
    for d in card.get("defense", []):
        f = by_pos.get(d["pos"])
        if not f:
            continue
        inn = f.innings
        scale = C.FULL_SEASON_INNINGS / (inn + C.DEFENSE_REGRESS_INNINGS)
        steps = [f"{inn:.0f} innings at {d['pos']}. Totals are scaled to a full season and pulled "
                 f"toward average for smaller samples: × {C.FULL_SEASON_INNINGS} ÷ ({inn:.0f} + "
                 f"{C.DEFENSE_REGRESS_INNINGS}) = × {scale:.2f}."]
        if d["pos"] == "C":
            if f.framing_runs is not None:
                fc_share = (1 - p_hitter(C.BASE_ONBASE, C.BASE_CONTROL)) * B.pitcher_chart.get("3-2", 0) / 100
                per_point = C.CATCHER_FULL_SEASON_PA * fc_share * 0.05 * C.RUNS_PER_BB_TO_K
                steps.append(f"FRAMING {_signed(d.get('framing', 0))}: {_f(f.framing_runs)} framing runs "
                             f"→ {_f(f.framing_runs * scale)} per season, ÷ {_f(per_point, 2)} runs per point "
                             f"(one point turns 5% of full-count walks into strikeouts).")
            if f.throwing_runs is not None:
                steps.append(f"ARM {_signed(d.get('run_game', 0))}: {_f(f.throwing_runs)} throwing runs "
                             f"÷ {C.THROW_RUNS_PER_RUN_GAME:g} and {_f(f.blocking_runs or 0)} blocking runs "
                             f"÷ {C.BLOCK_RUNS_PER_RUN_GAME:g}, per season.")
            elif f.sb_against is not None and f.cs is not None:
                steps.append(f"ARM {_signed(d.get('run_game', 0))}: caught {f.cs} of "
                             f"{f.sb_against + f.cs} base stealers, pulled toward the league rate.")
        else:
            if f.oaa is not None:
                total, src = f.oaa, f"{_f(f.oaa, 0)} Outs Above Average (Statcast)"
            elif f.runs is not None:
                total, src = f.runs / C.RUNS_PER_OUT, f"{_f(f.runs)} defensive runs ÷ {C.RUNS_PER_OUT:g} = {_f(f.runs / C.RUNS_PER_OUT)} outs"
            else:
                total, src = None, None
            if total is not None and d["pos"] in chances:
                per_point = chances[d["pos"]] / C.ADVANTAGE_DIE
                steps.append(f"RNG {_signed(d.get('range', 0))}: {src} → {_f(total * scale)} per season. "
                             f"A {d['pos']} gets about {chances[d['pos']]:.0f} asterisk chances a season, so "
                             f"one point (5% of them) is {_f(per_point)} outs.")
            if d["pos"] in ("LF", "CF", "RF"):
                if f.arm_runs is not None:
                    steps.append(f"ARM {_signed(d.get('arm', 0))}: {_f(f.arm_runs)} arm runs → "
                                 f"{_f(f.arm_runs * scale)} per season, ÷ 2 runs per point.")
                elif f.arm_mph is not None and f.arm_pos_avg_mph is not None:
                    steps.append(f"ARM {_signed(d.get('arm', 0))}: throws {_f(f.arm_mph)} mph against a "
                                 f"{_f(f.arm_pos_avg_mph)} mph average at his position, "
                                 f"÷ {C.ARM_MPH_PER_STEP:g} mph per point.")
            if d["pos"] in ("2B", "SS") and f.dp_runs is not None:
                steps.append(f"TRN {_signed(d.get('turn', 0))}: {_f(f.dp_runs)} double-play runs → "
                             f"{_f(f.dp_runs * scale)} per season, ÷ {C.DP_RUNS_PER_TURN:g} runs per point.")
        out.append({"rating": f"Defense at {d['pos']}", "steps": steps})
    return out


def hitter(card, s, B, regression):
    raw, rates, mix, B2, _ = _prepare(s.line, vars(s.batted_ball), s.park, B, "as_played", None,
                                      regression, "hitter")
    lr = B2.league_rates
    out = []
    # On-Base
    src, natural, ob = card.get("onbase_source"), card.get("natural_onbase"), card.get("onbase")
    v = (card.get("validation") or {}).get("wRC+")
    steps = []
    if src == "wRC+" and v:
        used = v["real"]
        if s.wrc_plus is not None and abs(s.wrc_plus - used) >= 0.5:
            steps.append(f"wRC+ {s.wrc_plus:.0f} (100 is average). The {regression.replace('_', ' ')} "
                         f"setting moves his line, which makes it {used:.0f}.")
        else:
            steps.append(f"wRC+ {used:.0f}: his runs created compared with the league, adjusted for his "
                         f"park (100 is average).")
        val = C.BASE_ONBASE + (used - 100) / C.WRC_PER_ONBASE
        steps.append(f"{C.BASE_ONBASE} + ({used:.0f} − 100) ÷ {C.WRC_PER_ONBASE} = {_f(val)}, "
                     f"which rounds to {natural} (range {C.ONBASE_MIN} to {C.ONBASE_MAX}).")
    elif src:
        steps.append(f"No wRC+ for this season, so On-Base comes from {src}: {natural}.")
    if ob is not None and natural is not None and ob != natural:
        steps.append(f"Moved to {ob} because his chart couldn't be built at {natural}.")
    out.append({"rating": f"On-Base {ob}", "steps": steps})
    # Traits
    out.append({"rating": f"Strikeout trait: {C.TRAIT_TAGS.get(card.get('approach'), 'none')}",
                "steps": [_tier_line("K%", rates["SO"], lr["SO"], card.get("approach"), C.APPROACH_TIERS)]})
    out.append({"rating": f"Power trait: {C.TRAIT_TAGS.get(card.get('power'), 'none')}",
                "steps": [_tier_line("Home runs per PA", rates["HR"], lr["HR"], card.get("power"), C.POWER_TIERS)]})
    # Chart
    steps = ["Solved so that against an average pitcher, the card reproduces his real average, "
             "on-base, slugging, strikeout and walk rates and wOBA, after adjusting for his park."]
    if s.line.ROE is not None:
        steps.append(f"E slots: he reached on errors {s.line.ROE} times in {s.line.PA} plate appearances.")
    out.append({"rating": "Chart", "steps": steps})
    # Spray
    if s.spray:
        t = s.spray.pull + s.spray.center + s.spray.oppo
        steps = [f"Pulled {_pct(s.spray.pull / t, 0)}, center {_pct(s.spray.center / t, 0)}, opposite "
                 f"field {_pct(s.spray.oppo / t, 0)}. {C.PULL_LINE_SHARE * 100:g}% of pulled balls and "
                 f"{C.OPPO_LINE_SHARE * 100:g}% of opposite-field balls go down the line, then the five "
                 f"zones are turned into d20 numbers."]
    else:
        steps = ["No spray data, so he gets the league split (40% pulled, 35% center, 25% opposite)."]
    out.append({"rating": "Spray zones", "steps": steps})
    # RUN
    lg = B.league
    lg_xbt = getattr(lg, "baserunning", {}).get("XBT")
    speed, speed_txt = _speed(s)
    speed_part = (speed - 27.0) / C.RUNNING_SPRINT_PER_POINT
    if s.xbt_pct is not None and lg_xbt is not None:
        xbt_part = (s.xbt_pct - lg_xbt) / C.RUNNING_XBT_PER_POINT
        steps = [f"Extra bases taken {_pct(s.xbt_pct, 0)} against a league {_pct(lg_xbt, 0)}: "
                 f"{_f(xbt_part)} points (6 percentage points each).",
                 f"{speed_txt.capitalize()}: {_f(speed_part)} points (0.75 ft/sec each, 27 is average).",
                 f"60% × {_f(xbt_part)} + 40% × {_f(speed_part)} = {_f(0.6 * xbt_part + 0.4 * speed_part)}, "
                 f"which rounds to {_signed(card.get('running', 0))} (range −3 to +3)."]
    else:
        steps = [f"{speed_txt.capitalize()}: {_f(speed_part)} points (0.75 ft/sec each, 27 is average), "
                 f"which rounds to {_signed(card.get('running', 0))}. No extra-bases-taken data this time."]
    out.append({"rating": f"RUN {_signed(card.get('running', 0))}", "steps": steps})
    # STL and GREEN LIGHT
    line = s.line
    lg_sb = lg.sb_pct if lg.sb_pct is not None else 0.75
    lgl = lg.line
    lg_att = (lgl.SB + lgl.CS) / max(1, lgl.singles + lgl.BB + lgl.HBP)
    att = line.SB + line.CS
    expected = lg_sb + C.STEAL_PER_SPRINT_FT * (speed - 27.0)
    k = C.STEAL_REGRESS_ATTEMPTS
    success = (line.SB + k * expected) / (att + k)
    steps = [f"{line.SB} steals in {att} tries. His speed predicts {_pct(expected, 0)} success "
             f"(league {_pct(lg_sb, 0)}).",
             f"({line.SB} + {k} × {_pct(expected, 0)}) ÷ ({att} + {k}) = {_pct(success)}: the more he "
             f"ran, the more his own record counts.",
             f"({_pct(success)} − {_pct(lg_sb)}) ÷ 5% = {_f((success - lg_sb) / 0.05)}, which rounds "
             f"to {_signed(card.get('steal', 0))}."]
    on_first = max(1, line.singles + line.BB + line.HBP)
    rate = att / on_first
    steps.append(f"GREEN LIGHT {'yes' if card.get('green_light') else 'no'}: he tried {_f(rate * 100)} "
                 f"steals per 100 times on first against a league {_f(lg_att * 100)}. GREEN LIGHT takes "
                 f"twice the league rate and at least 10 tries.")
    out.append({"rating": f"STL {_signed(card.get('steal', 0))}", "steps": steps})
    out += _defense(card, s, B)
    return out


def pitcher(card, s, B, regression):
    reliever = card.get("role") == "RP"
    raw, rates, mix, B2, _ = _prepare(s.allowed, vars(s.batted_ball), s.park, B, "as_played", None,
                                      regression, "pitcher", reliever)
    lr = B2.league_rates
    out = []
    src, natural, ctrl = card.get("control_source"), card.get("natural_control"), card.get("control")
    steps = []
    if src == "FIP-":
        c = (B.weights or {}).get("cFIP", 3.1)
        fipm = s.fip_minus
        if fipm is None:
            fipm = (_fip_core(raw) + c) / (_fip_core(B.league_rates) + c) * 100
            steps.append(f"FIP- {fipm:.0f}, calculated by the site from his strikeouts, walks, "
                         f"hit batters and homers (100 is average, lower is better).")
        else:
            steps.append(f"FIP- {fipm:.0f}: runs he'd allow from strikeouts, walks, hit batters and "
                         f"homers, compared with the league and adjusted for his park (100 is average, "
                         f"lower is better).")
        if regression != "as_happened":
            new = fipm * (_fip_core(rates) + c) / (_fip_core(raw) + c)
            if abs(new - fipm) >= 0.5:
                steps.append(f"The {regression.replace('_', ' ')} setting moves his line, which makes it {new:.0f}.")
            fipm = new
        val = C.BASE_CONTROL + (100 - fipm) / C.FIPMINUS_PER_CONTROL
        steps.append(f"{C.BASE_CONTROL} + (100 − {fipm:.0f}) ÷ {C.FIPMINUS_PER_CONTROL} = {_f(val)}, "
                     f"which rounds to {natural} (range {C.CONTROL_MIN} to {C.CONTROL_MAX}).")
    elif src:
        steps.append(f"No FIP- for this season, so Control comes from {src}: {natural}.")
    if ctrl is not None and natural is not None and ctrl != natural:
        steps.append(f"Moved to {ctrl} because his chart couldn't be built at {natural}.")
    out.append({"rating": f"Control {ctrl}", "steps": steps})
    out.append({"rating": f"Walk trait: {C.TRAIT_TAGS.get(card.get('command'), 'none')}",
                "steps": [_tier_line("BB%", rates["BB"], lr["BB"], card.get("command"), C.COMMAND_TIERS)]})
    if regression == "true_talent":
        lg_mix = vars(B2.league.batted_ball)
        mine = mix["FB"] / sum(mix.values())
        league = lg_mix["FB"] / sum(lg_mix.values())
        line = _tier_line("Fly-ball share", mine, league, card.get("gbfb"), C.GBFB_TIERS_TRUE_TALENT)
    else:
        line = _tier_line("Home runs allowed per batter", rates["HR"], lr["HR"], card.get("gbfb"), C.GBFB_TIERS)
    out.append({"rating": f"Home-run trait: {C.TRAIT_TAGS.get(card.get('gbfb'), 'none')}", "steps": [line]})
    out.append({"rating": "Chart", "steps": [
        "Solved so that against an average hitter, the card reproduces the average, on-base, slugging, "
        "strikeout and walk rates and wOBA he really allowed, after adjusting for his park. Full-count "
        "(3-2) slots are then taken equally from his SO and BB ranges.",
        "Triples stay on hitters' charts: any triples he allowed beyond what hitters bring are counted "
        "as doubles here, since they mostly reflect his park and outfielders."]})
    per, how = R.innings_per(s.G, s.GS, s.IP, getattr(s, "start_IP", None), getattr(s, "relief_IP", None))
    relief_g = max(s.G - s.GS, 0)
    if how == "starts":
        ip_steps = [f"{s.IP:.1f} innings in {s.GS} starts = {per:.2f} per start, which rounds to {card.get('ip')}."]
    elif how == "starts_log":
        ip_steps = [f"{s.start_IP:.1f} of his {s.IP:.1f} innings came in his {s.GS} starts = {per:.2f} per start, "
                    f"which rounds to {card.get('ip')}.",
                    f"His other {s.relief_IP:.1f} innings came in {relief_g} relief outings, so they don't count "
                    "toward how long he lasts as a starter (split from his game logs)."]
    elif how == "starts_est":
        each = min(s.IP / max(s.G, 1), R.RELIEF_OUTING_CAP)
        ip_steps = [f"{s.IP:.1f} innings in {s.G} games, {s.GS} of them starts. His game logs weren't available, so "
                    f"each of his {relief_g} relief outings is taken as {each:.1f} innings (his average outing, "
                    f"at most {R.RELIEF_OUTING_CAP}), leaving {per * s.GS:.1f} innings in his starts = {per:.2f} "
                    f"per start, which rounds to {card.get('ip')}."]
    elif how == "relief_log":
        ip_steps = [f"{s.relief_IP:.1f} of his {s.IP:.1f} innings came in {relief_g} relief outings = {per:.2f} "
                    f"per outing, which rounds to {card.get('ip')}. His {s.GS} starts don't count (split from his "
                    "game logs)."]
    else:
        ip_steps = [f"{s.IP:.1f} innings in {s.G} games = {per:.2f} per appearance, which rounds to {card.get('ip')}."]
    out.append({"rating": f"IP {card.get('ip')}", "steps": ip_steps})
    lg_sb = B.league.sb_pct if B.league.sb_pct is not None else 0.75
    if s.sb_against is not None and s.cs_against is not None:
        att = s.sb_against + s.cs_against
        k = C.STEAL_REGRESS_ATTEMPTS
        success = (s.sb_against + k * lg_sb) / (att + k)
        steps = [f"Runners stole {s.sb_against} of {att} against him; pulled toward the league "
                 f"{_pct(lg_sb, 0)}: ({s.sb_against} + {k} × {_pct(lg_sb, 0)}) ÷ ({att} + {k}) = {_pct(success)}.",
                 f"({_pct(lg_sb)} − {_pct(success)}) ÷ 5% = {_f((lg_sb - success) / 0.05)}"
                 + (", plus 0.5 for 5 or more pickoffs" if (s.pickoffs or 0) >= 5 else "")
                 + f", which rounds to {_signed(card.get('hold', 0))} (range −2 to +2)."]
    else:
        steps = ["No stolen-base data against him, so HLD is 0."]
    out.append({"rating": f"HLD {_signed(card.get('hold', 0))}", "steps": steps})
    return out


def explain(card, s, B, regression=None):
    regression = regression or card.get("regression") or C.DEFAULT_REGRESSION
    try:
        return (hitter if card.get("kind") == "hitter" else pitcher)(card, s, B, regression)
    except Exception as e:                      # never block a card over its explanation
        return [{"rating": "Breakdown unavailable", "steps": [f"Couldn't work it out this time ({type(e).__name__})."]}]
