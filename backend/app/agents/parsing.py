"""Deterministic parsing of chat text: army, Town Hall, rules. No model needed for the common cases."""
from __future__ import annotations

import re
from typing import Optional

from ..gamedata import service as gd
from ..schemas import Army, ArmyItem, Source

HEROES = {
    "barbarian king": "Barbarian King", "king": "Barbarian King", "bk": "Barbarian King",
    "archer queen": "Archer Queen", "queen": "Archer Queen", "aq": "Archer Queen",
    "grand warden": "Grand Warden", "warden": "Grand Warden", "gw": "Grand Warden",
    "royal champion": "Royal Champion", "champion": "Royal Champion", "rc": "Royal Champion",
    "minion prince": "Minion Prince", "prince": "Minion Prince", "mp": "Minion Prince",
}
SIDES = ["top-left", "top-right", "bottom-left", "bottom-right", "top", "bottom", "left", "right"]


def parse_th(text: str) -> Optional[int]:
    m = re.search(r"\b(?:th|town\s*hall)\s*(\d{1,2})\b", text, re.I)
    if m and 1 <= int(m.group(1)) <= 18:
        return int(m.group(1))
    return None


def parse_army(text: str) -> tuple[Optional[Army], list[str]]:
    """'my army is 10 Electro Dragons, 4 heroes, 3 Rage, 3 Freeze' -> Army, unknown names."""
    m = re.search(r"\barmy\b(?:\s+is|:)?\s*(.+)", text, re.I | re.S)
    if not m:
        return None, []
    body = m.group(1)
    parts = re.split(r",|\band\b|\+|;|\n", body)
    army, unknown = Army(source=Source.manual), []
    for p in parts:
        p = p.strip().strip(".")
        if not p:
            continue
        mm = re.match(r"(\d+)\s*x?\s*(.+)", p, re.I) or re.match(r"(.+?)\s*x\s*(\d+)$", p, re.I)
        if not mm:
            name, n = p, 1
        elif mm.group(1).isdigit():
            n, name = int(mm.group(1)), mm.group(2).strip()
        else:
            name, n = mm.group(1).strip(), int(mm.group(2))
        low = name.lower().rstrip("s")
        if low in ("hero", "heroe"):
            army.heroes.extend(["any hero"] * n)
            continue
        hero = HEROES.get(low) or HEROES.get(name.lower())
        if hero:
            army.heroes.append(hero)
            continue
        if re.search(r"spell", name, re.I):
            real, _ = gd.spell(name)
            (army.spells.append(ArmyItem(name=real, count=n)) if real else unknown.append(name))
            continue
        real_t, _ = gd.troop(name)
        real_s, _ = gd.spell(name)
        if real_t:
            army.troops.append(ArmyItem(name=real_t, count=n))
        elif real_s:
            army.spells.append(ArmyItem(name=real_s, count=n))
        else:
            unknown.append(name)
    return army, unknown


def parse_side(text: str) -> Optional[str]:
    t = text.lower().replace(" ", "-")
    for s in SIDES:
        if re.search(rf"\b{s}\b", t):
            return s
    return None


def parse_rule_simple(text: str) -> Optional[dict]:
    t = text.lower()
    if "war" in t and any(k in t for k in ("keep", "available", "don't upgrade", "do not upgrade")):
        for k, v in HEROES.items():
            if re.search(rf"\b{k}\b", t):
                return {"kind": "keep_hero_available_for_war", "target": v, "text": text}
        if "hero" in t:
            return {"kind": "keep_hero_available_for_war", "target": "", "text": text}
    m = re.search(r"never (?:upgrade|touch) (?:my )?(.+)", t)
    if m:
        return {"kind": "never_upgrade", "target": m.group(1).strip(" ."), "text": text}
    m = re.search(r"(?:never|don't|do not) use (.+)", t)
    if m:
        real, _ = gd.troop(m.group(1).strip(" ."))
        return {"kind": "never_use_troop", "target": real or m.group(1).strip(" ."), "text": text}
    return None
