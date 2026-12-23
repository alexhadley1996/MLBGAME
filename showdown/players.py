"""Player search over every MLB player (from the Chadwick Bureau register).

data/players.csv links each player's MLB, Baseball Reference and FanGraphs IDs.
Refresh it with scripts/refresh_players.py.
"""
import csv
import unicodedata
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "players.csv"


import re
from difflib import SequenceMatcher

SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}
# Common short forms, so "Mike Trout" and "Michael Trout" both work.
NICKNAMES = {
    "mike": "michael", "matt": "matthew", "alex": "alexander", "nick": "nicholas",
    "chris": "christopher", "tony": "anthony", "joe": "joseph", "joey": "joseph",
    "dave": "david", "jim": "james", "jimmy": "james", "bill": "william",
    "will": "william", "billy": "william", "bob": "robert", "rob": "robert",
    "bobby": "robert", "tom": "thomas", "tommy": "thomas", "dan": "daniel",
    "danny": "daniel", "ed": "edward", "eddie": "edward", "ken": "kenneth",
    "kenny": "kenneth", "steve": "steven", "jon": "jonathan", "johnny": "john",
    "andy": "andrew", "drew": "andrew", "ben": "benjamin", "sam": "samuel",
    "zach": "zachary", "zack": "zachary", "greg": "gregory", "jeff": "jeffrey",
    "rick": "richard", "ricky": "richard", "dick": "richard", "ted": "theodore",
    "fred": "frederick", "freddie": "frederick", "manny": "manuel", "vlad": "vladimir",
    "max": "maxwell", "jake": "jacob", "josh": "joshua", "cj": "c.j.",
}


def _fold(s):
    s = "".join(c for c in unicodedata.normalize("NFKD", s.lower())
                if not unicodedata.combining(c))
    s = re.sub(r"[.'`’]", "", s)          # J.D. -> jd, O'Neill -> oneill
    s = re.sub(r"[^a-z0-9]+", " ", s)      # hyphens and commas become spaces
    s = re.sub(r"\b([a-z]) (?=[a-z]\b)", r"\1", s)   # "j d martinez" -> "jd martinez"
    return " ".join(w for w in s.split() if w not in SUFFIXES)


@lru_cache(maxsize=1)
def _all():
    with open(PATH, encoding="utf-8") as f:
        out = []
        for r in csv.DictReader(f):
            r["full"] = f"{r['first']} {r['last']}"
            r["key"] = _fold(r["full"])
            r["words"] = r["key"].split()
            r["last_key"] = _fold(r["last"]).replace(" ", "")
            r["joined"] = "".join(r["words"])
            out.append(r)
        return out


def _word_score(w, words, joined):
    """How well one typed word matches a player's name (0 = not at all)."""
    best = 0.0
    alt = _fold(NICKNAMES.get(w, w))
    for n in words:
        if n == w or n == alt:
            return 1.0
        if n.startswith(w) or n.startswith(alt):
            best = max(best, 0.9)
        elif len(w) >= 3 and w in n:
            best = max(best, 0.7)
        elif len(w) >= 4 and abs(len(n) - len(w)) <= 3:
            r = SequenceMatcher(None, w, n).ratio()
            if r >= 0.75:
                best = max(best, r * 0.85)     # typo: "rustchman" -> "rutschman"
    if not best and len(w) >= 4 and w in joined:   # "delaCruz" typed as one word
        best = 0.8
    return best


@lru_cache(maxsize=1)
def _vocab():
    """name word -> rows containing it, plus the word list, for fast lookups."""
    idx = {}
    for r in _all():
        for wd in set(r["words"]):
            idx.setdefault(wd, []).append(r)
    return idx, list(idx)


def _candidates(words):
    """Rows that could match: found through the longest typed word, using the
    list of distinct name words (much shorter than the player list) and
    difflib's fast typo matcher, instead of scoring every player."""
    from difflib import get_close_matches
    idx, vocab = _vocab()
    w = max(words, key=len)
    alt = _fold(NICKNAMES.get(w, w))
    hits = {t for t in vocab if t.startswith(w) or t.startswith(alt) or (len(w) >= 3 and w in t)}
    if len(w) >= 4:
        hits.update(get_close_matches(w, vocab, n=40, cutoff=0.75))
    rows = {id(r): r for t in hits for r in idx[t]}
    if len(w) >= 4:                       # "delacruz" typed as one word
        for r in _all():
            if w in r["joined"]:
                rows[id(r)] = r
    return list(rows.values())


def search(query, limit=25):
    """Players matching every typed word, forgiving typos, accents, punctuation,
    "Jr." and common nicknames. Best matches first, then most recent."""
    return list(_search(_fold(query), limit))


@lru_cache(maxsize=512)
def _search(folded, limit):
    words = folded.split()
    if not words:
        return ()
    exact_q = " ".join(words)
    scored = []
    for r in _candidates(words):
        joined = "".join(r["words"])
        total = 0.0
        for w in words:
            sc = _word_score(w, r["words"], joined)
            if not sc:
                break
            total += sc
        else:
            exact = bool(r["first"]) and (r["key"] == exact_q or joined == exact_q.replace(" ", ""))
            last_hit = bool(r["first"]) and r["last_key"] in words or r["last_key"] == exact_q.replace(" ", "")
            scored.append((-(total / len(words)) - exact - 0.05 * last_hit,
                           -int(r["last_year"] or 0), r))
    scored.sort(key=lambda t: (round(t[0], 2), t[1]))
    return tuple(r for *_, r in scored[:limit])


def by_mlbam(mlbam):
    mlbam = str(mlbam)
    for r in _all():
        if r["mlbam"] == mlbam:
            return r
    return None
