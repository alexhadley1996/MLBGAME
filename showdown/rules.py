"""Table-play rules: running targets, tag-ups, productive outs, optional rules.

These don't change how cards are built, so editing them doesn't reset saved
cards (webapp/cardstore.py leaves this file and game.py out of the card
version). The rules page (webapp/templates/rules.html) says the same in words.
"""

# ------------------------------------------------------- running plays ---
# Stored from the runner's side: d20 + RUNNING (or STEAL) - ARM (+ field) >= target
# is safe, a natural 1 is out, a natural 20 is the throw getting away. At the
# table the fielder throws instead (rules page): out on 22 - target or more, field
# adjustments flipped, natural 20 out, natural 1 the throw gets away. Same odds.
TWO_OUT_BONUS = 3                  # runners go on contact
# The simulator's coach sends a runner when his chance is at least this (by outs).
SEND_BY_OUTS = {0: 0.75, 1: 0.65, 2: 0.50}
TARGETS = {
    "1st_to_3rd_on_1B": 8,
    "2nd_to_home_on_1B": 6,
    "1st_to_home_on_2B": 10,
    "double_play": 14,
}
ZONE_MOD = {
    "1st_to_3rd_on_1B": {"LF": -4, "CF": -1, "RF": 2},
    "2nd_to_home_on_1B": {"LF": -3, "CF": 0, "RF": -1},
    "1st_to_home_on_2B": {"LF": -2, "CF": 2, "RF": 0},
}

# ------------------------------------------------------------ tag-ups ---
# Caught outfield flies, fewer than two outs. The manager decides whether to
# send the runner; then the outfielder throws: d20 + OF ARM - runner's RUNNING.
# A number = "out on this throw total or more"; "auto" = he makes it; "hold".
# No natural 1 or 20. Depth comes from the chart (FB, FBm, FBd); direction
# from the spray roll (LF, LC, CF, RC, RF).
TAG_HOME = {"shallow": "hold", "medium": 19, "deep": "auto"}
TAG_THIRD = {
    "shallow": {"LF": "hold", "LC": "hold", "CF": "hold", "RC": "hold", "RF": "hold"},
    "medium":  {"LF": "hold", "LC": "hold", "CF": "hold", "RC": "hold", "RF": 15},
    "deep":    {"LF": "hold", "LC": 15, "CF": "auto", "RC": "auto", "RF": "auto"},
}
# The simulator's manager sends when the chance of making it beats these
# break-even rates (from run expectancy): ("home" or "third", outs before the play).
SEND_BREAK_EVEN = {("home", 0): 0.73, ("home", 1): 0.40, ("third", 0): 0.68, ("third", 1): 0.84}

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
