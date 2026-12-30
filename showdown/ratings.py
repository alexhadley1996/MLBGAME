"""On-Base / Control levels, tiers, speed, defense, spray zones, salary."""
import math
from . import config as C
from .chart import STARS


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def round_half_up(v):
    """12.5 -> 13 and -0.5 -> 0, so every band on the scale has exact edges."""
    return math.floor(v + 0.5)


# ------------------------------------------------------------ levels ---
def natural_onbase(wrc_plus=None, ops_plus=None, obp=None, lg_obp=None):
    """(level, source) — wRC+ first, OPS+ second, OBP as a last resort."""
    if wrc_plus is not None:
        v, src = C.BASE_ONBASE + (wrc_plus - 100) / C.WRC_PER_ONBASE, "wRC+"
    elif ops_plus is not None:
        v, src = C.BASE_ONBASE + (ops_plus - 100) / C.WRC_PER_ONBASE, "OPS+"
    else:
        v, src = C.BASE_ONBASE + (obp - lg_obp) / C.OBP_PER_ONBASE, "OBP"
    return clamp(round_half_up(v), C.ONBASE_MIN, C.ONBASE_MAX), src


def natural_control(fip_minus=None, era_minus=None, obp_against=None, lg_obp=None):
    if fip_minus is not None:
        v, src = C.BASE_CONTROL + (100 - fip_minus) / C.FIPMINUS_PER_CONTROL, "FIP-"
    elif era_minus is not None:
        v, src = C.BASE_CONTROL + (100 - era_minus) / C.FIPMINUS_PER_CONTROL, "ERA-"
    else:
        v, src = C.BASE_CONTROL + (lg_obp - obp_against) / C.OBP_PER_CONTROL, "OBP against"
    return clamp(round_half_up(v), C.CONTROL_MIN, C.CONTROL_MAX), src


def _mod(t):
    return t["mult"] if "mult" in t else {"add": t["add"]}


def tier(tiers, ratio):
    """(name, modifier): a multiplier, or a flat change like {"add": 1}."""
    for name, t in tiers.items():
        if "max_ratio" in t and ratio <= t["max_ratio"]:
            return name, _mod(t)
        if "min_ratio" in t and ratio >= t["min_ratio"]:
            return name, _mod(t)
    return "Normal", 1.0


# ------------------------------------------------------------- speed ---
def speed(sprint=None, line=None):
    if sprint is not None:
        f = (sprint - C.SPRINT_SLOW) / (C.SPRINT_FAST - C.SPRINT_SLOW)
        return clamp(round(f * C.SPEED_MAX), 1, C.SPEED_MAX), "sprint speed"
    on_first = max(1, line.singles + line.BB + line.HBP)
    in_play = max(1, line.PA - line.BB - line.HBP - line.SO - line.HR)
    est = 8 + 40 * (line.SB + line.CS) / on_first + 400 * line.T / in_play
    return clamp(round(est), 5, C.SPEED_MAX), "estimated from SB and triples"


def jump(line, lg_sb_pct):
    att = line.SB + line.CS
    if att < C.JUMP_MIN_ATTEMPTS or lg_sb_pct is None:
        return 0
    return clamp(round((line.SB / att - lg_sb_pct) / C.JUMP_SB_PCT_PER_STEP),
                 C.JUMP_MIN, C.JUMP_MAX)


# ----------------------------------------------------------- defense ---
def season_value(total, innings):
    """A defensive total scaled to a full season and pulled toward 0 for small samples."""
    return total * C.FULL_SEASON_INNINGS / (innings + C.DEFENSE_REGRESS_INNINGS)


def eligible_positions(fielding):
    total = sum(f.innings for f in fielding) or 1
    return [f for f in fielding
            if f.innings >= C.POSITION_MIN_INNINGS or f.innings / total >= C.POSITION_MIN_SHARE]

def team_count(year):
    for last, n in ((1960, 16), (1961, 18), (1968, 20), (1976, 24), (1992, 26), (1997, 28)):
        if year <= last:
            return n
    return 30


def spray_zones(pull, center, oppo):
    t = pull + center + oppo
    pull, center, oppo = pull / t, center / t, oppo / t
    return [pull * C.PULL_LINE_SHARE, pull * (1 - C.PULL_LINE_SHARE), center,
            oppo * (1 - C.OPPO_LINE_SHARE), oppo * C.OPPO_LINE_SHARE]


def star_chances(baseline, spray=(0.40, 0.35, 0.25)):
    """Expected star plays per full season at each position (average team)."""
    L = baseline.league_targets
    team_pa = baseline.league.line.PA / team_count(baseline.year)
    zones = spray_zones(*spray)
    gb = L["GB*"] * team_pa
    air = (L["LD*"] + L["FB*"]) * team_pa
    out = {}
    for fielders, share in ((C.FIELDER_RHB, C.RHB_SHARE), (C.FIELDER_LHB, 1 - C.RHB_SHARE)):
        for z, zshare in enumerate(zones):
            pos = fielders["GB"][z]
            out[pos] = out.get(pos, 0) + gb * share * zshare
            f = fielders["AIR"][z]
            for p in (f if isinstance(f, tuple) else (f,)):
                w = 0.5 if isinstance(f, tuple) else 1.0
                out[p] = out.get(p, 0) + air * share * zshare * w
    return out


def range_rating(fielding, chances):
    """Range from OAA (or runs) per full season, scaled by star chances."""
    if not fielding.innings or fielding.position not in chances:
        return 0, "no data"
    if fielding.oaa is not None:
        outs, src = fielding.oaa, "OAA"
    elif fielding.runs is not None:
        outs, src = fielding.runs / C.RUNS_PER_OUT, "runs"
    else:
        return 0, "no data"
    per_season = season_value(outs, fielding.innings)
    per_point = chances[fielding.position] / C.ADVANTAGE_DIE  # one d20 face = 5% of chances
    return clamp(round(per_season / per_point), C.RANGE_MIN, C.RANGE_MAX), src


def arm_rating(fielding):
    if fielding.arm_mph is None or fielding.arm_pos_avg_mph is None:
        return 0, "no data"
    return clamp(round((fielding.arm_mph - fielding.arm_pos_avg_mph) / C.ARM_MPH_PER_STEP),
                 C.ARM_MIN, C.ARM_MAX), "arm strength"


# ----------------------------------------------------------- pitchers ---
RELIEF_OUTING_CAP = 3        # innings per relief outing assumed, at most, when game logs are missing


def innings_per(G, GS, IP, start_ip=None, relief_ip=None):
    """(innings per start or per relief outing, how it was worked out).

    Mostly a starter: innings in his starts / starts. Relief innings stay out:
    a swingman's long relief outings aren't innings he pitched in his starts.
    The split comes from his game logs; without them, each relief outing is
    taken as his average outing, at most 3 innings (right for 3 of 4
    swingmen in 2025-26, against under half for innings / starts).
    Mostly a reliever: innings in relief / relief outings, the same way."""
    G = max(G or 0, GS or 0)
    if GS and GS / max(G, 1) >= 0.5:
        if GS >= G:
            return IP / GS, "starts"
        if start_ip is not None:
            return start_ip / GS, "starts_log"
        relief = (G - GS) * min(IP / G, RELIEF_OUTING_CAP)
        return max(IP - relief, 0) / GS, "starts_est"
    if GS and relief_ip is not None and G > GS:
        return relief_ip / (G - GS), "relief_log"
    return IP / max(G, 1), "games"


def innings_rating(G, GS, IP, start_ip=None, relief_ip=None):
    return max(1, round(innings_per(G, GS, IP, start_ip, relief_ip)[0]))


# ------------------------------------------------------------- salary ---
def salary_text(salary, year):
    if salary is None or year < C.SALARY_FIRST_YEAR:
        return None
    return f"${salary / 1e6:.1f}M"
