"""Village mode: Upgrade and Economy agent (rule-based scheduler + short explanation) and its Chief review."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from datetime import timedelta
from typing import Optional

from pydantic import BaseModel

from .. import llm
from ..budget import RunBudget
from ..schemas import ChiefDecision, Envelope, ExtractedTimers, RuleCheck, VillagePlan
from ..tools import village_scheduler
from . import prompts
from .parsing import HEROES


class _Explain(BaseModel):
    text: str


def read_timers(image_path: str, budget: RunBudget) -> tuple[dict, dict]:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    env, meta = llm.call("upgrade_economy", prompts.TIMER_READER, f"NOW is {now}.",
                         Envelope[ExtractedTimers], budget, images=[image_path])
    env.agent = "upgrade_economy.timer_reader"
    for t in env.result.timers:
        t.source = "screenshot"
    if env.result.resources:
        env.result.resources.source = "screenshot"
    return env.model_dump(), meta


def upgrade_economy(profile: dict, timers: list[dict], rules: list[dict], budget: RunBudget,
                    fast: bool = False) -> tuple[dict, dict]:
    vp = village_scheduler.plan(profile, timers, profile.get("wishlist") or [], rules)
    missing = []
    if profile.get("builders") is None:
        missing.append("number of builders")
    if not profile.get("wishlist"):
        missing.append("upgrade wishlist (what you want to upgrade next)")
    if profile.get("resources") is None:
        missing.append("current resources")
    if profile.get("war_start") is None:
        missing.append("next war start (connect clan tag or enter it)")
    meta = {"seconds": 0, "tokens": 0}
    if not fast and (vp.assignments or vp.hero_timeline or vp.storage_warnings):
        ex, meta = llm.call("upgrade_economy", prompts.UPGRADE_EXPLAIN, json.dumps(vp.model_dump()),
                            Envelope[_Explain], budget)
        vp.explanation = (vp.explanation + " " + ex.result.text).strip()
    elif not vp.explanation:
        vp.explanation = ("Nothing to schedule yet." if not vp.idle_slots else
                          f"Idle: {', '.join(vp.idle_slots)}.")
    env = Envelope[VillagePlan](agent="upgrade_economy", result=vp, confidence=0.9 if not missing else 0.6,
                                assumptions=["costs and times only from the game data table or your own entries"],
                                missing_info=missing)
    return env.model_dump(), meta


def _numbers(s: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}


def chief(env: dict, rules: list[dict], war_start: Optional[str] = None) -> dict:
    vp = env["result"]
    checks = []
    keep = [r for r in rules if r["kind"] == "keep_hero_available_for_war"]
    war = village_scheduler._dt(war_start) if war_start else None
    hero_names = set(HEROES.values())
    for r in keep:
        tgt = (r.get("target") or "").lower()
        bad = []
        for a in vp["assignments"]:
            hero = next((h for h in hero_names if h.lower() in a["upgrade"].lower()), None)
            if not hero or (tgt and tgt != hero.lower()):
                continue
            if a.get("time_hours") is None or war is None or \
                    datetime.now(timezone.utc) + timedelta(hours=a["time_hours"]) > war:
                bad.append(a["upgrade"])
        checks.append(RuleCheck(rule=f"your rule: {r['text']}", passed=not bad,
                                detail="ok" if not bad else f"would break it (cannot confirm it ends before war): {bad}"))
    never = [r for r in rules if r["kind"] == "never_upgrade"]
    for r in never:
        bad = [a for a in vp["assignments"] if r["target"].lower() in a["upgrade"].lower()]
        checks.append(RuleCheck(rule=f"your rule: {r['text']}", passed=not bad, detail="ok" if not bad else str(bad)))
    # explanation may not invent numbers
    allowed = _numbers(json.dumps({k: v for k, v in vp.items() if k != "explanation"}))
    extra = _numbers(vp.get("explanation", "")) - allowed
    checks.append(RuleCheck(rule="explanation adds no numbers", passed=not extra,
                            detail="ok" if not extra else f"invented numbers {sorted(extra)}"))
    approved = all(c.passed for c in checks)
    if not approved and extra:
        # strip the explanation rather than show invented numbers
        vp["explanation"] = "Explanation removed: it contained numbers not in the scheduler output."
        checks[-1].detail += " (explanation removed)"
        checks[-1].passed = True
        approved = all(c.passed for c in checks)
    return Envelope[ChiefDecision](agent="chief_reviewer", confidence=1.0, result=ChiefDecision(
        approved=approved, rule_checks=checks,
        reasons=[c.rule + ": " + c.detail for c in checks if not c.passed] or ["all checks passed"])).model_dump()


def hero_before_war(hero: str, hours: Optional[float], war_start: Optional[str]) -> dict:
    return village_scheduler.hero_war_check(hero, hours, war_start, datetime.now(timezone.utc)).model_dump()
