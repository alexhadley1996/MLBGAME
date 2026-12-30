"""Plain data containers. Sources fill these; the engine reads them."""
from dataclasses import dataclass, field
from typing import Optional, Dict


@dataclass
class BattingLine:
    """Counting stats for one batter-season, or allowed by one pitcher-season."""
    PA: int
    H: int
    D: int              # doubles
    T: int              # triples
    HR: int
    BB: int             # includes intentional walks
    SO: int
    HBP: int = 0
    SF: int = 0
    SH: int = 0
    ROE: Optional[int] = None
    IFH: Optional[int] = None   # infield hits
    SB: int = 0
    CS: int = 0

    @property
    def singles(self):
        return self.H - self.D - self.T - self.HR


@dataclass
class BattedBall:
    """Share of balls in play by type (any scale; normalized when used)."""
    GB: float
    LD: float
    FB: float
    PU: float


@dataclass
class Spray:
    pull: float
    center: float
    oppo: float


@dataclass
class ParkFactors:
    """FanGraphs-style component factors, already halved (100 = neutral)."""
    single: float = 100
    double: float = 100
    triple: float = 100
    HR: float = 100
    SO: float = 100
    BB: float = 100
    GB: float = 100
    FB: float = 100
    LD: float = 100


@dataclass
class League:
    year: int
    line: BattingLine
    batted_ball: BattedBall
    woba_weights: Dict[str, float] = field(default_factory=dict)  # wBB,wHBP,w1B,w2B,w3B,wHR,wOBA,wOBAScale,R/PA
    roe_rate: Optional[float] = None
    sb_pct: Optional[float] = None
    ifh_rate_of_gb: Optional[float] = None


@dataclass
class Fielding:
    position: str
    innings: float
    oaa: Optional[float] = None     # outs above average (2016+)
    runs: Optional[float] = None    # DRS / Total Zone / dWAR runs when no OAA
    arm_mph: Optional[float] = None
    arm_pos_avg_mph: Optional[float] = None
    arm_runs: Optional[float] = None        # outfield arm runs (FanGraphs ARM / DRS)
    dp_runs: Optional[float] = None         # double-play runs (FanGraphs DPR), 2B / SS
    # catchers
    framing_runs: Optional[float] = None
    sb_against: Optional[int] = None
    cs: Optional[int] = None
    blocking_runs: Optional[float] = None
    throwing_runs: Optional[float] = None   # Savant caught-stealing runs (2016+)


@dataclass
class HitterSeason:
    name: str
    year: int
    team: str
    bats: str                        # "L", "R" or "S"
    line: BattingLine
    batted_ball: BattedBall
    spray: Optional[Spray] = None
    wrc_plus: Optional[float] = None
    ops_plus: Optional[float] = None
    park: ParkFactors = field(default_factory=ParkFactors)
    sprint_speed: Optional[float] = None
    xbt_pct: Optional[float] = None          # extra bases taken (B-Ref)
    xstats: dict = field(default_factory=dict)   # Statcast xBA / xSLG / xwOBA
    fielding: list = field(default_factory=list)
    salary: Optional[float] = None   # dollars
    notes: list = field(default_factory=list)


@dataclass
class PitcherSeason:
    name: str
    year: int
    team: str
    throws: str
    allowed: BattingLine             # opponents' batting line (PA = batters faced)
    batted_ball: BattedBall
    fip_minus: Optional[float] = None
    era_minus: Optional[float] = None
    park: ParkFactors = field(default_factory=ParkFactors)
    G: int = 0
    GS: int = 0
    IP: float = 0.0
    start_IP: float = None       # innings in his starts / in relief, from game logs (swingmen only)
    relief_IP: float = None
    sb_against: Optional[int] = None
    cs_against: Optional[int] = None
    pickoffs: Optional[int] = None
    xstats: dict = field(default_factory=dict)   # opponents' xBA / xSLG / xwOBA
    salary: Optional[float] = None
    notes: list = field(default_factory=list)
