"""Rebuild data/players.csv from the Chadwick Bureau register on GitHub.

    python scripts/refresh_players.py
"""
import csv, io, sys
from pathlib import Path
import requests

OUT = Path(__file__).resolve().parent.parent / "data" / "players.csv"
BASE = "https://raw.githubusercontent.com/chadwickbureau/register/master/data/people-{}.csv"

rows = []
for c in "0123456789abcdef":
    text = requests.get(BASE.format(c), timeout=60).text
    for r in csv.DictReader(io.StringIO(text)):
        if r["key_mlbam"] and r["mlb_played_first"]:
            rows.append([r["key_mlbam"], r["key_bbref"], r["key_fangraphs"], r["name_first"],
                         r["name_last"], r["mlb_played_first"], r["mlb_played_last"]])
rows.sort(key=lambda x: (x[4], x[3]))
with open(OUT, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["mlbam", "bbref", "fangraphs", "first", "last", "first_year", "last_year"])
    w.writerows(rows)
print(f"{len(rows)} players written to {OUT}")
