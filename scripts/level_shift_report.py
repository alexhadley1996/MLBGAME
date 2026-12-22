"""How often does On-Base / Control have to move off its natural level?

Builds cards for a grid of made-up players (league-average except for the
dials below) against the 2026 baseline and reports shifts and accuracy.

    python scripts/level_shift_report.py
"""
import sys, itertools, statistics
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from showdown import fixtures
from showdown.baseline import build_baseline
from showdown.engine import build_hitter_card, build_pitcher_card
from showdown.models import BattingLine, HitterSeason, PitcherSeason
from showdown.adjust import per_pa

league, _, _ = fixtures.load(2026)
B = build_baseline(league)
lg = per_pa(league.line)
w = league.woba_weights
PA = 10000


def synth(k, bb, hr, babip):
    so, bbr, hrr, hbp = lg["SO"] * k, lg["BB"] * bb, lg["HR"] * hr, lg["HBP"]
    lg_bip = 1 - lg["SO"] - lg["BB"] - lg["HBP"] - lg["HR"]
    lg_hits = lg["1B"] + lg["2B"] + lg["3B"]
    bip = 1 - so - bbr - hbp - hrr
    hits = bip * lg_hits / lg_bip * babip
    f = hits / lg_hits
    r = dict(SO=so, BB=bbr, HBP=hbp, HR=hrr, **{"1B": lg["1B"] * f, "2B": lg["2B"] * f, "3B": lg["3B"] * f})
    line = BattingLine(PA=PA, H=round((hits + hrr) * PA), D=round(r["2B"] * PA),
                       T=round(r["3B"] * PA), HR=round(hrr * PA), BB=round(bbr * PA),
                       SO=round(so * PA), HBP=round(hbp * PA))
    return line, r


def woba(r):
    return sum(w[k] * r[x] for k, x in (("wBB", "BB"), ("wHBP", "HBP"), ("w1B", "1B"),
                                         ("w2B", "2B"), ("w3B", "3B"), ("wHR", "HR")))


lg_woba = woba(lg)


def wrc_plus(r):
    return ((woba(r) - lg_woba) / w["wOBAScale"] + w["R/PA"]) / w["R/PA"] * 100


def fip_rate(r):
    outs = 1 - r["BB"] - r["HBP"] - r["HR"] - r["1B"] - r["2B"] - r["3B"]
    return (13 * r["HR"] + 3 * (r["BB"] + r["HBP"]) - 2 * r["SO"]) / (outs / 3)


lg_fip_core = fip_rate(lg)
C_FIP = 4.15 - lg_fip_core   # constant so that league FIP = 4.15

hit_rows, pit_rows = [], []
for k, bb, hr, ba in itertools.product([0.4, 0.6, 0.8, 1.0, 1.25, 1.5],
                                       [0.5, 0.8, 1.0, 1.4, 2.0],
                                       [0.2, 0.6, 1.0, 1.6, 2.4],
                                       [0.88, 1.0, 1.12]):
    line, r = synth(k, bb, hr, ba)
    s = HitterSeason(name="synth", year=2026, team="X", bats="R", line=line,
                     batted_ball=league.batted_ball, wrc_plus=wrc_plus(r))
    c = build_hitter_card(s, B)
    v = c["validation"]
    hit_rows.append(dict(wrc=s.wrc_plus, natural=c["natural_onbase"], ob=c["onbase"],
                         clipped=any("impossible" in f for f in c["flags"]),
                         dOBP=abs(v["exact"]["OBP"] - v["real"]["OBP"]),
                         dSLG=abs(v["exact"]["SLG"] - v["real"]["SLG"]),
                         dK=abs(v["exact"]["K%"] - v["real"]["K%"]),
                         dwrc=abs(v["exact"]["wOBA"] - v["real"]["wOBA"]) / w["wOBAScale"] / w["R/PA"] * 100,
                         dials=(k, bb, hr, ba)))

for k, bb, hr, ba in itertools.product([0.6, 0.8, 1.0, 1.3, 1.7],
                                       [0.5, 0.8, 1.0, 1.4, 1.8],
                                       [0.4, 0.7, 1.0, 1.4],
                                       [0.9, 1.0, 1.1]):
    line, r = synth(k, bb, hr, ba)
    fipm = (fip_rate(r) + C_FIP) / 4.15 * 100
    s = PitcherSeason(name="synth", year=2026, team="X", throws="R", allowed=line,
                      batted_ball=league.batted_ball, fip_minus=fipm, G=30, GS=30, IP=180)
    c = build_pitcher_card(s, B)
    v = c["validation"]
    pit_rows.append(dict(fipm=fipm, natural=c["natural_control"], ctrl=c["control"],
                         clipped=any("impossible" in f for f in c["flags"]),
                         dOBP=abs(v["exact"]["OBP"] - v["real"]["OBP"]),
                         dSLG=abs(v["exact"]["SLG"] - v["real"]["SLG"]),
                         dK=abs(v["exact"]["K%"] - v["real"]["K%"]),
                         dials=(k, bb, hr, ba)))


def summary(rows, lvl, nat, label, metric):
    n = len(rows)
    moved = [r for r in rows if r[lvl] != r[nat]]
    clipped = [r for r in rows if r["clipped"]]
    print(f"{label}: {n} cards, {metric} range {min(r[metric] for r in rows):.0f}"
          f" to {max(r[metric] for r in rows):.0f}")
    print(f"  moved +/-1: {len(moved)} ({len(moved) / n:.0%})"
          f"   still impossible after moving (clipped): {len(clipped)} ({len(clipped) / n:.0%})")
    for key, scale, unit in (("dOBP", 1000, "pts"), ("dSLG", 1000, "pts"), ("dK", 100, "pts")):
        vals = [r[key] * scale for r in rows]
        print(f"  {key[1:]:4} miss: avg {statistics.mean(vals):.1f} {unit}, worst {max(vals):.1f}")
    if "dwrc" in rows[0]:
        vals = [r["dwrc"] for r in rows]
        print(f"  wRC+ miss: avg {statistics.mean(vals):.1f}, worst {max(vals):.1f}")
    if moved:
        print("  examples of moved players (K, BB, HR, BABIP multipliers):")
        for r in moved[:6]:
            print(f"    {r['dials']}  natural {r[nat]} -> {r[lvl]}{'  (clipped)' if r['clipped'] else ''}")


summary(hit_rows, "ob", "natural", "HITTERS", "wrc")
print()
summary(pit_rows, "ctrl", "natural", "PITCHERS", "fipm")
