"""Baserunning and run-game ratings.

Each rating is worth 5% (one d20 face) per point on the play it affects, so the
scales come from "how many percentage points better than average was he".
"""
from . import config as C
from .ratings import clamp, season_value


def _sprint_or_estimate(sprint, line):
    """Sprint speed in ft/sec, or an estimate from steals and triples."""
    if sprint is not None:
        return sprint, "sprint speed"
    on_first = max(1, line.singles + line.BB + line.HBP)
    in_play = max(1, line.PA - line.BB - line.HBP - line.SO - line.HR)
    est = 26.0 + 12 * (line.SB + line.CS) / on_first + 120 * line.T / in_play
    return min(30.5, est), "speed estimated from steals and triples"


def steal(line, sprint, lg_sb_pct, lg_attempt_rate):
    """STEAL (success when he goes) and GREEN LIGHT (whether he may steal third).

    Success rate is regressed toward what his speed predicts; the more he ran,
    the more his own rate counts. Volume never lowers the rating.
    """
    speed, src = _sprint_or_estimate(sprint, line)
    expected = lg_sb_pct + C.STEAL_PER_SPRINT_FT * (speed - 27.0)
    att = line.SB + line.CS
    k = C.STEAL_REGRESS_ATTEMPTS
    success = (line.SB + k * expected) / (att + k)
    rating = clamp(round((success - lg_sb_pct) / 0.05), C.STEAL_MIN, C.STEAL_MAX)
    on_first = max(1, line.singles + line.BB + line.HBP)
    green = att >= 10 and (att / on_first) >= C.GREEN_LIGHT_ATTEMPT_RATIO * lg_attempt_rate
    return rating, green, success, src


def running(xbt_pct, lg_xbt, sprint, line):
    """RUNNING: extra bases, tag-ups, beating out double plays."""
    speed, src = _sprint_or_estimate(sprint, line)
    speed_part = (speed - 27.0) / C.RUNNING_SPRINT_PER_POINT
    if xbt_pct is None or lg_xbt is None:
        return clamp(round(speed_part), C.RUNNING_MIN, C.RUNNING_MAX), src
    xbt_part = (xbt_pct - lg_xbt) / C.RUNNING_XBT_PER_POINT
    return (clamp(round(0.6 * xbt_part + 0.4 * speed_part), C.RUNNING_MIN, C.RUNNING_MAX),
            "XBT% + " + src)


def hold(sb_against, cs_against, lg_sb_pct, pickoffs=0):
    """Pitcher HOLD from steal success against him (regressed)."""
    if sb_against is None or cs_against is None:
        return 0
    att = sb_against + cs_against
    k = C.STEAL_REGRESS_ATTEMPTS
    success = (sb_against + k * lg_sb_pct) / (att + k)
    bonus = 0.5 if (pickoffs or 0) >= 5 else 0
    return clamp(round((lg_sb_pct - success) / 0.05 + bonus), C.HOLD_MIN, C.HOLD_MAX)


def run_game(sb_against, cs, lg_cs_pct, blocking_runs=0.0, throwing_runs=None, innings=None):
    """Catcher RUN GAME: throwing out runners, plus blocking (folded in).

    Savant's throwing and blocking runs when available (per full season,
    regressed like other defense); otherwise caught-stealing rate.
    """
    if throwing_runs is not None and innings:
        v = (season_value(throwing_runs, innings) / C.THROW_RUNS_PER_RUN_GAME
             + season_value(blocking_runs or 0, innings) / C.BLOCK_RUNS_PER_RUN_GAME)
        return clamp(round(v), C.RUN_GAME_MIN, C.RUN_GAME_MAX)
    if sb_against is None or cs is None:
        if blocking_runs and innings:
            return clamp(round(season_value(blocking_runs, innings) / C.BLOCK_RUNS_PER_RUN_GAME),
                         C.RUN_GAME_MIN, C.RUN_GAME_MAX)
        return 0
    att = sb_against + cs
    k = C.RUN_GAME_REGRESS_ATTEMPTS
    cs_rate = (cs + k * lg_cs_pct) / (att + k)
    # Blocking: roughly one point per 4 runs saved over a season.
    return clamp(round((cs_rate - lg_cs_pct) / 0.05 + (blocking_runs or 0) / 4),
                 C.RUN_GAME_MIN, C.RUN_GAME_MAX)


def framing(framing_runs, innings, full_count_share):
    """FRAMING from framing runs per full season.

    One point flips 5% of 3-2 results; full_count_share = share of PAs that
    land on a 3-2 slot with an average pitcher and hitter.
    """
    if framing_runs is None or not innings:
        return 0
    per_season = season_value(framing_runs, innings)
    runs_per_point = C.CATCHER_FULL_SEASON_PA * full_count_share * 0.05 * C.RUNS_PER_BB_TO_K
    return clamp(round(per_season / runs_per_point), C.FRAMING_MIN, C.FRAMING_MAX)


def turn(dp_runs, innings):
    if dp_runs is None or not innings:
        return 0
    per_season = season_value(dp_runs, innings)
    return clamp(round(per_season / C.DP_RUNS_PER_TURN), C.TURN_MIN, C.TURN_MAX)


def of_arm(arm_mph=None, pos_avg_mph=None, arm_runs=None, innings=None):
    """Outfield ARM: arm runs when available, otherwise arm strength."""
    if arm_runs is not None and innings:
        per_season = season_value(arm_runs, innings)
        return clamp(round(per_season / 2.0), C.ARM_MIN, C.ARM_MAX)
    if arm_mph is not None and pos_avg_mph is not None:
        return clamp(round((arm_mph - pos_avg_mph) / C.ARM_MPH_PER_STEP), C.ARM_MIN, C.ARM_MAX)
    return 0
