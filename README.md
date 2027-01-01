# MLBGAME — Showdown v2

A reimagined MLB Showdown with cards built from real stats: a d20 advantage
roll, a d100 outcome chart, real defense and baserunning, and the three true
outcomes built into how hitter and pitcher cards interact.

This repository holds the card engine, the data pipeline and the website
(a private site for building cards and keeping a shared collection).
Printable card images and online play come in later phases.

**Putting the site online:** see [DEPLOY.md](DEPLOY.md).

Run it on your own computer with the built-in 2026 test data:

```bash
pip install -r requirements.txt
DATA_MODE=fixtures SETUP_CODE=test uvicorn webapp.app:app --reload
```

then open http://localhost:8000 (the setup code is `test`).

### On the site

- **Build a card**: search any player and season.
- **Seasons**: the card browser. Pick one season or *All seasons*, search by name
  (accents don't matter), filter by team and position, sort by any column.
  Check two rows to compare them.
- **Compare** (`/compare?a=<mlbam>-<year>-<hitter|pitcher>&b=...`): two cards side
  by side with their ratings, real season and chart slots lined up, the better
  number marked when both are the same kind. A hitter against a pitcher also shows
  how often each chart is used and his exact expected line in that matchup.
  Open it from any card page or the card browser.
- **Sims** (`/sims`): one game between any two teams (from any seasons with
  ready-made cards), or a whole season in the background with standings, league
  leaders, team stats and every game's box score. Games follow the Dice version
  of the rules with a DH; from 2020 on, extra innings start with a runner on 2nd.
  Teams come from real playing time in MLB's season tables (starts at each
  position, games started, relief games, saves and holds, per team), falling back
  to the cards alone if those tables can't be had. The engine is
  `showdown/sims.py` (outside the card version); team building is
  `webapp/simdata.py`; seasons run in `webapp/simjob.py`, one at a time.
- **Card colors by era**: `webapp/cardface.py` has `CARD_COLORS` (today's look,
  one row per club) and `CARD_COLOR_ERAS` (club, first and last season, the
  team's name then, name bar / strip / chart colors). A card uses the era row
  for its season, else today's row, so a 1986 Astros card is rainbow orange and
  gold and says Houston Astros, a 1994 Expos card says Montreal Expos. Both
  tables are plain rows to hand-edit; a test keeps name bars dark enough for
  white lettering and eras from overlapping.
- **Era logos** (`webapp/logos.py`): the corner logo follows the card's season too.
  `CARD_LOGO_ERAS` lists Wikimedia Commons logos by era (SVG, PNG or GIF, with
  backups to try in order); the site checks each
  file's license with Commons the first time (public domain or Creative Commons
  only), then serves it from the database (`logo_cache` table) at `/logo/<team
  id>/<season>.svg`. Seasons that match a team's look today get its current MLB
  logo, fetched once the same way. An era with no logo of its own borrows the
  closest one the team has (same color era first, then the nearest era, then
  today's). A plain badge shows only if no logo at all can be downloaded. Admin →
  "Check team logos by era" shows what each era gets and fetches them all on demand.
- **Rules**: both versions, cheat sheets, and printable rules cards.
- **How ratings work** (`/ratings`) and each card's "How this card was built".

## How a plate appearance works

1. **Advantage (d20):** roll d20 + pitcher's **Control**. Higher than the
   batter's **On-Base** → use the pitcher's chart; otherwise the hitter's.
2. **Outcome (d100):** read the result off that chart. Fly outs come in three
   depths: FB (shallow), FBm (medium) and FBd (deep), 25% / 20% / 55%.
   * Hitter charts start with **BB**; pitcher charts start with **SO**.
   * Each player has two **traits**, each blank (normal) or one of two tags:
     * Hitters, strikeouts: **CON** (Contact) shrinks the pitcher's SO range
       (cut-off rolls re-roll on the hitter's chart); **WHF** (Whiff)
       stretches it into the outs printed right after it.
     * Hitters, power: **SLG** (Slugger) adds one HR number to the pitcher's
       chart, taken from the deep fly ball right before HR (even a pitcher with
       no HR numbers gives up one); **SLAP** takes one HR number away (that roll
       re-rolls on the hitter's chart). Flat, because pitcher HR ranges are
       only a few numbers wide.
     * Pitchers, walks: **CMD** (Command) shrinks the hitter's BB range
       (cut-off rolls re-roll on the pitcher's chart); **WILD** stretches it.
     * Pitchers, home runs: **GB** (Groundball) shrinks the hitter's HR range;
       **FB** (Flyball) stretches it. Judged on home run rate allowed, or on
       fly-ball rate in True talent mode.
   * A re-roll reads the other chart as printed. Shrinks round down.
3. **Asterisk plays (*):** contested balls. Roll the hitter's **spray** (d20) to
   find the fielder, then d20 + fielder **Range**: 11+ = out, otherwise a hit (GB* and LD* singles, FB* doubles). A natural 1 is
   the hit plus an error: the batter and every runner take an extra base.
   Against average defense: 50% hit, 50% out.
4. **E** on a hitter's chart = reached on error (an out in his stats).
5. **3-2** on a pitcher's chart = full count: d20 + catcher **FRAMING**,
   11+ = strikeout, otherwise a walk. These slots come equally out of his SO
   and BB, so with an average catcher his stats don't change.

## On the bases

Steals and double plays are one d20 plus ratings. Extra bases on hits and
tag-ups use one throw with three results: the manager decides whether his
runner tries, then the outfielder throws d20 + ARM − RUNNING: at or under the
safe number he makes it, at or over the out number he's out, in between the
coach holds him up (no out). No natural 1 or 20 on those throws.

| Play | Roll | Real |
|---|---|---|
| Steal 2nd | d20 + STEAL − catcher ARM − pitcher HOLD ≥ 6 (natural 1 fails) | 77% safe |
| Steal 3rd | same, GREEN LIGHT runners only | |
| 1st to 3rd on a single | throw: safe ≤ LF 3 / LC 5 / CF 8 / RC 9 / RF 10, out 21+ | 30.3% made, 1.3% out |
| 2nd to home on a single | throw: safe ≤ LF 9 / LC 11 / CF 12 / RC 11 / RF 10, out 21+ | 60.3% made, 4.0% out |
| 1st to home on a double | throw: safe ≤ LF 4 / LC 7 / CF 10 / RC 7 / RF 4, out 21+ | 41.7% made, 2.4% out |
| Tag from 3rd | FB no tag; FBm safe ≤ 17, out 19+; FBd scores | 72.5% scored, 2.1% out |
| Tag from 2nd | FBm: RF safe ≤ 12, out 15+; FBd: LC ≤ 13 / 16+, CF ≤ 16 / 20+, RC and RF safe; otherwise no tag | LF 12% / CF 47% / RF 55% |
| Double play (grounder, runner on 1st) | d20 + middle-infield TURN − batter RUNNING ≥ 14 | |
| Grounder, runner on 1st, no DP | d20: 1-11 lead runner out at 2nd, else batter out at 1st and runners move up | 53% lead runner (2021-24) |
| Grounder, runner on 2nd not forced | infielder throws d20 + RNG − RUNNING: 1B/2B moves up; SS ≤ 11 / 19+; 3B ≤ 3 / 21+ | SS 49% up / 8% out; 3B 16% / 2% |
| Infield in (defense, provisional) | runner on 3rd, 1st empty, < 2 outs: grounder or liner outs are singles on d20 1-3; runner on 3rd safe on 6 lower, out on 2 lower | BA .366 vs .296 on grounders/short liners; scored 49% vs 63% (SIS) |
| Grounder, runner on 3rd not forced | 1B ≤ 9 / 20+, 2B ≤ 11 / 21+, SS ≤ 9 / 20+, 3B ≤ 7 / 19+; manager may go on contact (safe +2, out on 3 lower) | 0 out 43% scores / 5% out; 1 out 51% / 20% |

Two outs, runner going home: safe on 4 higher, out on 20+ (running on contact,
the coach gambles). Fitted with `scripts/check_running.py`,
`scripts/check_tagups.py` and `scripts/check_grounders.py` (real grounder numbers
counted from Retrosheet 2021-24 play-by-play), using a realistic mix of runners and arms and a
manager who tries when the 2021-24 run-expectancy table says it's worth it.

**Ready-made cards.** The admin page builds every card of a season ahead of
time, either regulars or everyone who played (pitchers' hitting cards are
left out unless asked for). Seasons queue up and build
one after another; a restart resumes the current one. 2026 and 2001 were each
queued once automatically (Dec 2026).

**Showing the work.** `/ratings` explains every rating in plain words: the
real stat it comes from, the formula and an example. Each card page also has
"How this card was built", the same math with that player's numbers, made by
`showdown/workings.py` when the card is built. It's left out of the card
version (webapp/cardstore._SKIP) because it explains numbers without changing
them; cards built before it show the breakdown once rebuilt.

**Two versions of the rules.** The Manager version leaves every call to the
players (sending runners, tag-ups, steals, the contact play, infield in,
pitching changes). The Dice version makes those calls with dice, the way an
average real manager does: runners always try when the table allows, with
DICE_HITS / DICE_TAGS standing in for the coach; a runner on third reads
grounders with nobody out and goes on contact with one out; steal attempts come
from a d100 roll set by GREEN LIGHT (DICE_STEALS, from 2025-26 Retrosheet);
starters leave by a d20 table set by IP and runs allowed (2025-26 Retrosheet,
9,718 starts). Same cards, same tables. `scripts/check_dice.py` compares both
versions with real numbers; printable one-page cheat sheets live at
`/rules/cheatsheet?v=manager` and `?v=dice`.

**Calibration:** steal success 75% (real 77%); with a realistic mix of runners
and arms, first-to-third on singles 29.8% (30.3%), second-to-home on singles
59.0% (60.3%), first-to-home on doubles 41.7% (41.7%); double plays 1.5% of PA (1.7%).
Runs come out about 4.2-4.4 per game vs 4.48 real: the game leaves out wild
pitches, passed balls, balks and errors that let runners take extra bases, and
real lineups are stacked with their best hitters at the top. An optional
"ball gets away" rule (natural 20 on the pitcher's advantage roll, checked
against the catcher's ARM) adds about 0.1 runs; it is off by default.

**Ratings:** STEAL from steal success (regressed toward what his speed predicts;
the more he ran, the more his own rate counts), GREEN LIGHT for runners who
attempted at twice the league rate, RUNNING from extra-bases-taken % and sprint
speed, HOLD from steals against, catcher ARM from caught-stealing rate plus
blocking, FRAMING from framing runs, TURN from double-play runs, outfield ARM
from arm runs or arm strength.

**Positions:** a position is listed with 200+ innings or 20%+ of his
defensive innings; every defensive rating is pulled toward average for small
samples (value × 1300 / (innings + 500)). LF, CF and RF are rated separately.

## What the card numbers mean

| Rating | From | Scale |
|---|---|---|
| On-Base | wRC+ (OPS+ if missing) | 100 wRC+ = 10; every 16 points = 1 step; range 6-18 (halves round up) |
| Control | FIP- (ERA- if missing) | 100 FIP- = 3; every 15 points = 1 step; range 0-7 |
| Chart | the player's real component stats | calibrated so the card reproduces his real line vs an average opponent |
| Range | OAA (or DRS / Total Zone runs) | per full season, scaled by asterisk chances at the position; −3 to +3 |
| Steal / Running | SB success + sprint speed / XBT% + sprint speed | Steal −3 to +5; Running −3 to +3 |
| Salary | that season's salary, 1995+ | `$6.5M` |

The 16 / 15 scale replaced 13 / 13 (5-20, 0-8) after a full-league test: every
2026 hitter against every 2026 pitcher (Retrosheet play-by-play, about 176,000
matchups) landed slightly closer to log5, 9.6 against 10.0 points of wOBA on
average, and 18 against 22 when the best and worst players meet.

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

**Close calls:** after a card is fine-tuned, any one-slot change that is nearly
as accurate (within 1.5x of the best fit) is a toss-up, and process stats pick
among them: Statcast xBA, xSLG and xwOBA (2015+), or for pitchers without
Statcast data, the home runs their fly-ball rate predicts. They only settle
toss-ups; they never override real results. The card notes when this happens.

All tunable numbers live in `showdown/config.py`.

## Running it

```bash
pip install -e ".[dev]"
python scripts/build_test_cards.py     # Gunnar Henderson, Steven Kwan, Sandy Alcantara (2026)
python scripts/level_shift_report.py   # how often the ±1 rule is needed
python scripts/calibrate_baserunning.py # simulated league vs real 2026 rates
pytest                                 # tests
```

## Data sources

Player search covers every MLB player via the Chadwick Bureau register
(`data/players.csv`, refresh with `scripts/refresh_players.py`), which also
links each player's MLB, Baseball Reference and FanGraphs IDs.

| Source | Used for | Status |
|---|---|---|
| MLB Stats API | player search, season lines, doubles/triples allowed | written, not yet run live |
| Baseball Savant | batted balls, spray, sprint speed, OAA, arm (2015+) | written, not yet run live |
| Baseball Reference | OPS+, ERA+, ROE, salaries, history, and 1988–2014 batted balls / hitter spray | on by default via curl_cffi; set `BREF_ENABLED=0` to turn off; requests spaced 4s+ apart and cached |
| FanGraphs | wRC+, FIP-, batted balls (2002+), park factors, wOBA weights | import of member CSV exports; still used when uploaded, ahead of the B-Ref fallback |
| MLB Photos / Wikimedia Commons / Openverse | card action photos matched to the card's season and team, with a per-card picker for a link or upload | live lookup, cached per player/year/team; skipped in fixture mode. Auto picks favor high-res game-action shots, inspect candidates for a clear player, and cache a gentle crop/zoom for the card window |

The build environment couldn't reach these sites, so the 2026 test data in
`data/fixtures/2026.json` was entered by hand. The adapters need a first live
run to confirm column names.

## Known limits (Phase 1)

* **Salaries after 2016.** 1995-2016 salaries come from the free Lahman
  database (`data/salaries.csv`). Later seasons need another source (an
  upload, or Baseball Reference, which is on by default).
* **Edges of the scale.** In a 750-card stress test of made-up players, about
  1 in 10 still needed clipping: mostly extreme contact hitters (K% under
  about 10%, whose K% can come out up to 3 points high) and pitchers already
  at Control 0. Clipped cards are flagged.
* **Pitcher HR rounding:** one slot on a pitcher's chart is worth about 4 HR
  per season.
* Not built yet: pickoffs, ballpark
  cards, the neutral-era reference league.
