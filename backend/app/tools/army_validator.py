"""Army Validator: plain code that checks army and spell capacity and unlocked troops. No AI involved."""
from __future__ import annotations

from typing import Optional

from ..gamedata import service as gd
from ..schemas import Army, ValidatorCheck, ValidatorResult


def validate(army: Army, th_level: Optional[int], profile: Optional[dict] = None) -> ValidatorResult:
    profile = profile or {}
    checks: list[ValidatorCheck] = []
    cannot: list[str] = []
    unlocked = profile.get("unlocked") or {}

    if th_level is None:
        cannot.append("Town Hall level is unknown, so capacity and unlocks cannot be checked")

    # ---- capacities: your own override first, else the max for your Town Hall from the data table
    troop_cap = profile.get("army_capacity")
    spell_cap = profile.get("spell_capacity")
    cap_source = "profile (manual)"
    if troop_cap is None and th_level is not None:
        troop_cap = gd.army_capacity(th_level)
        cap_source = f"game data {gd.version()}: max for TH{th_level} (assumes maxed camps)"
    if spell_cap is None and th_level is not None:
        spell_cap = gd.spell_capacity(th_level)
    if troop_cap is None and th_level is not None:
        cannot.append(f"Troop capacity for TH{th_level} is not in the data table. Enter it in your profile")
    if spell_cap is None and th_level is not None and army.spells:
        cannot.append(f"Spell capacity for TH{th_level} is not in the data table. Enter it in your profile")

    # ---- troops
    troop_used = 0
    for item in army.troops:
        real, data = gd.troop(item.name)
        if not data:
            cannot.append(f"'{item.name}' is not a troop in the data table. Which troop is it?")
            continue
        troop_used += data["housing"] * item.count
        if th_level is not None:
            ok = data["unlock_th"] <= th_level
            checks.append(ValidatorCheck(check=f"{real} unlocked", passed=ok,
                                         detail=f"unlocks at TH{data['unlock_th']}, you are TH{th_level}"))
        api_troops = unlocked.get("troops")
        if api_troops is not None:
            lvl = api_troops.get(real)
            checks.append(ValidatorCheck(check=f"{real} owned (Supercell API)", passed=bool(lvl),
                                         detail=f"level {lvl}" if lvl else "not in your API troop list"))

    if troop_cap is not None:
        checks.append(ValidatorCheck(check="troop housing", passed=troop_used <= troop_cap,
                                     detail=f"{troop_used} / {troop_cap}"))

    # ---- spells
    spell_used = 0
    for item in army.spells:
        real, data = gd.spell(item.name)
        if not data:
            cannot.append(f"'{item.name}' is not a spell in the data table. Which spell is it?")
            continue
        spell_used += data["housing"] * item.count
        if th_level is not None:
            ok = data["unlock_th"] <= th_level
            checks.append(ValidatorCheck(check=f"{real} Spell unlocked", passed=ok,
                                         detail=f"unlocks at TH{data['unlock_th']}, you are TH{th_level}"))
        api_spells = unlocked.get("spells")
        if api_spells is not None:
            lvl = api_spells.get(f"{real} Spell") or api_spells.get(real)
            checks.append(ValidatorCheck(check=f"{real} Spell owned (Supercell API)", passed=bool(lvl),
                                         detail=f"level {lvl}" if lvl else "not in your API spell list"))
    if spell_cap is not None and army.spells:
        checks.append(ValidatorCheck(check="spell housing", passed=spell_used <= spell_cap,
                                     detail=f"{spell_used} / {spell_cap}"))

    # ---- heroes
    if army.heroes:
        mh = gd.max_heroes()
        if mh is not None:
            checks.append(ValidatorCheck(check="heroes per attack", passed=len(army.heroes) <= mh,
                                         detail=f"{len(army.heroes)} / {mh}"))
        api_heroes = unlocked.get("heroes")
        if api_heroes is not None:
            for h in army.heroes:
                if h == "any hero":
                    continue
                lvl = next((v for k, v in api_heroes.items() if k.lower() == h.lower()), None)
                checks.append(ValidatorCheck(check=f"{h} owned (Supercell API)", passed=bool(lvl),
                                             detail=f"level {lvl}" if lvl else "not in your API hero list"))
        else:
            cannot.append("Hero ownership not checked: connect your player tag to read heroes from the Supercell API")

    if army.siege:
        cannot.append("Siege machines are not in the data table, so they were not checked")

    hard_fail = any(not c.passed for c in checks)
    blocking = [c for c in cannot if "not checked" not in c]
    passed = (not hard_fail) and not blocking and troop_cap is not None and th_level is not None

    return ValidatorResult(passed=passed, troop_housing_used=troop_used, troop_capacity=troop_cap,
                           spell_housing_used=spell_used, spell_capacity=spell_cap,
                           capacity_source=cap_source, checks=checks, cannot_confirm=cannot)
