"""Battle mode agents: Tactician, plan code checks, Critic, Chief Reviewer."""
from __future__ import annotations

import json
from typing import Optional

from .. import llm
from ..budget import RunBudget
from ..gamedata import service as gd
from ..schemas import (AttackPlan, ChiefDecision, ChiefLLMView, CriticIssue, CriticReview, Envelope, RuleCheck)
from . import prompts

PlanEnv = Envelope[AttackPlan]
CriticEnv = Envelope[CriticReview]


def _compact_map(smap: dict) -> list[dict]:
    return [{"id": b["id"], "type": b["type"], "level": b.get("level"), "x": round(b["x"], 3), "y": round(b["y"], 3),
             "status": b["status"]} for b in smap.get("buildings", [])]


def tactician(smap: dict, army: dict, validator: Optional[dict], th: Optional[int], goal: Optional[str],
              rules: list[dict], budget: RunBudget, critic_issues: Optional[list] = None,
              instruction: Optional[str] = None, previous_plan: Optional[dict] = None,
              memory_hint: Optional[dict] = None) -> tuple[dict, dict]:
    ctx = {
        "town_hall": th,
        "goal": goal or "both",
        "base_map": _compact_map(smap),
        "army": army,
        "attack_styles_for_this_th": gd.styles_for_th(th),
        "player_rules": [r["text"] for r in rules],
    }
    if validator:
        ctx["army_validator"] = {"passed": validator["passed"], "failed": [c["detail"] for c in validator["checks"] if not c["passed"]]}
    if critic_issues:
        ctx["critic_issues_to_fix"] = critic_issues
    if previous_plan:
        ctx["previous_plan"] = previous_plan
    if instruction:
        ctx["player_instruction"] = instruction
    if memory_hint:
        ctx["last_time_on_similar_base"] = memory_hint
    env, meta = llm.call("tactician", prompts.TACTICIAN, json.dumps(ctx), PlanEnv, budget)
    env.agent = "tactician"
    return env.model_dump(), meta


def plan_code_checks(plan: dict, smap: dict, army: dict, instruction_side: Optional[str] = None) -> list[dict]:
    """Deterministic checks that catch invented buildings, spells or counts."""
    issues = []
    ids = {b["id"] for b in smap.get("buildings", [])}
    status = {b["id"]: b["status"] for b in smap.get("buildings", [])}
    bad = [i for i in plan.get("target_building_ids", []) if i not in ids]
    if bad:
        issues.append(CriticIssue(severity="high", issue=f"targets not on the base map: {bad}",
                                  fix="only target building ids from the map").model_dump())
    est = [i for i in plan.get("target_building_ids", []) if status.get(i) == "estimated"]
    if est and not any("estimat" in r.lower() for r in plan.get("risks", [])):
        issues.append(CriticIssue(severity="medium", issue=f"relies on estimated buildings {est} without saying so",
                                  fix="add a risk noting these buildings are estimated").model_dump())
    have = {}
    for s in army.get("spells", []):
        real, _ = gd.spell(s["name"])
        have[real or s["name"]] = have.get(real or s["name"], 0) + s["count"]
    used = {}
    for sp in plan.get("spell_points", []):
        real, _ = gd.spell(sp["spell"])
        used[real or sp["spell"]] = used.get(real or sp["spell"], 0) + 1
    for name, n in used.items():
        if n > have.get(name, 0):
            issues.append(CriticIssue(severity="high",
                                      issue=f"plan uses {n} {name} but the army has {have.get(name, 0)}",
                                      fix=f"use at most {have.get(name, 0)} {name}").model_dump())
    if instruction_side and plan.get("entry_side") != instruction_side:
        issues.append(CriticIssue(severity="high", issue=f"player asked to enter from the {instruction_side}",
                                  fix=f"set entry_side to {instruction_side}").model_dump())
    if plan.get("label") != "recommended":
        issues.append(CriticIssue(severity="high", issue="plan not labeled recommended", fix="label it recommended").model_dump())
    return issues


def critic(plan_env: dict, smap: dict, army: dict, budget: RunBudget, fast: bool,
           instruction_side: Optional[str] = None) -> tuple[dict, dict]:
    code_issues = plan_code_checks(plan_env["result"], smap, army, instruction_side)
    if fast:
        verdict = "reject" if code_issues else "approve"
        env = CriticEnv(agent="critic", result=CriticReview(verdict=verdict, issues=code_issues),
                        confidence=1.0, assumptions=["fast path: code checks only, no model review"])
        return env.model_dump(), {"seconds": 0, "tokens": 0, "fast": True}
    ctx = {"plan": plan_env["result"], "base_map": _compact_map(smap), "army": army,
           "code_check_issues": code_issues}
    env, meta = llm.call("critic", prompts.CRITIC_BATTLE, json.dumps(ctx), CriticEnv, budget)
    env.agent = "critic"
    out = env.model_dump()
    if code_issues:  # code checks always win
        out["result"]["verdict"] = "reject"
        out["result"]["issues"] = code_issues + out["result"]["issues"]
    return out, meta


def chief(plan_env: dict, critic_env: dict, validator: dict, army: dict, rules: list[dict],
          budget: RunBudget, fast: bool) -> tuple[dict, dict]:
    checks = [
        RuleCheck(rule="Army Validator passed", passed=validator["passed"],
                  detail="; ".join([c["detail"] for c in validator["checks"] if not c["passed"]]
                                   + validator.get("cannot_confirm", [])) or "ok"),
        RuleCheck(rule="Critic approved", passed=critic_env["result"]["verdict"] == "approve",
                  detail="; ".join(i["issue"] for i in critic_env["result"]["issues"]) or "ok"),
        RuleCheck(rule="Labeled 'recommended' and lists risks",
                  passed=plan_env["result"].get("label") == "recommended" and bool(plan_env["result"].get("risks")),
                  detail="ok" if plan_env["result"].get("risks") else "no risks listed"),
    ]
    troops = {t["name"].lower() for t in army.get("troops", [])}
    custom = []
    for r in rules:
        if r["kind"] == "never_use_troop":
            hit = r["target"].lower() in troops
            checks.append(RuleCheck(rule=f"your rule: {r['text']}", passed=not hit,
                                    detail="army contains it" if hit else "ok"))
        elif r["kind"] == "custom":
            custom.append(r["text"])
    meta = {"seconds": 0, "tokens": 0}
    llm_view = None
    if not fast and all(c.passed for c in checks):
        ctx = {"plan": plan_env["result"], "code_checks": [c.model_dump() for c in checks], "player_rules": custom}
        llm_view, meta = llm.call("chief", prompts.CHIEF, json.dumps(ctx), Envelope[ChiefLLMView], budget)
        checks.append(RuleCheck(rule="Chief Reviewer model review", passed=llm_view.result.approve,
                                detail="; ".join(llm_view.result.reasons) or "ok"))
    approved = all(c.passed for c in checks)
    dec = ChiefDecision(approved=approved, rule_checks=checks,
                        reasons=[c.rule + ": " + c.detail for c in checks if not c.passed] or ["all checks passed"])
    env = Envelope[ChiefDecision](agent="chief_reviewer", result=dec, confidence=1.0 if approved else 0.9,
                                  assumptions=(["fast path: model review skipped"] if fast else []),
                                  missing_info=validator.get("cannot_confirm", []))
    return env.model_dump(), meta


def diff_plans(old: Optional[dict], new: dict) -> list[str]:
    if not old:
        return []
    out = []
    for k in ("style", "entry_side", "hero_timing"):
        if old.get(k) != new.get(k):
            out.append(f"{k.replace('_', ' ')}: {old.get(k)} -> {new.get(k)}")
    o_s = sorted(s["spell"] for s in old.get("spell_points", []))
    n_s = sorted(s["spell"] for s in new.get("spell_points", []))
    if o_s != n_s:
        out.append(f"spells: {o_s} -> {n_s}")
    if set(old.get("target_building_ids", [])) != set(new.get("target_building_ids", [])):
        out.append(f"targets: {old.get('target_building_ids')} -> {new.get('target_building_ids')}")
    if len(old.get("deploy_order", [])) != len(new.get("deploy_order", [])):
        out.append(f"deploy steps: {len(old.get('deploy_order', []))} -> {len(new.get('deploy_order', []))}")
    return out or ["no structural change"]
