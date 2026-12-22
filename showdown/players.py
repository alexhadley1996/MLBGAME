"""Player search over every MLB player (from the Chadwick Bureau register).

data/players.csv links each player's MLB, Baseball Reference and FanGraphs IDs.
Refresh it with scripts/refresh_players.py.
"""
import csv
import unicodedata
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "players.csv"


def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower())
                   if not unicodedata.combining(c))


@lru_cache(maxsize=1)
def _all():
    with open(PATH, encoding="utf-8") as f:
        out = []
        for r in csv.DictReader(f):
            r["full"] = f"{r['first']} {r['last']}"
            r["key"] = _fold(r["full"])
            out.append(r)
        return out


def search(query, limit=25):
    """Players whose name contains every word of the query (accents ignored).

    Exact full-name matches first, then exact last names, then most recent.
    """
    words = _fold(query).split()
    if not words:
        return []
    hits = [r for r in _all() if all(w in r["key"] for w in words)]
    q = " ".join(words)
    hits.sort(key=lambda r: (r["key"] != q, _fold(r["last"]) not in words,
                             -int(r["last_year"] or 0)))
    return hits[:limit]


def by_mlbam(mlbam):
    mlbam = str(mlbam)
    for r in _all():
        if r["mlbam"] == mlbam:
            return r
    return None
