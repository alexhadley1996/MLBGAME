# MLBGAME — Showdown v2

A reimagined MLB Showdown with cards built from real stats: a d20 advantage
roll, a d100 outcome chart, real defense and baserunning, and the three true
outcomes built into how hitter and pitcher cards interact.

This repository holds the card engine and the data pipeline (Phase 1). The
website, card images and online play come in later phases.

## How a plate appearance works

1. **Advantage (d20):** roll d20 + pitcher's **Control**. Higher than the
   batter's **On-Base** → use the pitcher's chart; otherwise the hitter's.
2. **Outcome (d100):** read the result off that chart.
   * Hitter charts start with **BB**; pitcher charts start with **SO**.
   * **Approach** (hitters): *Contact Hitter* shrinks the pitcher's SO range
     (rolls in the cut-off part re-roll on the hitter's chart); *Swing and Miss*
     stretches it into the outs printed right after it.
   * **Command** (pitchers): *Painter* shrinks the hitter's BB range (cut-off
     rolls re-roll on the pitcher's chart); *Wild* stretches it.
   * **Power** (hitters): *Slap* shrinks the pitcher's HR range; *Slugger*
     stretches it into the deep fly balls printed right before it.
   * **Groundball / Flyball** (pitchers): shrinks or stretches the hitter's HR
     range the same way. Judged on home run rate allowed, or on fly-ball rate in
     True talent mode.
   * A re-roll reads the other chart as printed. Shrinks round down.
3. **Star plays (★):** contested balls. Roll the hitter's **spray** (d20) to
   find the fielder, then d20 + fielder **Range**: natural 1 = error,
   otherwise 11+ = out. Against average defense: 45% hit, 5% error, 50% out.
4. **E** on a hitter's chart = reached on error (an out in his stats).

## What the card numbers mean

| Rating | From | Scale |
|---|---|---|
| On-Base | wRC+ (OPS+ if missing) | 100 wRC+ = 10; every 13 points = 1 step |
| Control | FIP- (ERA- if missing) | 100 FIP- = 3; every 13 points = 1 step |
| Chart | the player's real component stats | calibrated so the card reproduces his real line vs an average opponent |
| Range | OAA (or DRS / Total Zone runs) | per full season, scaled by star chances at the position; −3 to +3 |
| Speed / Jump | sprint speed (or SB + triples), SB% | Speed 1–25; Jump −2 to +2 |
| Salary | that season's salary, 1995+ | `$6.5M` |

On-Base and Control follow overall quality. The engine only moves them one
step (the **±1 rule**) when a chart can't otherwise be built, and flags it.

Cards are **park-neutral**. Two eras are supported: **as played** (default:
judged against the player's own season) and **neutral** (converted into one
reference league). Ballpark cards add park effects back at the table.

**Regression options** (chosen when a card is built):

* **Small sample** (default): like Showdown Bot, partial seasons are blended
  toward replacement level by PA ÷ 600 (relievers: about 60 innings of batters
  faced). Full seasons are untouched.
* **As it happened:** the real line, no regression.
* **True talent:** every stat is regressed toward league average by how
  quickly it becomes reliable (FanGraphs' stabilization points), so K% and BB%
  barely move while a pitcher's home runs and hits on balls in play move a lot.
  Pitchers' home runs regress toward what their fly-ball rate predicts.

On-Base and Control are recalculated from the regressed stats.

All tunable numbers live in `showdown/config.py`.

## Running it

```bash
pip install -e ".[dev]"
python scripts/build_test_cards.py     # Gunnar Henderson, Steven Kwan, Sandy Alcantara (2026)
python scripts/level_shift_report.py   # how often the ±1 rule is needed
pytest                                 # tests
```

## Data sources

| Source | Used for | Status |
|---|---|---|
| MLB Stats API | player search, season lines, doubles/triples allowed | written, not yet run live |
| Baseball Savant | batted balls, spray, sprint speed, OAA, arm (2015+) | written, not yet run live |
| Baseball Reference | OPS+, ERA+, ROE (Baserunning & Misc.), salaries, history | written, not yet run live; requests spaced 4s+ apart and cached |
| FanGraphs | wRC+, FIP-, batted balls (2002+), park factors, wOBA weights | import of member CSV exports |

The build environment couldn't reach these sites, so the 2026 test data in
`data/fixtures/2026.json` was entered by hand. The adapters need a first live
run to confirm column names.

## Known limits (Phase 1)

* **Edges of the scale.** In a 750-card stress test of made-up players, about
  1 in 10 still needed clipping: mostly extreme contact hitters (K% under
  about 10%, whose K% can come out up to 3 points high) and pitchers already
  at Control 0. Clipped cards are flagged.
* **Pitcher HR rounding:** one slot on a pitcher's chart is worth about 4 HR
  per season.
* Not built yet: baserunning rules (steals, extra bases, double plays,
  tag-ups) and their simulation, catcher and pitcher-hold ratings, ballpark
  cards, the neutral-era reference league.
