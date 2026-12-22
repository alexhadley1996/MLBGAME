"""Every tunable number in the game lives here, so balance changes are one-line edits."""

# ---------------------------------------------------------------- dice ---
ADVANTAGE_DIE = 20          # d20 + Control vs On-Base
CHART_SLOTS = 100           # d100 outcome chart

# ------------------------------------------- On-Base / Control scales ---
# On-Base reflects overall offense (wRC+, or OPS+ as a fallback).
BASE_ONBASE = 10            # a 100 wRC+ hitter
WRC_PER_ONBASE = 13         # wRC+ points per On-Base step
ONBASE_MIN, ONBASE_MAX = 5, 20

# Control reflects overall pitching (FIP-, or ERA- as a fallback; lower is better).
BASE_CONTROL = 3            # a 100 FIP- pitcher
FIPMINUS_PER_CONTROL = 13
CONTROL_MIN, CONTROL_MAX = 0, 8

# The "+/- 1" rule: the engine may move a player one step off his natural
# level only if the chart can't be built (or built accurately) otherwise.
MAX_LEVEL_SHIFT = 1
INFEASIBLE_TOLERANCE = 0.002   # negative mass allowed before we call a chart impossible

# ------------------------------------------------- baseline opponents ---
# The average pitcher's chart is the league mix tilted toward the pitcher.
# Multipliers are relative to that season's league rates, so they work in any era.
PITCHER_TILT = {
    "SO": 1.27, "BB": 0.51, "HBP": 0.52, "HR": 0.26,
    "hits": 0.62,           # 1B / 2B / 3B and the hit half of star results
}

# -------------------------------------- Approach (hitters) / Command ---
# Multiplier = share of the opponent's SO (or BB) range that is kept.
# < 1 shrinks the range (cut-off rolls re-roll on the other card);
# > 1 stretches it into the outs printed right after it.
APPROACH_TIERS = {           # judged on K% / league K%
    "Contact Hitter": {"max_ratio": 0.825, "mult": 0.55},
    "Normal":         {"mult": 1.00},
    "Swing and Miss": {"min_ratio": 1.075, "mult": 1.15},
}
COMMAND_TIERS = {            # judged on BB% / league BB%
    "Painter": {"max_ratio": 0.825, "mult": 0.65},
    "Normal":  {"mult": 1.00},
    "Wild":    {"min_ratio": 1.10, "mult": 1.20},
}

# Home runs. Shrinks round down, stretches take deep fly balls (which sit
# right before HR on every card).
POWER_TIERS = {              # hitters, judged on HR rate / league HR rate
    "Slap":    {"max_ratio": 0.50, "mult": 0.50},
    "Normal":  {"mult": 1.00},
    "Slugger": {"min_ratio": 1.50, "mult": 1.25},
}
GBFB_TIERS = {               # pitchers, judged on HR rate allowed / league
    "Groundball": {"max_ratio": 0.80, "mult": 0.60},
    "Normal":     {"mult": 1.00},
    "Flyball":    {"min_ratio": 1.25, "mult": 1.20},
}
GBFB_TIERS_TRUE_TALENT = {   # pitchers in True talent mode, judged on FB% / league FB%
    "Groundball": {"max_ratio": 0.85, "mult": 0.60},
    "Normal":     {"mult": 1.00},
    "Flyball":    {"min_ratio": 1.15, "mult": 1.20},
}

# ------------------------------------------------------- regression ---
# "as_happened": real stats. "small_sample" (default): blend toward a baseline by
# PA / full season (like Showdown Bot). "true_talent": regress each stat toward
# league average by how fast it becomes reliable.
DEFAULT_REGRESSION = "small_sample"
SMALL_SAMPLE_FULL_PA = 600
RELIEVER_FULL_IP = 60
BF_PER_IP = 4.25
SMALL_SAMPLE_TARGET = "replacement"      # or "league"
# Replacement level, relative to league rates.
REPLACEMENT_HITTER = {"SO": 1.10, "BB": 0.85, "HBP": 1.0, "1B": 0.92, "2B": 0.88, "3B": 0.88, "HR": 0.75}
REPLACEMENT_PITCHER = {"SO": 0.85, "BB": 1.15, "HBP": 1.0, "1B": 1.05, "2B": 1.10, "3B": 1.10, "HR": 1.25}
# Plate appearances (batters faced) for each stat to become reliable
# (FanGraphs / Russell Carleton; r = 0.7 between samples). Pitcher hit rates use
# BABIP's 2,000 balls in play, converted to batters faced.
STABILIZE_HITTER = {"SO": 60, "BB": 120, "HBP": 240, "1B": 290, "2B": 1610, "3B": 1610, "HR": 170}
STABILIZE_PITCHER = {"SO": 70, "BB": 170, "HBP": 240, "1B": 2900, "2B": 2900, "3B": 2900, "HR": 1320}
# With reliability r at n PA, r = n / (n + k)  ->  k = n * (1 - r) / r.
STABILIZE_R = 0.7

# ------------------------------------------------------- star plays ---
# A star play: d20 + fielder Range. Natural 1 = error. Otherwise 11+ = out.
STAR_OUT_TARGET = 11
# Against average defense (Range 0): 45% hit, 5% error, 50% out.
STAR_HIT_SHARE = 0.45
STAR_ERROR_SHARE = 0.05
# Share of each batted-ball type's hits that are "contested" (become stars).
STAR_SHARE = {"GB": ("1B", 0.40), "LD": ("1B", 0.30), "FB": ("2B", 0.40)}
STAR_HIT_TYPE = {"GB*": "1B", "LD*": "1B", "FB*": "2B"}

FB_DEEP_SHARE = 0.50         # share of fly-ball outs deep enough to tag on

# League-typical split of each hit type across batted-ball types.
HIT_SPLIT = {
    "HR": {"GB": 0.00, "LD": 0.25, "FB": 0.75, "PU": 0.00},
    "1B": {"GB": 0.43, "LD": 0.47, "FB": 0.09, "PU": 0.01},
    "2B": {"GB": 0.08, "LD": 0.52, "FB": 0.40, "PU": 0.00},
    "3B": {"GB": 0.00, "LD": 0.35, "FB": 0.65, "PU": 0.00},
}

# Used only when a season has no reached-on-error data.
DEFAULT_ROE_RATE = 0.009

# ----------------------------------------------------------- spray ---
# Five zones from the hitter's pull / center / opposite-field split.
PULL_LINE_SHARE = 0.35       # of pulled balls
OPPO_LINE_SHARE = 0.30       # of opposite-field balls

# Which fielder plays a star ball, for a RIGHT-handed batter
# (mirror for lefties). "gap" = better Range of the two listed.
ZONES = ["Pull line", "Pull side", "Middle", "Oppo side", "Oppo line"]
FIELDER_RHB = {
    "GB": ["3B", "SS", "SS", "2B", "1B"],
    "AIR": ["LF", ("LF", "CF"), "CF", ("CF", "RF"), "RF"],
}
FIELDER_LHB = {
    "GB": ["1B", "2B", "2B", "SS", "3B"],
    "AIR": ["RF", ("CF", "RF"), "CF", ("LF", "CF"), "LF"],
}
RHB_SHARE = 0.58             # league share of PAs by right-handed batters

# ---------------------------------------------------------- ratings ---
RANGE_MIN, RANGE_MAX = -3, 3
RUNS_PER_OUT = 0.80          # to convert DRS / Total Zone / dWAR runs into outs
FULL_SEASON_INNINGS = 1300
ARM_MPH_PER_STEP = 2.5       # Savant arm strength above position average
ARM_MIN, ARM_MAX = -2, 2

SPRINT_SLOW, SPRINT_FAST = 23.0, 31.0   # ft/sec mapped onto Speed 0..25
SPEED_MAX = 25
JUMP_SB_PCT_PER_STEP = 0.08
JUMP_MIN, JUMP_MAX = -2, 2
JUMP_MIN_ATTEMPTS = 5

SALARY_FIRST_YEAR = 1995
