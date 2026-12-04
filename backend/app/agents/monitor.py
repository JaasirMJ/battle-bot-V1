"""Base Monitor mode: Scout labels your defenses, Critic plays the attacker,
Upgrade agent suggests the fix, Chief reviews. Also reads defense logs and replays."""
from __future__ import annotations

import json
from collections import Counter
from typing import Optional

from pydantic import BaseModel

from .. import llm
from ..budget import RunBudget
from ..schemas import AttackLogRead, ChiefDecision, DefenseReview, Envelope, RuleCheck
from . import prompts
from .battle import _compact_map


class DefenseFix(BaseModel):
    change: str
    kind: str  # "upgrade" | "layout"
    closes_path: str
    label: str = "estimate"


def critic_attacker(smap: dict, budget: RunBudget, history: Optional[dict] = None) -> tuple[dict, dict]:
    ctx = {"own_base_map": _compact_map(smap), "town_hall": smap.get("town_hall_level")}
    if history:
        ctx["recent_attacks_on_this_base"] = history
    env, meta = llm.call("critic", prompts.CRITIC_ATTACKER, json.dumps(ctx), Envelope[DefenseReview], budget)
    env.agent = "critic.attacker"
    return env.model_dump(), meta


def upgrade_fix(smap: dict, review: dict, budget: RunBudget) -> tuple[dict, dict]:
    ctx = {"own_base_map": _compact_map(smap), "likely_attack_paths": review["result"]["likely_attack_paths"],
           "weak_spots": review["result"]["weak_spots"]}
    env, meta = llm.call("upgrade_economy", prompts.UPGRADE_FIX, json.dumps(ctx), Envelope[DefenseFix], budget)
    env.agent = "upgrade_economy.defense_fix"
    env.result.label = "estimate"
    return env.model_dump(), meta


def chief(smap: dict, review: dict, fix: dict) -> dict:
    ids = {b["id"] for b in smap.get("buildings", [])}
    paths = review["result"]["likely_attack_paths"]
    bad_ids = sorted({i for p in paths for i in p.get("target_building_ids", []) if i not in ids})
    checks = [
        RuleCheck(rule="2 or 3 attack paths", passed=1 <= len(paths) <= 3, detail=f"{len(paths)} paths"),
        RuleCheck(rule="paths only reference buildings on the map", passed=not bad_ids,
                  detail="ok" if not bad_ids else f"unknown ids {bad_ids}"),
        RuleCheck(rule="fix labeled as estimate", passed=fix["result"].get("label") == "estimate", detail="ok"),
    ]
    approved = all(c.passed for c in checks)
    return Envelope[ChiefDecision](agent="chief_reviewer", confidence=1.0, result=ChiefDecision(
        approved=approved, rule_checks=checks,
        reasons=[c.rule + ": " + c.detail for c in checks if not c.passed] or ["all checks passed"])).model_dump()


def read_attack_log(images: list[str], budget: RunBudget, is_replay: bool) -> tuple[dict, dict]:
    hint = "These are frames from one replay of an attack on my base." if is_replay else "This is my defense log."
    env, meta = llm.call("base_monitor", prompts.ATTACK_LOG_READER, hint, Envelope[AttackLogRead], budget,
                         images=images[:6])
    env.agent = "base_monitor.log_reader"
    return env.model_dump(), meta


def attack_pattern(attacks: list[dict], last_n: int = 3) -> Optional[str]:
    """'Your last 3 attackers all entered from the left'."""
    recent = [a for a in attacks if a.get("entry_side") and a["entry_side"] != "unknown"][-last_n:]
    if len(recent) < 2:
        return None
    side, n = Counter(a["entry_side"] for a in recent).most_common(1)[0]
    if n == len(recent):
        return f"Your last {n} attackers all entered from the {side}"
    if n >= 2:
        return f"{n} of your last {len(recent)} attackers entered from the {side}"
    return None
