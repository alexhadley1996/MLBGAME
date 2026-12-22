"""Season salaries from the Lahman Baseball Database (free; covers 1995-2016).

data/salaries.csv is built from the Lahman database's Salaries table, linked to
MLB IDs through the Chadwick register. Salaries after 2016 aren't in any free
database yet; they'll come from uploads (or Baseball Reference, which is on by default).
"""
import csv
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "salaries.csv"
LAST_FREE_YEAR = 2016


@lru_cache(maxsize=1)
def _table():
    with open(PATH, encoding="utf-8") as f:
        return {(int(r["mlbam"]), int(r["year"])): float(r["salary"]) for r in csv.DictReader(f)}


def salary(mlbam, year):
    return _table().get((int(mlbam), int(year)))
