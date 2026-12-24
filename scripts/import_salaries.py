"""Load season salaries straight into the site's database.

    DATABASE_URL=postgresql+psycopg://...  python scripts/import_salaries.py salaries_2017_2026.csv

The CSV has columns mlbam,year,salary (the same shape as data/salaries.csv).
Rows for player-seasons already uploaded are replaced, and cards saved before
their salary was uploaded get it filled in. The site shows new salaries within
5 minutes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if not os.environ.get("DATABASE_URL"):
        sys.exit("Set DATABASE_URL to the site's database first (Render -> Environment).")
    from webapp import db, salaryimport
    db.init()
    with open(sys.argv[1], encoding="utf-8-sig") as f:
        out = salaryimport.import_text(f.read())
    for msg in out["problems"][:25]:
        print("  -", msg)
    if len(out["problems"]) > 25:
        print(f"  ... and {len(out['problems']) - 25} more")
    print(f"Saved {out['saved']} salaries for {out['years'][0]}-{out['years'][-1]}" if out["years"] else "Nothing saved.",
          f"({out['duplicates']} repeated lines, the later one kept; "
          f"{len(out['problems'])} lines skipped; {out['cards_filled']} saved cards updated).")
    for y, n in db.salary_summary():
        print(f"  {y}: {n}")
