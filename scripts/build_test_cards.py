"""Build the 2026 test cards and print them with their accuracy checks.

    python scripts/build_test_cards.py
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from showdown import fixtures
from showdown.baseline import build_baseline
from showdown.engine import build_hitter_card, build_pitcher_card
from showdown.matchup import expected, stats, log5, p_hitter
from showdown.adjust import per_pa, park_neutral
from showdown.render import card_text, validation_text

league, hitters, pitchers = fixtures.load(2026)
B = build_baseline(league)

cards = {}
for s in hitters:
    cards[s.name] = (s, build_hitter_card(s, B))
for s in pitchers:
    cards[s.name] = (s, build_pitcher_card(s, B))

for name, (s, c) in cards.items():
    print("=" * 72)
    print(card_text(c))
    print()
    print(validation_text(c))
print("=" * 72)

# Head-to-head vs log5
sandy_s, sandy = cards["Sandy Alcantara"]
lg = B.league_rates
pit = park_neutral(per_pa(sandy_s.allowed), sandy_s.park)
for name in ("Gunnar Henderson", "Steven Kwan"):
    hs, h = cards[name]
    bat = park_neutral(per_pa(hs.line), hs.park)
    game = stats(expected(h["chart"], sandy["chart"], h["onbase"], sandy["control"],
                          h["mods"], sandy["mods"]))
    y = stats(log5(bat, pit, lg))
    print(f"{name} vs Sandy Alcantara (hitter wins advantage "
          f"{p_hitter(h['onbase'], sandy['control']):.0%})")
    print("            log5    game")
    for k in ("AVG", "OBP", "SLG", "K%", "BB%", "HR/650"):
        fmt = "{:8.1f}" if k == "HR/650" else "{:8.3f}"
        print(f"  {k:7}" + fmt.format(y[k]) + fmt.format(game[k]))
    print()
