"""Run the rule-based scheduler on 3 sample village states, one with a war in 2 days
(plan: 'Test with 3 sample village states'). Costs/times below are PLACEHOLDERS labeled manual:
replace them with the real numbers from your game before using this as evidence.

Usage: python -m scripts.village_samples
"""
from datetime import datetime, timedelta, timezone

from app.tools import village_scheduler

NOW = datetime.now(timezone.utc)
H = lambda h: (NOW + timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731

STATES = {
    "1. all builders idle, storages full": dict(
        profile={"builders": 3, "resources": {"gold": 9_800_000, "gold_cap": 10_000_000, "elixir": 2_000_000,
                                               "elixir_cap": 10_000_000}},
        timers=[],
        wishlist=[{"name": "Inferno Tower", "category": "defense"}, {"name": "Army Camp", "category": "army_building"},
                  {"name": "Gold Mine", "category": "resource"}, {"name": "Rage", "category": "spells", "slot_type": "lab"}]),
    "2. war in 2 days, hero upgrade wanted": dict(
        profile={"builders": 2, "war_start": H(48), "resources": {"dark_elixir": 250_000}},
        timers=[{"kind": "builder", "slot": "Builder 1", "what": "Cannon", "finishes_at": H(5)}],
        wishlist=[{"name": "Archer Queen", "category": "hero", "time_hours": 120, "cost": 1, "resource": "dark_elixir"},
                  {"name": "Air Defense", "category": "defense"}]),
    "3. everything busy, lab ends soon": dict(
        profile={"builders": 2},
        timers=[{"kind": "builder", "slot": "Builder 1", "what": "X-Bow", "finishes_at": H(30)},
                {"kind": "builder", "slot": "Builder 2", "what": "Wall", "finishes_at": H(2)},
                {"kind": "lab", "slot": "Lab", "what": "Electro Dragon", "finishes_at": H(1)}],
        wishlist=[{"name": "Wizard Tower", "category": "defense"}]),
}

if __name__ == "__main__":
    for name, s in STATES.items():
        vp = village_scheduler.plan(s["profile"], s["timers"], s["wishlist"], [], NOW)
        print(f"\n== {name}")
        print("idle:", vp.idle_slots or "nothing")
        for a in vp.assignments:
            print(f"  {a.slot}: {a.upgrade}  (cost/time source: {a.data_source})")
        for h in vp.hero_timeline:
            print("  hero:", h.detail)
        for w in vp.storage_warnings:
            print("  !", w)
