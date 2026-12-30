"""Check the dice version (no manager decisions) against real baseball and the
manager version, using the game simulator.

Dice version (showdown/rules.py): runners always try when the table gives them a
chance, with DICE_HITS and DICE_TAGS standing in for the coach; a runner on third
reads grounders with nobody out and goes on contact with one out; steal attempts
come from a d100 roll set by GREEN LIGHT (DICE_STEALS).

Real benchmarks: 2023 extra bases (PudnerSports tally), tag-ups (Kato & Yanai
2023-24; Baseball Prospectus 2000-05), grounders and steal attempts (Retrosheet
play-by-play 2021-26).
    python scripts/check_dice.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from check_tagups import run

GAMES = 20000


def pct(st, key, res, tag=""):
    n = st[key + tag]
    return 100 * st[f"{key}_{res}{tag}"] / n if n else 0.0


def summary(st):
    rows = {}
    for key, name in (("1stS", "1st to 3rd on a single"), ("2ndS", "2nd to home on a single"),
                      ("1stD", "1st to home on a double")):
        rows[name] = f"{pct(st, key, 'safe'):.1f}% made, {pct(st, key, 'out'):.1f}% out"
    for o in (0, 1):
        rows[f"Grounder, runner on 3rd, {o} out"] = (f"{pct(st, 'GB3', 'safe', f'_o{o}'):.0f}% score, "
                                                     f"{pct(st, 'GB3', 'out', f'_o{o}'):.0f}% out")
    rows["Grounder, runner on 2nd"] = f"{pct(st, 'GB2', 'safe'):.0f}% up, {pct(st, 'GB2', 'out'):.1f}% out"
    tries = st["SB2"] + st["CS2"]
    rows["Steal attempts (runner on 1st, 2nd open)"] = (f"{100 * tries / max(1, st['SBO2']):.1f}% of PAs, "
                                                        f"{100 * st['SB2'] / max(1, tries):.0f}% safe")
    rows["Runs per game"] = f"{st['R'] / (st['innings'] / 9):.2f}"
    return rows


REAL = {"1st to 3rd on a single": "30.3% made, 1.3% out", "2nd to home on a single": "60.3% made, 4.0% out",
        "1st to home on a double": "41.7% made, 2.4% out", "Grounder, runner on 3rd, 0 out": "43% score, 5% out",
        "Grounder, runner on 3rd, 1 out": "51% score, 20% out", "Grounder, runner on 2nd": "about 65% up (by fielder)",
        "Steal attempts (runner on 1st, 2nd open)": "8.2% of PAs, 76% safe (2026)", "Runs per game": "4.48"}

if __name__ == "__main__":
    man, _ = run(games=GAMES, green_light=True, policy={"mode": "manager"})
    dice, _ = run(games=GAMES, green_light=True, policy={"mode": "auto"})
    m, d = summary(man), summary(dice)
    w = max(map(len, m))
    print(f"{'':{w}}  {'Manager':24}  {'Dice':24}  Real")
    for k in m:
        print(f"{k:{w}}  {m[k]:24}  {d[k]:24}  {REAL[k]}")
