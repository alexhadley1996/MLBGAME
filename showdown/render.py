"""Plain-text card (the web page and printable image come in later phases)."""
from . import config as C
from .chart import ranges, positions, tier_count, apply_mods, _num

# Which opponent tiers can change each range, by the card's kind.
OPPONENT_TIERS = {
    "hitter": {"BB": C.COMMAND_TIERS, "HR": C.GBFB_TIERS},
    "pitcher": {"SO": C.APPROACH_TIERS, "HR": C.POWER_TIERS},
}


def _tier_note(chart, key, tiers):
    lo, hi = positions(chart)[key]
    n = hi - lo + 1
    parts = []
    for name, t in tiers.items():
        m = t["mult"]
        if m == 1.0:
            continue
        tag = t.get("abbr", name)
        if m < 1:
            keep = tier_count(n, m)
            a, b = (lo, lo + keep - 1) if key != "HR" else (hi - keep + 1, hi)
        else:
            st = positions(apply_mods(chart, {key: m})[3])[key]
            a, b = st
        if b < a:
            parts.append(f"{tag}: none")
        else:
            parts.append(f"{tag} {_num(a)}" + ("" if a == b else f"-{_num(b)}"))
    return "   (vs " + " · ".join(parts) + ")"


def card_text(card):
    if card["kind"] == "hitter":
        head = f"{card['name'].upper()} · {card['year']} {card['team']} · Bats {card['bats']}"
        tags = " ".join(C.TRAIT_TAGS[x] for x in (card["approach"], card["power"]) if x in C.TRAIT_TAGS)
        sub = f"ON-BASE {card['onbase']}" + (f"   {tags}" if tags else "")
    else:
        head = f"{card['name'].upper()} · {card['year']} {card['team']} · Throws {card['throws']}"
        tags = " ".join(C.TRAIT_TAGS[x] for x in (card["command"], card["gbfb"]) if x in C.TRAIT_TAGS)
        sub = (f"CONTROL {card['control']}" + (f"   {tags}" if tags else "")
               + f" · IP {card['ip']} · HOLD {card['hold']:+d}")
    if card.get("salary"):
        head = f"{head}{'':4}{card['salary']}"
    lines = [head, sub, ""]
    tiers = OPPONENT_TIERS[card["kind"]]
    for label, result, n, lo, hi in ranges(card["chart"]):
        row = f"{label:>7}  {result.replace('*', '★')}"
        if result in tiers:
            row += _tier_note(card["chart"], result, tiers[result])
        lines.append(row)
    if card["kind"] == "hitter":
        sp = " · ".join(f"{a}{'' if a == b else '-' + str(b)} {z}" for z, a, b in card["spray"])
        lines += ["", f"SPRAY (d20): {sp}"]
        if card["defense"]:
            parts = []
            for x in card["defense"]:
                bits = [f"{k.replace('_', ' ').title()} {x[k]:+d}" for k in
                        ("range", "arm", "turn", "framing", "run_game") if k in x]
                parts.append(f"{x['pos']} " + " ".join(bits))
            lines.append("DEFENSE: " + " · ".join(parts))
        gl = " · GREEN LIGHT" if card["green_light"] else ""
        lines.append(f"BASES: Steal {card['steal']:+d} · Running {card['running']:+d}{gl}")
    return "\n".join(lines).replace("+0", "0")


def validation_text(card):
    v = card["validation"]
    keys = ["AVG", "OBP", "SLG", "K%", "BB%", "HR/650", "ROE%", "wOBA"]
    rows = [f"  [{card['regression'].replace('_', ' ')}]   target   dice-exact   10k sim"]
    for k in keys:
        if k in v["real"] and k in v["exact"]:
            fmt = "{:9.1f}" if k == "HR/650" else "{:9.3f}"
            rows.append(f"  {k:7}" + fmt.format(v["real"][k]) + fmt.format(v["exact"][k])
                        + "   " + fmt.format(v["sim"][k]))
    if "wRC+" in v:
        rows.append(f"  wRC+     target {v['wRC+']['real']:.0f}, card {v['wRC+']['card']:.1f}")
    rows.append(f"  plate appearances settled in 2 rolls: {v['two_roll_share']:.0%}")
    if card["flags"]:
        rows += ["  notes:"] + [f"   - {f}" for f in card["flags"]]
    return "\n".join(rows)


GROUP = {"BB": "tto", "SO": "tto", "HR": "tto", "HBP": "tto", "3-2": "tto",
         "1B": "hit", "2B": "hit", "3B": "hit", "E": "safe",
         "GB*": "star", "LD*": "star", "FB*": "star"}
NAMES = {"GB*": "GB★", "LD*": "LD★", "FB*": "FB★", "FB out (shallow)": "FB out, shallow",
         "FB out (deep)": "FB out, deep", "3-2": "3-2 count", "E": "Reached on error"}


def card_rows(card):
    """Chart rows for the web card: range, result, group, opponent-tier ranges."""
    tiers = OPPONENT_TIERS[card["kind"]]
    chart = card["chart"]
    rows = []
    for label, result, n, lo, hi in ranges(chart):
        notes = []
        if result in tiers:
            for name, t in tiers[result].items():
                m = t["mult"]
                if m == 1.0:
                    continue
                if m < 1:
                    keep = tier_count(n, m)
                    a, b = (lo, lo + keep - 1) if result != "HR" else (hi - keep + 1, hi)
                else:
                    a, b = positions(apply_mods(chart, {result: m})[3])[result]
                notes.append((t.get("abbr", name), "none" if b < a else (_num(a) if a == b else f"{_num(a)}–{_num(b)}")))
        rows.append({"range": label.replace("-", "–"), "result": NAMES.get(result, result),
                     "group": GROUP.get(result, "out"), "tiers": notes, "count": n})
    return rows
