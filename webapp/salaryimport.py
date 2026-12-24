"""Season salaries for years the bundled Lahman file doesn't cover (2017 on).

Upload a CSV in the same shape as data/salaries.csv:

    mlbam,year,salary
    669203,2026,35000000

Salaries may be written with $ and commas ("$35,000,000"). A row for a player and
season that's already uploaded replaces it. The bundled Lahman salaries
(1995-2016) still come first; uploads fill in everything else.

Cards pick the salary up through showdown.salaries.salary(), which install()
extends with the uploaded table. (The engine's own files stay untouched so the
cards already saved aren't retired.) Cards saved before their salary was
uploaded get it filled in by the import.
"""
import csv
import io

from showdown import salaries as lahman
from showdown.ratings import salary_text

from . import db

COLUMNS = {"mlbam": ("mlbam", "mlbam_id", "mlb_id", "player_id"), "year": ("year", "season", "yearid"),
           "salary": ("salary", "salary_usd", "amount")}
STALE_FLAGS = ("salary not available yet for seasons after 2016",)


def _col(header, name):
    low = {(h or "").strip().lower().lstrip("\ufeff"): h for h in header}
    for k in COLUMNS[name]:
        if k in low:
            return low[k]
    return None


def _money(v):
    v = (v or "").strip().replace("$", "").replace(",", "").replace(" ", "")
    return float(v) if v else None


def parse(text):
    """(rows [(mlbam, year, salary)], problems [str], duplicates n)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    header = reader.fieldnames or []
    cols = {n: _col(header, n) for n in COLUMNS}
    missing = [n for n, c in cols.items() if not c]
    if missing:
        raise ValueError(f"The CSV needs columns mlbam, year and salary (missing: {', '.join(missing)}).")
    seen, problems, dups = {}, [], 0
    for i, r in enumerate(reader, 2):
        try:
            m, y = int(float(r[cols["mlbam"]])), int(float(r[cols["year"]]))
            sal = _money(r[cols["salary"]])
        except (TypeError, ValueError):
            problems.append(f"line {i}: needs numbers for mlbam, year and salary")
            continue
        if sal is None or sal <= 0:
            problems.append(f"line {i}: no salary")
            continue
        if not 1871 <= y <= 2100:
            problems.append(f"line {i}: year {y} looks wrong")
            continue
        if (m, y) in seen:
            dups += 1                    # the later line wins
        seen[(m, y)] = sal
    return [(m, y, s) for (m, y), s in seen.items()], problems, dups


def import_text(text):
    rows, problems, dups = parse(text)
    saved = db.save_salaries(rows)
    years = sorted({y for _m, y, _s in rows})
    filled = db.fill_card_salaries(years, lambda m, y: salary_text(salary(m, y), y), STALE_FLAGS)
    return {"saved": saved, "years": years, "problems": problems, "duplicates": dups, "cards_filled": filled}


# ----------------------------------------------------------- lookup hook ---
_lahman_salary = lahman.salary


def salary(mlbam, year):
    """Lahman (1995-2016) first, then the uploaded table."""
    s = _lahman_salary(mlbam, year)
    return s if s is not None else db.uploaded_salary(mlbam, year)


def install():
    lahman.salary = salary
