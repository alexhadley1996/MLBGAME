"""Full games and whole seasons between real team-seasons, under the Dice version
of the rules (nobody is there to make the calls).

A team is built from its players' cards and how much each one really played:
  - lineups by position from real starts at each position (playing time spread
    over the season the way it really was), batting order by card quality;
  - starters by real games started, on four days' rest; relievers by real relief
    appearances, never three days running; the closer is the saves leader.
Inside a game every rule is the Dice version: starters leave by the exit table,
relievers pitch their IP and hand over to the next in the bullpen order, the
closer takes the 9th with a 1-3 run lead, fatigue lowers Control, infield in by
the dice rule. Every game uses a DH. From 2020 on, extra innings start with a
runner on second, as in real regular-season games.
"""
import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import config as C
from .game import Batter, Pitcher, Defense, Sim

POSITIONS = ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"]
FILL_ORDER = ["C", "SS", "2B", "CF", "3B", "RF", "LF", "1B", "DH"]   # scarcest first
OUT_OF_POSITION = -2         # Range for a fielder playing where his card has no rating
ORDER_SLOTS = [2, 4, 1, 3, 5, 6, 7, 8, 9]   # best hitter bats 2nd, next 4th, then 1st, 3rd ... (The Book)
GHOST_RUNNER_FROM = 2020     # MLB regular seasons: runner on second in extra innings
STARTER_REST = 5             # a starter can start again in his team's 5th game after (four days' rest)
HITS = ("1B", "2B", "3B", "HR")
PA_PER_START = 4.2           # plate appearances per start, to turn PA into DH starts


# ----------------------------------------------------------- the players ---
def batter_from(card, mlbam):
    b = Batter(card.get("name", ""), card["chart"], card["onbase"], dict(card.get("mods") or {}),
               card.get("bats") or "R", [tuple(z) for z in card.get("spray") or []] or None,
               card.get("steal") or 0, card.get("running") or 0, bool(card.get("green_light")))
    b.mlbam, b.card, b.hand = int(mlbam), card, card.get("bats") or "R"
    return b


def pitcher_from(card, mlbam):
    p = Pitcher(card.get("name", ""), card["chart"], card["control"], dict(card.get("mods") or {}),
                card.get("hold") or 0)
    p.mlbam, p.card = int(mlbam), card
    p.ip = int(card.get("ip") or (6 if card.get("role") == "SP" else 1))
    p.reliever = p.ip <= 2
    p.throws = card.get("throws") or "R"
    return p


def woba(card):
    return ((card.get("validation") or {}).get("real") or {}).get("wOBA") or 0.0


def defense_for(lineup):
    """Defense from the nine in the field: [(batter, pos)]."""
    d = Defense()
    for b, pos in lineup:
        if pos == "DH":
            continue
        rating = next((x for x in b.card.get("defense") or [] if x.get("pos") == pos), None)
        if rating is None:
            d.range[pos] = OUT_OF_POSITION
            continue
        d.range[pos] = rating.get("range", 0) or 0
        if pos in ("LF", "CF", "RF"):
            d.arm[pos] = rating.get("arm", 0) or 0
        if pos in ("2B", "SS"):
            d.turn[pos] = rating.get("turn", 0) or 0
        if pos == "C":
            d.framing = rating.get("framing", 0) or 0
            d.run_game = rating.get("run_game", 0) or 0
    return d


def batting_order(nine):
    """[(batter, pos)] in batting order: best hitters 2nd, 4th, 1st, 3rd, 5th ..."""
    ranked = sorted(nine, key=lambda bp: -woba(bp[0].card))
    slots = [None] * 9
    for rank, bp in enumerate(ranked):
        slots[ORDER_SLOTS[rank] - 1] = bp
    return slots


# ------------------------------------------------------------- the team ---
@dataclass
class Team:
    """One team-season: cards plus real playing time.

    hitters: {mlbam: {"card", "starts": {pos: real starts}}}
    pitchers: {mlbam: {"card", "gs", "relief", "sv", "hld"}}
    games: real team games (shares are starts / games)."""
    abbr: str
    year: int
    name: str = ""
    league: str = ""
    division: str = ""
    games: int = 162
    hitters: dict = field(default_factory=dict)
    pitchers: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    def label(self):
        return f"{self.year} {self.name or self.abbr}"

    # how much each player should have played by a point in the season
    def share(self, mlbam, pos):
        return self.hitters[mlbam]["starts"].get(pos, 0) / max(1, self.games)

    def closer_id(self):
        relief = [m for m, p in self.pitchers.items() if p["relief"] > 0]
        if not relief:
            return None
        return max(relief, key=lambda m: (self.pitchers[m]["sv"], self.pitchers[m]["hld"],
                                          self.pitchers[m]["card"].get("control", 0), self.pitchers[m]["relief"]))


@dataclass
class Usage:
    """Running season totals the lineup and pitching choices are made from."""
    played: int = 0
    starts: Counter = field(default_factory=Counter)          # (mlbam, pos) -> starts
    gs: Counter = field(default_factory=Counter)
    relief: Counter = field(default_factory=Counter)
    last_start: dict = field(default_factory=dict)            # mlbam -> team game number
    pitched: dict = field(default_factory=dict)               # mlbam -> set of team game numbers


def pick_lineup(team, usage=None):
    """Nine (mlbam, pos) for today's game, spreading starts the way they really went.
    With no usage (a one-off game), each spot goes to the player who started there most."""
    usage = usage or Usage()
    g = usage.played + 1
    used, picks = set(), {}
    for pos in FILL_ORDER:
        cands = [m for m in team.hitters if m not in used and team.hitters[m]["starts"].get(pos, 0) > 0]
        if cands:
            m = max(cands, key=lambda m: (team.share(m, pos) * g - usage.starts[(m, pos)], team.share(m, pos)))
        else:
            rest = [m for m in team.hitters if m not in used]
            if not rest:
                continue
            if pos == "DH":           # best bat left
                m = max(rest, key=lambda m: woba(team.hitters[m]["card"]))
            else:                     # whoever played there most, else whoever played most
                m = max(rest, key=lambda m: (_innings_at(team.hitters[m]["card"], pos),
                                             sum(team.hitters[m]["starts"].values())))
        picks[pos] = m
        used.add(m)
    return [(m, pos) for pos, m in picks.items()]


def _innings_at(card, pos):
    return next((x.get("innings", 0) or 0 for x in card.get("defense") or [] if x.get("pos") == pos), 0)


def pick_starter(team, usage=None):
    usage = usage or Usage()
    g = usage.played + 1
    sp = [m for m, p in team.pitchers.items() if p["gs"] > 0]
    if not sp:
        sp = list(team.pitchers)
    rested = [m for m in sp if g - usage.last_start.get(m, -99) >= STARTER_REST] or sp
    return max(rested, key=lambda m: (team.pitchers[m]["gs"] / max(1, team.games) * g - usage.gs[m],
                                      team.pitchers[m]["gs"]))


def pick_bullpen(team, starter, usage=None):
    """(bullpen order, closer) for today, set before the game like the Dice rules say.

    Middle relievers furthest behind their real workload cover the innings after
    the starter's IP through the 7th; then the best-rested setup man for the 8th;
    then everyone else, in case it goes long."""
    usage = usage or Usage()
    g = usage.played + 1

    def rested(m):
        days = usage.pitched.get(m, set())
        return not (g - 1 in days and g - 2 in days)          # never three days running

    def need(m):
        return team.pitchers[m]["relief"] / max(1, team.games) * g - usage.relief[m]

    def leverage(m):
        p = team.pitchers[m]
        return (p["hld"] + p["sv"], p["card"].get("control", 0))

    closer = team.closer_id()
    if closer is not None and (closer == starter or not rested(closer)):
        closer = None
    pen = [m for m, p in team.pitchers.items() if p["relief"] > 0 and m not in (starter, closer)]
    pen = [m for m in pen if rested(m)] or pen
    if not pen:                                   # no relievers: the starters who aren't pitching
        pen = [m for m in team.pitchers if m not in (starter, closer)]
    late = [m for m in pen if leverage(m)[0] > 0 and need(m) > -3]     # not ahead of his real workload
    setup = max(late, key=leverage) if late else None
    middle = sorted((m for m in pen if m != setup), key=lambda m: -need(m))
    sp = team.pitchers.get(starter)
    cover = max(0, 7 - int((sp or {}).get("card", {}).get("ip") or 5))
    order, innings = [], 0
    while middle and innings < cover:
        m = middle.pop(0)
        order.append(m)
        innings += max(1, int(team.pitchers[m]["card"].get("ip") or 1))
    if setup is not None:
        order.append(setup)
    return order + middle, closer


def plan_game(team, usage=None):
    """Everything a game needs from one side, as ids: lineup, starter, bullpen, closer."""
    starter = pick_starter(team, usage)
    order, closer = pick_bullpen(team, starter, usage)
    return {"lineup": pick_lineup(team, usage), "starter": starter, "bullpen": order, "closer": closer}


# --------------------------------------------------------- inside a game ---
class Arm:
    """A pitcher in today's game and his line."""

    def __init__(self, p, starter=False):
        self.p = p
        self.base = p.control
        self.starter = starter
        self.innings = 0          # innings he has started
        self.bf = 0
        self.runs_while_in = 0
        self.lead_in = None       # his team's lead when he came in
        self.line = Counter()     # outs, h, r, bb, hbp, so, hr, bf

    def control_now(self):
        """Control after fatigue (Dice and Manager versions alike)."""
        tto = self.bf // 9 + 1
        if self.p.reliever:
            pen = 3 * max(0, self.innings - self.p.ip) + 3 * max(0, tto - 1)
        else:
            pen = max(max(0, self.innings - self.p.ip), max(0, tto - 2))
        return self.base - pen


class Side:
    def __init__(self, team, plan, cards):
        """cards: {("hitter"|"pitcher", mlbam): card}."""
        self.team = team
        nine = [(batter_from(cards[("hitter", m)], m), pos) for m, pos in plan["lineup"]]
        self.order = batting_order(nine)
        self.lineup = [b for b, _ in self.order]
        self.defense = defense_for(self.order)
        self.ix = 0
        self.arm = Arm(pitcher_from(cards[("pitcher", plan["starter"])], plan["starter"]), starter=True)
        self.arms = [self.arm]
        self.bullpen = [pitcher_from(cards[("pitcher", m)], m) for m in plan["bullpen"] if ("pitcher", m) in cards]
        self.closer = (pitcher_from(cards[("pitcher", plan["closer"])], plan["closer"])
                       if plan.get("closer") and ("pitcher", plan["closer"]) in cards else None)
        self.starter_done = False
        self.bat = {id(b): Counter() for b in self.lineup}
        self.runs = 0
        self.hits = 0
        self.errors = 0
        self.line = []

    def bring_in(self, p, lead):
        self.arm = Arm(p)
        self.arm.lead_in = lead
        self.arms.append(self.arm)


class Game:
    def __init__(self, away, home, seed=1, year=None, max_innings=30):
        """away, home: Side. year decides the extra-innings runner (home team's season)."""
        self.away, self.home = away, home
        self.sim = Sim(away.lineup, away.arm.p, home.defense, seed=seed, policy={"mode": "auto"})
        self.rng = self.sim.rng
        self.year = year or home.team.year
        self.max_innings = max_innings
        self.resp = {}            # id(runner) -> Arm charged if he scores
        self.leader = None        # (side, pitcher of record, losing Arm) for the last lead change
        self.scoring = []
        self.over = False
        self.inning = 0

    # --------------------------------------------------------- pitching ---
    def _changes(self, fld, bat, inning):
        """Before a half-inning: the Dice version's pitching changes for the fielding side."""
        lead = fld.runs - bat.runs
        if (inning == 9 and fld.closer and C.DICE_CLOSER_LEAD[0] <= lead <= C.DICE_CLOSER_LEAD[1]
                and fld.arm.p is not fld.closer):
            fld.bring_in(fld.closer, lead)
            fld.closer = None
            return
        a = fld.arm
        due = fld.starter_done if a.starter else a.innings >= a.p.ip
        if due and fld.bullpen:
            fld.bring_in(fld.bullpen.pop(0), lead)

    def _starter_check(self, fld):
        """End of an inning the starter finished: does he pitch the next one?"""
        a = fld.arm
        if not a.starter or fld.starter_done:
            return
        past = a.innings - a.p.ip
        if past >= 2:
            fld.starter_done = True
        elif past >= -2:
            runs = a.runs_while_in
            need = C.DICE_STARTER_EXIT[past][0 if runs <= 1 else 1 if runs <= 3 else 2]
            fld.starter_done = self.rng.randint(1, 20) > need

    # ---------------------------------------------------------- batting ---
    def _infield_in(self, fld, bat, bases, outs, inning):
        if not (bases[2] and not bases[0] and outs < 2):
            return False
        r = C.DICE_INFIELD_IN
        margin = fld.runs - bat.runs
        if inning >= r["late_inning"]:
            return margin in (0, 1)              # the runner on 3rd ties it or puts them ahead
        return abs(margin) <= r["early_margin"] and self.rng.randint(1, 20) <= r["early_roll"][outs]

    def _score(self, bat, fld, runner, desc):
        before = bat.runs - fld.runs
        bat.runs += 1
        arm = self.resp.get(id(runner)) or fld.arm
        arm.line["r"] += 1
        fld.arm.runs_while_in += 1
        rl = bat.bat.get(id(runner))
        if rl is not None:
            rl["r"] += 1
        if before == 0:                          # this run puts them ahead
            self.leader = (bat, bat.arm, arm)

    def half(self, inning, top):
        bat, fld = (self.away, self.home) if top else (self.home, self.away)
        sim = self.sim
        self._changes(fld, bat, inning)
        arm = fld.arm
        arm.innings += 1
        sim.d = fld.defense
        bases, outs, runs0 = [None, None, None], 0, bat.runs
        if inning > 9 and self.year >= GHOST_RUNNER_FROM:
            runner = bat.lineup[(bat.ix - 1) % 9]
            bases[1] = runner
            self.resp[id(runner)] = arm
        while outs < 3:
            sim.p = arm.p
            arm.p.control = arm.control_now()
            sim.steal_events.clear()
            before = outs
            bases, outs = sim.try_steals(bases, outs)
            for runner, base, safe in sim.steal_events:
                rl = bat.bat.get(id(runner))
                if rl is not None:
                    rl["sb" if safe else "cs"] += 1
            arm.line["outs"] += outs - before
            if outs >= 3:
                break
            b = bat.lineup[bat.ix % 9]
            bat.ix += 1
            if b.hand == "S":
                b.bats = "L" if arm.p.throws == "R" else "R"
            ifin = self._infield_in(fld, bat, bases, outs, inning)
            arm.p.control = arm.control_now()
            arm.bf += 1
            before = outs
            bases, outs, scored = sim.play(b, bases, outs, ifin)
            self._record(b, bat, fld, arm, sim.last, scored, outs - before, inning, top, bases)
            if not top and inning >= 9 and self.home.runs > self.away.runs:
                self.over = True                 # walk-off
                break
        bat.line.append(bat.runs - runs0)
        if outs >= 3:
            self._starter_check(fld)

    def _record(self, b, bat, fld, arm, last, scored, outs_made, inning, top, bases):
        t = last["type"]
        self.resp[id(b)] = arm                   # if he gets on and scores, it's this pitcher's run
        bl = bat.bat[id(b)]
        al = arm.line
        bl["pa"] += 1
        al["bf"] += 1
        al["outs"] += outs_made
        if t == "BB":
            bl["bb"] += 1
            al["bb"] += 1
        elif t == "HBP":
            bl["hbp"] += 1
            al["hbp"] += 1
        elif last.get("sf"):
            bl["sf"] += 1
        else:
            bl["ab"] += 1
        if t == "SO":
            bl["so"] += 1
            al["so"] += 1
        if t in HITS:
            bl["h"] += 1
            bl[t] += 1
            al["h"] += 1
            bat.hits += 1
            if t == "HR":
                al["hr"] += 1
        if t == "E" or last.get("error"):
            fld.errors += 1
        for runner in scored:
            self._score(bat, fld, runner, t)
        rbi = 0 if (t == "E" or last.get("gdp")) else len(scored) - last.get("wild_pitch", 0)
        bl["rbi"] += max(0, rbi)
        if scored:
            words = {"1B": "single", "2B": "double", "3B": "triple", "HR": "home run", "BB": "walk",
                     "HBP": "hit by pitch", "E": "reached on an error", "SO": "strikeout",
                     "GB out": "groundout", "LD out": "lineout", "PU out": "popout"}
            if last.get("wild_pitch") and len(scored) == last["wild_pitch"]:
                what = "a ball got away"
            elif last.get("sf"):
                what = "sacrifice fly"
            elif last.get("gdp"):
                what = "double play"
            else:
                what = words.get(t, "flyout" if t.startswith("FB") else "out")
            self.scoring.append({"inning": inning, "top": top, "batter": b.name, "what": what,
                                 "runs": len(scored), "score": (self.away.runs, self.home.runs)})

    # ------------------------------------------------------------- play ---
    def play(self):
        inning = 0
        while not self.over:
            inning += 1
            self.half(inning, True)
            if inning >= 9 and self.home.runs > self.away.runs:
                self.home.line.append(None)       # bottom half not needed
                break
            self.half(inning, False)
            if self.over:
                break
            if inning >= 9 and self.home.runs != self.away.runs:
                break
            if inning >= self.max_innings:
                break                              # a tie after this many: call it
        self.inning = inning
        return self.result()

    def decisions(self):
        if self.away.runs == self.home.runs:
            return None, None, None
        win, lose = (self.away, self.home) if self.away.runs > self.home.runs else (self.home, self.away)
        side, wp, lp = self.leader if self.leader and self.leader[0] is win else (win, win.arms[0], lose.arms[0])
        if wp.starter and wp.line["outs"] < 15:          # a starter needs five innings for the win
            relief = win.arms[1:]
            if relief:                                   # the most effective reliever
                wp = max(relief, key=lambda a: (a.line["outs"] - 3 * a.line["r"], -win.arms.index(a)))
        sv = None
        fin = win.arm
        if fin is not wp and not fin.starter and fin.lead_in is not None and fin.lead_in > 0:
            if fin.lead_in <= 3 or fin.line["outs"] >= 9:
                sv = fin
        return wp, lp, sv

    def result(self):
        wp, lp, sv = self.decisions()

        def side_box(s):
            batting = []
            for b, pos in s.order:
                ln = s.bat[id(b)]
                batting.append({"mlbam": b.mlbam, "name": b.name, "pos": pos, **{k: ln[k] for k in (
                    "pa", "ab", "r", "h", "1B", "2B", "3B", "HR", "rbi", "bb", "hbp", "so", "sb", "cs", "sf")}})
            pitching = []
            for a in s.arms:
                dec = "W" if a is wp else "L" if a is lp else "S" if a is sv else ""
                pitching.append({"mlbam": a.p.mlbam, "name": a.p.name, "starter": a.starter, "dec": dec,
                                 **{k: a.line[k] for k in ("outs", "bf", "h", "r", "bb", "hbp", "so", "hr")}})
            return {"abbr": s.team.abbr, "year": s.team.year, "name": s.team.name, "label": s.team.label(),
                    "runs": s.runs, "hits": s.hits, "errors": s.errors, "line": s.line,
                    "batting": batting, "pitching": pitching}

        return {"away": side_box(self.away), "home": side_box(self.home), "innings": self.inning,
                "walkoff": self.over, "scoring": self.scoring,
                "ghost_runner": self.year >= GHOST_RUNNER_FROM}


def play_game(away_team, home_team, away_plan, home_plan, cards, seed=1, year=None, home_cards=None):
    """One game. home_cards: the home side's cards when the teams are from different seasons."""
    g = Game(Side(away_team, away_plan, cards), Side(home_team, home_plan, home_cards or cards),
             seed=seed, year=year)
    return g.play()


def ip_text(outs):
    return f"{outs // 3}.{outs % 3}"


# ------------------------------------------------------------- schedule ---
def era_totals(year, games, n_div, n_league, n_inter):
    """(division, rest of league, other league) games per team, by the real format of that era."""
    inter = 0 if year < 1997 or not n_inter else 46 if year >= 2023 else 20 if year >= 2013 else 18
    inter = round(inter * games / 162)
    rest = games - inter
    # games against each division rival for every game against another team in the league
    per_div = 2.03 if year >= 2023 else 2.88 if year >= 2013 else 2.5
    if not n_div:
        return 0, rest, inter
    if not n_league:
        return rest, 0, inter
    div = rest * per_div * n_div / (per_div * n_div + n_league)
    return div, rest - div, inter


def make_schedule(teams, games, year, seed=1):
    """[(day, away abbr, home abbr)]: every team plays `games` games, with opponents
    in the real proportions for that era (division, league, interleague), spread over
    the season. Not the real day-by-day schedule."""
    rng = random.Random(seed)
    abbrs = [t.abbr for t in teams]
    info = {t.abbr: t for t in teams}
    target = defaultdict(float)
    for t in teams:
        div = [o for o in abbrs if o != t.abbr and info[o].league == t.league and info[o].division == t.division]
        lg = [o for o in abbrs if o != t.abbr and info[o].league == t.league and o not in div]
        inter = [o for o in abbrs if info[o].league != t.league]
        d_tot, l_tot, i_tot = era_totals(year, games, len(div), len(lg), len(inter))
        for group, total in ((div, d_tot), (lg, l_tot), (inter, i_tot)):
            for o in group:
                target[(t.abbr, o)] += total / len(group) / 2
                target[(o, t.abbr)] += total / len(group) / 2
    played, home_n, met = Counter(), Counter(), Counter()
    out, day = [], 0
    while any(played[a] < games for a in abbrs) and day < games * 3:
        day += 1
        free = [a for a in abbrs if played[a] < games]
        rng.shuffle(free)
        free.sort(key=lambda a: played[a])
        taken = set()
        for a in free:
            if a in taken:
                continue
            opts = [o for o in free if o != a and o not in taken]
            if not opts:
                continue
            weights = [max(0.02, target[(a, o)] - met[frozenset((a, o))]) for o in opts]
            o = rng.choices(opts, weights)[0]
            taken |= {a, o}
            home, away = (a, o) if home_n[a] < home_n[o] or (home_n[a] == home_n[o] and rng.random() < 0.5) else (o, a)
            home_n[home] += 1
            played[a] += 1
            played[o] += 1
            met[frozenset((a, o))] += 1
            out.append((day, away, home))
    return out


# --------------------------------------------------------------- season ---
class Season:
    """A whole season among `teams` (all the same year)."""

    def __init__(self, teams, cards, games=162, seed=1, progress=None):
        self.teams = {t.abbr: t for t in teams}
        self.cards = cards
        self.games = games
        self.seed = seed
        self.year = teams[0].year if teams else 2026
        self.progress = progress or (lambda done, total: None)
        self.usage = {t.abbr: Usage() for t in teams}
        self.standings = {t.abbr: Counter() for t in teams}
        self.batting = defaultdict(Counter)      # (abbr, mlbam) -> season line
        self.pitching = defaultdict(Counter)
        self.names = {}
        self.log = []

    def run(self):
        sched = make_schedule(list(self.teams.values()), self.games, self.year, self.seed)
        for n, (day, away, home) in enumerate(sched):
            plans = {}
            for abbr in (away, home):
                plans[abbr] = plan_game(self.teams[abbr], self.usage[abbr])
            seed = self.seed * 100003 + n
            box = play_game(self.teams[away], self.teams[home], plans[away], plans[home], self.cards, seed=seed)
            self._tally(n, day, box, plans)
            if n % 25 == 0:
                self.progress(n, len(sched))
        self.progress(len(sched), len(sched))
        return self.summary()

    def _tally(self, n, day, box, plans):
        a, h = box["away"], box["home"]
        for side, opp, home in ((a, h, False), (h, a, True)):
            st = self.standings[side["abbr"]]
            won = side["runs"] > opp["runs"]
            st["W" if won else "L"] += 1
            st["RS"] += side["runs"]
            st["RA"] += opp["runs"]
            st[("HW" if won else "HL") if home else ("AW" if won else "AL")] += 1
            u = self.usage[side["abbr"]]
            u.played += 1
            plan = plans[side["abbr"]]
            for m, pos in plan["lineup"]:
                u.starts[(m, pos)] += 1
            for i, p in enumerate(side["pitching"]):
                m = p["mlbam"]
                u.pitched.setdefault(m, set()).add(u.played)
                if i == 0:
                    u.gs[m] += 1
                    u.last_start[m] = u.played
                else:
                    u.relief[m] += 1
            for line in side["batting"]:
                key = (side["abbr"], line["mlbam"])
                self.names[("hitter", line["mlbam"])] = line["name"]
                tot = self.batting[key]
                tot["g"] += 1
                for k, v in line.items():
                    if isinstance(v, int) and k != "mlbam":
                        tot[k] += v
            for i, p in enumerate(side["pitching"]):
                key = (side["abbr"], p["mlbam"])
                self.names[("pitcher", p["mlbam"])] = p["name"]
                tot = self.pitching[key]
                tot["g"] += 1
                tot["gs"] += i == 0
                for k in ("outs", "bf", "h", "r", "bb", "hbp", "so", "hr"):
                    tot[k] += p[k]
                if p["dec"]:
                    tot[p["dec"]] += 1
        dec = {d: next((p["name"] for s in (a, h) for p in s["pitching"] if p["dec"] == d), "")
               for d in ("W", "L", "S")}
        self.log.append({"n": n, "day": day, "away": a["abbr"], "home": h["abbr"], "ar": a["runs"], "hr": h["runs"],
                         "inn": box["innings"], **dec,
                         "plan": {a["abbr"]: plans[a["abbr"]], h["abbr"]: plans[h["abbr"]]}})

    def summary(self):
        teams = []
        for abbr, t in self.teams.items():
            st = self.standings[abbr]
            teams.append({"abbr": abbr, "name": t.name, "league": t.league, "division": t.division,
                          **{k: st[k] for k in ("W", "L", "RS", "RA", "HW", "HL", "AW", "AL")}})
        bat = [{"abbr": k[0], "mlbam": k[1], "name": self.names.get(("hitter", k[1]), ""), **v}
               for k, v in self.batting.items()]
        pit = [{"abbr": k[0], "mlbam": k[1], "name": self.names.get(("pitcher", k[1]), ""), **v}
               for k, v in self.pitching.items()]
        return {"year": self.year, "games": self.games, "seed": self.seed, "teams": teams,
                "batting": bat, "pitching": pit, "log": self.log}


# ------------------------------------------------------------ the stats ---
def slash(line):
    ab, h = line.get("ab", 0), line.get("h", 0)
    pa = line.get("pa", 0)
    ob = h + line.get("bb", 0) + line.get("hbp", 0)
    obp_den = ab + line.get("bb", 0) + line.get("hbp", 0) + line.get("sf", 0)
    tb = line.get("1B", 0) + 2 * line.get("2B", 0) + 3 * line.get("3B", 0) + 4 * line.get("HR", 0)
    avg = h / ab if ab else 0.0
    obp = ob / obp_den if obp_den else 0.0
    slg = tb / ab if ab else 0.0
    return {"pa": pa, "avg": avg, "obp": obp, "slg": slg, "ops": obp + slg}


def era(line):
    return line.get("r", 0) * 27 / line["outs"] if line.get("outs") else 0.0


def whip(line):
    return (line.get("h", 0) + line.get("bb", 0)) * 3 / line["outs"] if line.get("outs") else 0.0


def leaders(summary, n=10):
    """League leaders: rate stats need 3.1 PA or 1 inning per team game."""
    g = summary["games"]
    bat = summary["batting"]
    pit = summary["pitching"]
    for b in bat:
        b.update(slash(b))
    for p in pit:
        p["era"], p["whip"] = era(p), whip(p)
    qb = [b for b in bat if b["pa"] >= 3.1 * g]
    qp = [p for p in pit if p.get("outs", 0) >= 3 * g]

    def top(rows, key, reverse=True, fmt=None):
        rows = sorted(rows, key=lambda r: r.get(key, 0), reverse=reverse)[:n]
        return [{"name": r["name"], "abbr": r["abbr"], "mlbam": r["mlbam"], "value": r.get(key, 0)} for r in rows]

    return {
        "batting": [("AVG", top(qb, "avg"), "rate"), ("HR", top(bat, "HR"), "int"), ("RBI", top(bat, "rbi"), "int"),
                    ("OBP", top(qb, "obp"), "rate"), ("SLG", top(qb, "slg"), "rate"), ("OPS", top(qb, "ops"), "rate"),
                    ("H", top(bat, "h"), "int"), ("SB", top(bat, "sb"), "int")],
        "pitching": [("W", top(pit, "W"), "int"), ("ERA", top(qp, "era", reverse=False), "era"),
                     ("SO", top(pit, "so"), "int"), ("SV", top(pit, "S"), "int"),
                     ("WHIP", top(qp, "whip", reverse=False), "era"), ("IP", top(pit, "outs"), "ip")],
    }


def standings(summary):
    """[(league, division, [team rows with pct and games back])]."""
    groups = defaultdict(list)
    for t in summary["teams"]:
        groups[(t["league"] or "", t["division"] or "")].append(dict(t))
    out = []
    for (lg, dv), rows in sorted(groups.items()):
        rows.sort(key=lambda r: (-(r["W"] - r["L"]), -(r["RS"] - r["RA"])))
        lead = rows[0]
        for r in rows:
            gp = r["W"] + r["L"]
            r["pct"] = r["W"] / gp if gp else 0.0
            r["gb"] = ((lead["W"] - r["W"]) + (r["L"] - lead["L"])) / 2
            r["diff"] = r["RS"] - r["RA"]
        out.append((lg, dv, rows))
    return out
