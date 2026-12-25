"""Every tunable number in the game lives here, so balance changes are one-line edits."""
import os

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
    "Contact": {"abbr": "CON", "max_ratio": 0.825, "mult": 0.55},
    "Normal":         {"mult": 1.00},
    "Whiff":   {"abbr": "WHF", "min_ratio": 1.075, "mult": 1.15},
}
COMMAND_TIERS = {            # judged on BB% / league BB%
    "Command": {"abbr": "CMD", "max_ratio": 0.825, "mult": 0.65},
    "Normal":  {"mult": 1.00},
    "Wild":    {"abbr": "WILD", "min_ratio": 1.10, "mult": 1.20},
}

# Home runs. Shrinks round down, stretches take deep fly balls (which sit
# right before HR on every card). Pitcher HR ranges are only a few numbers,
# so the hitter's tags are a flat one number either way; hitter HR ranges are
# bigger, so the pitcher's tags scale them.
POWER_TIERS = {              # hitters, judged on HR rate / league HR rate
    "Slap":    {"abbr": "SLAP", "max_ratio": 0.50, "add": -1},   # one fewer HR number
    "Normal":  {"mult": 1.00},
    "Slugger": {"abbr": "SLG", "min_ratio": 1.50, "add": 1},     # one more, from a deep fly
}
GBFB_TIERS = {               # pitchers, judged on HR rate allowed / league
    "Groundball": {"abbr": "GB", "max_ratio": 0.80, "mult": 0.60},
    "Normal":     {"mult": 1.00},
    "Flyball":    {"abbr": "FB", "min_ratio": 1.25, "mult": 1.20},
}
GBFB_TIERS_TRUE_TALENT = {   # pitchers in True talent mode, judged on FB% / league FB%
    "Groundball": {"abbr": "GB", "max_ratio": 0.85, "mult": 0.60},
    "Normal":     {"mult": 1.00},
    "Flyball":    {"abbr": "FB", "min_ratio": 1.15, "mult": 1.20},
}

# Trait tags shown on cards (and names from before the rename, for saved cards).
TRAIT_TAGS = {name: t["abbr"] for tiers in (APPROACH_TIERS, POWER_TIERS, COMMAND_TIERS, GBFB_TIERS)
              for name, t in tiers.items() if "abbr" in t}
TRAIT_TAGS.update({"Contact Hitter": "CON", "Swing and Miss": "WHF", "Painter": "CMD"})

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

# ------------------------------------------------------ close calls ---
# After a card is fine-tuned, any one-slot change whose accuracy is within this
# factor of the best chart counts as a toss-up; process stats (xBA, xSLG,
# xwOBA; or fly-ball-based expected HR for pitchers) pick among the toss-ups.
TIE_WINDOW = 1.5
PROCESS_WEIGHTS = {"AVG": 1, "SLG": 2, "wOBA": 3, "HR/650": 4 / 650 ** 2}

# ------------------------------------------------------- star plays ---
# A star play: d20 + fielder Range. 11+ = out, otherwise a hit.
# Natural 1 = the hit plus an error: batter and every runner take an extra base.
STAR_OUT_TARGET = 11
# Against average defense (Range 0): 50% hit (5 points of it with an error), 50% out.
STAR_HIT_SHARE = 0.50
STAR_ERROR_SHARE = 0.05
# Share of each batted-ball type's hits that are "contested" (become stars).
STAR_SHARE = {"GB": ("1B", 0.40), "LD": ("1B", 0.30), "FB": ("2B", 0.40)}
STAR_HIT_TYPE = {"GB*": "1B", "LD*": "1B", "FB*": "2B"}

# Caught outfield flies by depth. Shallow: runners hold. Medium: the manager decides
# whether to send the runner from 3rd. Deep: the runner from 3rd scores.
# Fitted to Statcast: runners rarely try under ~230 ft, almost always go past
# ~280 ft (Kato & Yanai 2025), a caught fly is a 50/50 sacrifice at ~257 ft
# (2021), and overall 75% of runners on 3rd go and 2.1% are thrown out (2023-24).
FB_DEPTH_SHARE = {"shallow": 0.25, "medium": 0.20, "deep": 0.55}

# League-typical split of each hit type across batted-ball types.
HIT_SPLIT = {
    "HR": {"GB": 0.00, "LD": 0.25, "FB": 0.75, "PU": 0.00},
    "1B": {"GB": 0.43, "LD": 0.47, "FB": 0.09, "PU": 0.01},
    "2B": {"GB": 0.08, "LD": 0.52, "FB": 0.40, "PU": 0.00},
    "3B": {"GB": 0.00, "LD": 0.35, "FB": 0.65, "PU": 0.00},
}

# Used only when a season has no reached-on-error data.
DEFAULT_ROE_RATE = 0.0057   # 2026: 1,048 ROE in 183,849 PA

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
# A position is listed if he played 200+ innings there or 20%+ of his defensive
# innings. Ratings are pulled toward average by innings:
# per-season value = runs_or_outs * FULL_SEASON_INNINGS / (innings + DEFENSE_REGRESS_INNINGS)
POSITION_MIN_INNINGS = 200
POSITION_MIN_SHARE = 0.20
DEFENSE_REGRESS_INNINGS = 500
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

# ------------------------------------------------------- full count ---
# Every pitcher chart gets "3-2" slots taken equally from SO and BB, so with an
# average catcher (FRAMING 0) nothing changes. d20 + FRAMING: 11+ = SO, else BB.
FRAMING_TARGET = 11
FULL_COUNT_SHARE_OF_BB = 0.40     # slots taken from each of SO and BB, as a share of BB slots
RUNS_PER_BB_TO_K = 0.58           # approx. run swing when a walk becomes a strikeout
CATCHER_FULL_SEASON_PA = 4700
FRAMING_MIN, FRAMING_MAX = -4, 4

# ------------------------------------------------------ baserunning ---
# Steals: d20 + runner STEAL - catcher RUN GAME - pitcher HOLD >= STEAL_TARGET.
# Natural 1 = caught. Only GREEN LIGHT runners may steal third.
STEAL_TARGET = 6
STEAL_MIN, STEAL_MAX = -3, 5
STEAL_REGRESS_ATTEMPTS = 15        # success rate is trusted more the more he ran
STEAL_PER_SPRINT_FT = 0.03         # expected success per ft/sec of sprint speed vs 27
GREEN_LIGHT_ATTEMPT_RATIO = 2.0    # attempts per time on first vs league, to earn GREEN LIGHT

# Extra bases and tag-ups: d20 + runner RUNNING + situation - outfielder ARM >= target.
# Natural 1 on the runner's roll = out. A natural 20 = the throw gets away (error): safe, and everyone moves up.
RUNNING_MIN, RUNNING_MAX = -3, 3
RUNNING_XBT_PER_POINT = 0.06       # XBT% above league per RUNNING point
RUNNING_SPRINT_PER_POINT = 0.75    # ft/sec per RUNNING point
TWO_OUT_BONUS = 3                  # runners go on contact
# Simulator's third-base coach: minimum odds to send a runner, by outs.
SEND_BY_OUTS = {0: 0.75, 1: 0.65, 2: 0.50}
# Targets per play (calibrated by scripts/calibrate_baserunning.py).
TARGETS = {
    "1st_to_3rd_on_1B": 8,
    "2nd_to_home_on_1B": 6,
    "1st_to_home_on_2B": 10,
    "double_play": 14,
}
# Tag-ups on caught outfield flies (no natural 1 or 20; the manager decides before rolling).
#   Runner on 3rd: shallow holds, medium = send or hold (d20 + RUN - OF ARM >= TAG_MEDIUM_HOME), deep scores.
#   Runner on 2nd, 3rd open: only on deep flies, by spray zone ("auto" = takes 3rd, "hold", or a target).
TAG_MEDIUM_HOME = 3
TAG_DEEP_THIRD = {"LF": "hold", "LC": 7, "CF": "auto", "RC": "auto", "RF": "auto"}
# Simulator's manager: send when the chance of making it beats these break-even rates
# (from run expectancy): ("home" or "third", outs before the play).
SEND_BREAK_EVEN = {("home", 0): 0.73, ("home", 1): 0.40, ("third", 0): 0.68, ("third", 1): 0.84}
# Where the ball went changes the odds (outfielder zone: LF / CF / RF).
ZONE_MOD = {
    "1st_to_3rd_on_1B": {"LF": -4, "CF": -1, "RF": 2},
    "2nd_to_home_on_1B": {"LF": -3, "CF": 0, "RF": -1},
    "1st_to_home_on_2B": {"LF": -2, "CF": 2, "RF": 0},
}
# Optional "ball gets away": a natural 20 on the pitcher's advantage roll with
# runners on -> d20 + catcher RUN GAME; at or below the target, every runner
# moves up a base (wild pitches, passed balls, balks rolled into one).
BALL_GETS_AWAY = False
BALL_GETS_AWAY_TARGET = 10

# Productive outs (no throw; the chance a runner moves up on a ground-ball out)
GB_OUT_SCORES_FROM_3RD = 0.50
GB_OUT_2ND_TO_3RD = 0.50
# Ratings scales
HOLD_MIN, HOLD_MAX = -2, 2
RUN_GAME_MIN, RUN_GAME_MAX = -3, 3
RUN_GAME_REGRESS_ATTEMPTS = 40
# Savant runs per RUN GAME point over a full season: one point is 5% on the
# steal roll, about 3 runs of throwing for a regular catcher; blocking about 4.
THROW_RUNS_PER_RUN_GAME = 3.0
BLOCK_RUNS_PER_RUN_GAME = 4.0
TURN_MIN, TURN_MAX = -2, 2
DP_RUNS_PER_TURN = 1.2


# ------------------------------------------------------- data sources ---
# Per-player Baseball Reference page fetches are OFF by default: the uploaded
# Baseball Reference season tables (1910-2026, Uploads page) cover what they
# supplied (reached-on-error, extra bases taken, batted balls). Set
# BREF_ENABLED=1 to fetch pages for seasons without uploads.
BREF_ENABLED = os.environ.get("BREF_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}

# Park factors without a FanGraphs upload (see showdown/parks.py).
SAVANT_PF_SEASON_SHARE = 0.5   # Savant venue factors -> a half-home season
SAVANT_PF_ROLLING = 3          # years in Savant's rolling window
LAHMAN_HIT_SHARE = 0.6         # share of a Lahman run factor given to each hit type

# Baseball Reference's batted-ball tables start in 1988; don't ask for earlier ones.
BREF_BATTED_BALL_FIRST_YEAR = 1988
# When a site fails or says "slow down", stop asking it for a while instead of
# waiting inside someone's page load.
FAILED_URL_RETRY_SECONDS = 600
RATE_LIMIT_COOLDOWN_SECONDS = 300
