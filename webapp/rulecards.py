"""Rules cards: card-sized gameplay cheat sheets (four cards, front and back),
one set for the Manager version and one for the Dice version. Every number
comes from showdown/rules.py, so the cards can't drift from the rules."""
from showdown import config as C

ZONES = ("LF", "LC", "CF", "RC", "RF")
INFIELD = ("1B", "2B", "SS", "3B")
CARDS = 4


def _cell(rule, out_add=0):
    if rule == "hold":
        return "No"
    if rule == "safe":
        return "Safe"
    return f"{rule[0]}/{rule[1] + out_add}+"


def content(version):
    dice = version == "dice"
    dh = C.DICE_HITS if dice else {"out": 0, "home_nobody_out": 0, "third_two_outs": 0}
    third_out = C.DICE_TAGS["third_out"] if dice else 0
    hits = []
    for key, label in (("1st_to_3rd_on_1B", "1st to 3rd, single"), ("2nd_to_home_on_1B", "2nd home, single"),
                       ("1st_to_home_on_2B", "1st home, double")):
        r = C.HIT_THROWS[key]
        hits.append({"label": label, "safe": [r["safe"][z] for z in ZONES], "out": f"{r['out'] + dh['out']}+"})
    home_out = C.HIT_THROWS["2nd_to_home_on_1B"]["out"] + C.TWO_OUTS_HOME["out"] + dh["out"]
    tags = []
    for depth, label in (("shallow", "FB"), ("medium", "FBm"), ("deep", "FBd")):
        home = C.TAG_HOME[depth]
        tags.append({"label": label, "home": {"hold": "No", "safe": "Scores"}.get(home) if isinstance(home, str) else _cell(home),
                     "zones": [_cell(C.TAG_THIRD[depth][z], third_out) for z in ZONES]})
    gb2 = [{"safe": "Up", "hold": "No"}.get(C.GB_SECOND[p]) if isinstance(C.GB_SECOND[p], str) else _cell(C.GB_SECOND[p])
           for p in INFIELD]
    gb3 = [_cell(C.GB_THIRD[p]) for p in INFIELD]
    exits = [{"label": ("His IP " + (f"{o:+d}".replace("-", "− ").replace("+", "+ ")) if o else "His IP"),
              "cells": C.DICE_STARTER_EXIT[o]} for o in sorted(C.DICE_STARTER_EXIT)]
    return {
        "version": version, "dice": dice, "zones": ZONES, "infield": INFIELD,
        "hits": hits, "two_out_safe": C.TWO_OUTS_HOME["safe"], "two_out_out": home_out,
        "dice_home_nobody_out": -dh["home_nobody_out"], "dice_third_two_outs": -dh["third_two_outs"],
        "tags": tags, "dice_third_out": third_out,
        "gb2": gb2, "gb3": gb3, "contact_safe": C.CONTACT_PLAY["safe"], "contact_out": -C.CONTACT_PLAY["out"],
        "force_on": C.GB_FORCE_AT_SECOND, "dp_on": C.TARGETS["double_play"],
        "ifin_single": C.INFIELD_IN["single_on"], "ifin_safe": -C.INFIELD_IN["safe"], "ifin_out": -C.INFIELD_IN["out"],
        "ifin_late": C.DICE_INFIELD_IN["late_inning"], "ifin_margin": C.DICE_INFIELD_IN["early_margin"],
        "ifin_roll": C.DICE_INFIELD_IN["early_roll"],
        "steal_out": 22 - C.STEAL_TARGET, "steal_green_2nd": C.DICE_STEALS["green_2nd"],
        "steal_other_2nd": C.DICE_STEALS["other_2nd"], "steal_green_3rd": C.DICE_STEALS["green_3rd"],
        "exits": exits, "closer_lead": C.DICE_CLOSER_LEAD,
    }


def items(sets):
    """One print item per card, sets copies of the four-card set, in order."""
    return [{"n": n} for _ in range(sets) for n in range(1, CARDS + 1)]
