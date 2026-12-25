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
# Break-even rates for the simulator's manager (2021-24 run expectancy):
# ("home" or "third", outs before the play).
SEND_BREAK_EVEN = {("home", 0): 0.75, ("home", 1): 0.35, ("third", 0): 0.69, ("third", 1): 0.87}

# ---------------------------------------------------- productive outs ---
# (Provisional) chance a runner moves up on a ground-ball out without a double play.
GB_OUT_SCORES_FROM_3RD = 0.50
GB_OUT_2ND_TO_3RD = 0.50

# ------------------------------------------------------ optional rules ---
# "Ball gets away": a natural 20 on the pitcher's advantage roll with runners on
# -> d20 + catcher ARM; at or below the target, every runner moves up a base
# (wild pitches, passed balls, balks rolled into one).
BALL_GETS_AWAY = False
BALL_GETS_AWAY_TARGET = 10
