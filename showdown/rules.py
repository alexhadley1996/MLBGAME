"""Table-play rules: running targets, tag-ups, productive outs, optional rules.

These don't change how cards are built, so editing them doesn't reset saved
cards (webapp/cardstore.py leaves this file and game.py out of the card
version). The rules page (webapp/templates/rules.html) says the same in words.
"""

# ---------------------------------------------------- extra bases on hits ---
# One throw decides every extra-base try: the outfielder throws d20 + his ARM -
# the runner's RUNNING. The manager first decides whether the runner tries.
#   total at or under the zone's SAFE number -> he makes it
#   total at or over OUT                     -> thrown out
#   anything in between                      -> held up (the coach stops him; no out)
# No natural 1 or 20. Zones are the spray zones printed on the card.
# Real targets (fitted with scripts/check_running.py):
#   2023 (actual plays): 1st->3rd on a single 30.3% (out 1.3%), 2nd->home on a
#   single 60.3% (out 4.0%), 1st->home on a double 41.7% (out 2.4%).
#   By fielder, 2000-04 (THT) and 1980-83 (Levitt): first to third about 14-19% to LF,
#   28-35% to CF, 42-49% to RF; scoring on a double about twice as often to CF as
#   to the corners; with two outs, runners going home score far more often.
HIT_THROWS = {
    "1st_to_3rd_on_1B":  {"safe": {"LF": 3, "LC": 5, "CF": 8, "RC": 9, "RF": 10}, "out": 21},
    "2nd_to_home_on_1B": {"safe": {"LF": 9, "LC": 11, "CF": 12, "RC": 11, "RF": 10}, "out": 21},
    "1st_to_home_on_2B": {"safe": {"LF": 4, "LC": 7, "CF": 10, "RC": 7, "RF": 4}, "out": 21},
}
# Two outs, runner going home: safe on 4 higher (he runs on contact) and out on 1
# lower (the coach gambles). With nobody out a run barely matters more than a runner
# on third, so real coaches hold unless sure: under 1% thrown out (Beyond the Box Score).
TWO_OUTS_HOME = {"safe": 4, "out": -1}
# The simulator's manager has his runner try when safe / (safe + out) is at least
# the break-even rate, worked out from the 2021-24 run expectancy table (FanGraphs):
# the try must gain more runs when it works than it costs when he's thrown out.
SEND_BY_PLAY = {
    "1st_to_3rd_on_1B":  {0: 0.76, 1: 0.74, 2: 0.90},   # never make the last out at third
    "2nd_to_home_on_1B": {0: 0.94, 1: 0.73, 2: 0.42},
    "1st_to_home_on_2B": {0: 0.93, 1: 0.78, 2: 0.43},
}
TARGETS = {"double_play": 14}      # fielders: d20 + avg 2B/SS TURN - batter RUNNING

# Dice version (no manager): the runner always tries, and these stand in for the
# coach's judgment (fitted with scripts/check_dice.py to the same real numbers).
#   out: added to every out number (a coach doesn't send a runner who'd be out)
#   home_nobody_out: safe-number change for a runner going home with nobody out
#   third_two_outs: safe-number change for first to third with two outs
DICE_HITS = {"out": 1, "home_nobody_out": -3, "third_two_outs": -2}

# Dice version steals: at the start of each plate appearance roll d100; the runner
# goes on this number or less. Real 2026 (Retrosheet), per plate appearance:
# GREEN LIGHT runners on 1st with 2nd open tried 23.7% of the time, everyone else
# about 6%; GREEN LIGHT runners on 2nd with 3rd open tried for third 5.1%.
DICE_STEALS = {"green_2nd": 24, "other_2nd": 6, "green_3rd": 5}

# Dice version infield in: in from this inning on when the runner on 3rd is the
# tying or go-ahead run; earlier, in a game within early_margin runs, a d20 at or
# under early_roll[outs] (Paraball Notes: 29% with nobody out, 43% with one out).
DICE_INFIELD_IN = {"late_inning": 7, "early_margin": 2, "early_roll": {0: 6, 1: 9}}

# Dice version starters: at the end of each inning from IP - 2 on, a d20 at or under
# the number keeps him in for the next inning, by innings past his IP (-2..+1) and
# runs allowed so far (0-1, 2-3, 4+). Out after IP + 2. Real 2025-26 (Retrosheet,
# 9,718 starts): the chance a starter finished the next inning, within 5 points.
DICE_STARTER_EXIT = {-2: (19, 18, 14), -1: (17, 14, 10), 0: (11, 8, 5), 1: (5, 3, 2)}
DICE_CLOSER_LEAD = (1, 3)     # closer pitches the 9th with a lead of 1 to 3 runs

# ------------------------------------------------------------ tag-ups ---
# Caught outfield flies, fewer than two outs. Same throw: d20 + OF ARM - RUNNING.
# (safe, out) = safe at or under the first number, out at or over the second,
# held up in between. "safe" = he makes it; "hold" = no tag. Depth from the
# chart (FB, FBm, FBd); direction from the spray roll (LF, LC, CF, RC, RF).
TAG_HOME = {"shallow": "hold", "medium": (17, 19), "deep": "safe"}
TAG_THIRD = {
    "shallow": {"LF": "hold", "LC": "hold", "CF": "hold", "RC": "hold", "RF": "hold"},
    "medium":  {"LF": "hold", "LC": "hold", "CF": "hold", "RC": "hold", "RF": (12, 15)},
    "deep":    {"LF": "hold", "LC": (13, 16), "CF": (16, 20), "RC": "safe", "RF": "safe"},
}
# Dice version: the runner tags whenever the table allows. Tagging to third with
# nobody out: out numbers 2 higher; with one out only where the table says "safe"
# (a real coach won't risk the third out at third).
DICE_TAGS = {"third_safe": 0, "third_out": 2}
# Break-even rates for the simulator's manager (2021-24 run expectancy):
# ("home" or "third", outs before the play).
SEND_BREAK_EVEN = {("home", 0): 0.75, ("home", 1): 0.35, ("third", 0): 0.69, ("third", 1): 0.87}

# ------------------------------------------- grounders (productive outs) ---
# A ground-ball out with fewer than two outs and the runner NOT forced. The spray
# roll says which infielder has it; he throws d20 + his Range - runner's RUNNING.
# (safe, out) cells as for tag-ups: safe at or under the first number, out at or
# over the second, held in between. "safe" = he just moves up. A runner thrown
# out is a fielder's choice: the batter is safe at first instead (still one out).
# Real 2021-24 (Retrosheet play-by-play, ground-ball outs, no force on the runner):
#   runner on 2nd: moves up 97.5% to 1B, 96.1% to 2B; to SS 49% up / 43% stays /
#     8% out; to 3B 16% / 82% / 2%  (nobody out and one out about the same)
#   runner on 3rd: nobody out 43% scores / 52% holds / 5% out;
#     one out 51% / 29% / 20% (runners go on contact with one out)
GB_SECOND = {"1B": "safe", "2B": "safe", "SS": (11, 19), "3B": (3, 21)}
GB_THIRD = {"1B": (9, 20), "2B": (11, 21), "SS": (9, 20), "3B": (7, 19)}
# Manager's choice for a runner on 3rd: read the grounder (the table), or go on
# contact: safe on 2 higher, out on 3 lower.
CONTACT_PLAY = {"safe": 2, "out": -3}
# Runner on 1st, grounder, no double play: d20 at or under this, the defense gets
# the lead runner at second; otherwise the batter is out at first and runners move
# up (real 2021-24: 53% lead runner).
GB_FORCE_AT_SECOND = 11      # d20: 1-11 the defense gets the lead runner

# ------------------------------------------------------------ infield in ---
# PROVISIONAL. The defense's choice before the pitch, with a runner on 3rd, first
# base empty and fewer than two outs:
#   - every grounder or line-drive out: roll d20; at or under single_on it gets
#     through the drawn-in infield for a single instead
#   - a runner on 3rd on a grounder: safe on 6 lower, out on 2 lower (reading or on
#     contact)
# Real: batting average on grounders and short liners .366 in vs .296 back, and the
# batting team scored on 49% of them in vs 63% back (SIS, 2015-18); .348 vs .265
# (John Walsh). Statcast 2015-25 (Paraball Notes): infield back lowers expected runs,
# infield in lowers the batting team's chance to win. single_on 3 (15% of outs) is a
# bit above the measured +70-83 points so that infield in costs runs on average, as
# Statcast shows; at 2 (10%) it came out free. Checked with scripts/check_infield_in.py.
INFIELD_IN = {"single_on": 3, "safe": -6, "out": -2}

# ------------------------------------------------- run expectancy table ---
# Average runs scored from here to the end of the inning, 2021-24 (FanGraphs).
# Keys: bases as "123" with "_" for empty, then outs. The simulator's manager
# picks whichever choice is worth the most runs.
RE24 = {
    "___": (0.50, 0.27, 0.10), "1__": (0.90, 0.54, 0.23), "_2_": (1.14, 0.71, 0.33),
    "__3": (1.37, 0.98, 0.38), "12_": (1.51, 0.94, 0.46), "1_3": (1.82, 1.19, 0.51),
    "_23": (2.04, 1.41, 0.57), "123": (2.38, 1.63, 0.82),
}


def re24(bases, outs):
    return 0.0 if outs >= 3 else RE24[bases][outs]


# ------------------------------------------------------ optional rules ---
# "Ball gets away": a natural 20 on the pitcher's advantage roll with runners on
# -> d20 + catcher ARM; at or below the target, every runner moves up a base
# (wild pitches, passed balls, balks rolled into one).
BALL_GETS_AWAY = False
BALL_GETS_AWAY_TARGET = 10
