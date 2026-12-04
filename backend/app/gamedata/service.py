"""Game Data Service: costs, times, stats from the versioned table. Never from the model."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Optional

from ..config import settings


def _norm(name: str) -> str:
    n = re.sub(r"[^a-z0-9]", "", name.lower())
    return n[:-1] if n.endswith("s") and len(n) > 3 else n


@lru_cache(maxsize=1)
def table() -> dict:
    with open(settings.GAME_DATA_FILE, encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def attack_styles() -> dict:
    try:
        with open(settings.ATTACK_STYLES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"by_th": {}}


def reload() -> None:
    table.cache_clear()
    attack_styles.cache_clear()


def version() -> str:
    return table()["version"]


def _lookup(block: str, name: str) -> tuple[Optional[str], Optional[dict]]:
    items = table()[block]["items"]
    key = _norm(name)
    aliases = {"pekka": "pekka", "edrag": "electrodragon", "edragon": "electrodragon", "ed": "electrodragon",
               "babydrag": "babydragon", "hog": "hogrider", "valk": "valkyrie", "drag": "dragon",
               "loon": "balloon", "et": "electrotitan", "rr": "rootrider", "aw": "apprenticewarden"}
    key = aliases.get(key, key) or key
    for real, data in items.items():
        if _norm(real) == key:
            return real, data
    return None, None


def troop(name: str):
    return _lookup("troops", name)


def spell(name: str):
    n = name if "spell" not in name.lower() else re.sub(r"(?i)\s*spells?\s*$", "", name)
    return _lookup("spells", n)


def army_capacity(th: int) -> Optional[int]:
    return table()["army_capacity_by_th"]["items"].get(str(th))


def spell_capacity(th: int) -> Optional[int]:
    return table()["spell_capacity_by_th"]["items"].get(str(th))


def max_heroes() -> Optional[int]:
    return table().get("attack_limits", {}).get("max_heroes_per_attack")


def upgrade_info(item: str, to_level: Optional[int]) -> Optional[dict]:
    items = table()["upgrades"]["items"]
    for name, levels in items.items():
        if _norm(name) == _norm(item):
            if to_level is not None and str(to_level) in levels:
                return {"item": name, "level": to_level, **levels[str(to_level)]}
            return None
    return None


def styles_for_th(th: Optional[int]) -> list[dict]:
    if th is None:
        return []
    return attack_styles().get("by_th", {}).get(str(th), [])


def all_troop_names() -> list[str]:
    return list(table()["troops"]["items"].keys())


def all_spell_names() -> list[str]:
    return list(table()["spells"]["items"].keys())
