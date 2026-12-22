"""Plain-text card (the web page and printable image come in later phases)."""
from . import config as C
from .chart import ranges


def _tier_note(n, tiers, label):
    parts = []
    for name, t in tiers.items():
        if t["mult"] == 1.0:
            continue
        hi = round(n * t["mult"])
        parts.append(f"{name} 01-{hi:02d}")
    return f"   ({label} " + " · ".join(parts) + ")"


def card_text(card):
    lines = []
    if card["kind"] == "hitter":
        head = f"{card['name'].upper()} · {card['year']} {card['team']} · Bats {card['bats']}"
        sub = f"ON-BASE {card['onbase']} · APPROACH: {card['approach']}"
        cut_key, tiers, label = "BB", C.COMMAND_TIERS, "vs"
    else:
        head = f"{card['name'].upper()} · {card['year']} {card['team']} · Throws {card['throws']}"
        sub = (f"CONTROL {card['control']} · COMMAND: {card['command']} · IP {card['ip']}")
        cut_key, tiers, label = "SO", C.APPROACH_TIERS, "vs"
    if card.get("salary"):
        head = f"{head}{'':4}{card['salary']}"
    lines += [head, sub, ""]
    for label_, result, n, lo, hi in ranges(card["chart"]):
        name = result.replace("*", "★")
        row = f"{label_:>7}  {name}"
        if result == cut_key:
            row += _tier_note(n, tiers, label)
        lines.append(row)
    if card["kind"] == "hitter":
        sp = " · ".join(f"{a}{'' if a == b else '-' + str(b)} {z}" for z, a, b in card["spray"])
        lines += ["", f"SPRAY (d20): {sp}"]
        if card["defense"]:
            d = " · ".join(f"{x['pos']} Range {x['range']:+d} Arm {x['arm']:+d}"
                           for x in card["defense"])
            lines.append(f"DEFENSE: {d}")
        lines.append(f"RUNNING: Speed {card['speed']} · Jump {card['jump']:+d}")
    return "\n".join(lines).replace("+0", "0")


def validation_text(card):
    v = card["validation"]
    keys = ["AVG", "OBP", "SLG", "K%", "BB%", "HR/650", "ROE%", "wOBA"]
    rows = ["            real   dice-exact   10k sim"]
    for k in keys:
        if k in v["real"] and k in v["exact"]:
            fmt = "{:9.1f}" if k == "HR/650" else "{:9.3f}"
            rows.append(f"  {k:7}" + fmt.format(v["real"][k]) + fmt.format(v["exact"][k])
                        + "   " + fmt.format(v["sim"][k]))
    if "wRC+" in v:
        rows.append(f"  wRC+     real {v['wRC+']['real']:.0f}, card {v['wRC+']['card']:.1f}")
    rows.append(f"  plate appearances settled in 2 rolls: {v['two_roll_share']:.0%}")
    if card["flags"]:
        rows += ["  notes:"] + [f"   - {f}" for f in card["flags"]]
    return "\n".join(rows)
