"""Orchestrator (LangGraph). A mode router sends each request to Battle, Village or Base Monitor.
The Chief Reviewer approves every mode's output before the player sees it.

Battle pipeline (8 steps, 1 revision loop):
upload -> Intake -> Scout -> Tactician -> Army Validator -> Critic --(reject, max 2)--> Tactician
                                                                  \\-> Chief Reviewer -> Blueprint
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from . import db, llm, memory
from .agents import battle, monitor, scout, village
from .budget import BudgetExceeded, RunBudget
from .schemas import Army
from .tools import army_validator

log = logging.getLogger("orchestrator")


class S(TypedDict, total=False):
    mode: str              # battle | battle_revise | rerun_critic | village | base_monitor | defense_log
    run_id: int
    upload_id: Optional[int]
    image_path: Optional[str]
    images: list
    fast: bool
    instruction: Optional[str]
    instruction_side: Optional[str]
    profile: dict
    rules: list
    army: dict
    scout_map: dict
    plan_env: dict
    previous_plan: Optional[dict]
    validator: dict
    critic_env: dict
    critic_loops: int
    chief_env: dict
    memory_hint: Optional[dict]
    village_env: dict
    review_env: dict
    fix_env: dict
    log_env: dict
    question: Optional[str]
    stop: Optional[str]    # needs_input | budget_stop | error
    stop_detail: Any
    output: dict


_budgets: dict[int, RunBudget] = {}


def _b(state: S) -> RunBudget:
    return _budgets[state["run_id"]]


def node(name: str):
    """Wrap a node: log time, stop the run on budget or model errors instead of crashing."""
    def deco(fn: Callable[[S], dict]):
        def wrapped(state: S) -> dict:
            if state.get("stop"):
                return {}
            t0 = time.monotonic()
            try:
                out = fn(state) or {}
            except BudgetExceeded as e:
                return {"stop": "budget_stop", "stop_detail": {"what": e.what, "used": e.used, "limit": e.limit,
                                                               "at": name}}
            except llm.ModelError as e:
                return {"stop": "error", "stop_detail": {"at": name, "error": str(e)}}
            log.info("%s done in %.1fs", name, time.monotonic() - t0)
            return out
        wrapped.__name__ = name
        return wrapped
    return deco


def _log(state: S, agent: str, output: Any, meta: Optional[dict] = None) -> None:
    meta = meta or {}
    db.log_agent(state["run_id"], agent, output, meta.get("seconds", 0), meta.get("tokens", 0))


# ---------------- router ----------------
def route(state: S) -> str:
    return {"scout_only": "scout", "battle": "battle_intake", "battle_revise": "tactician", "rerun_critic": "critic",
            "village": "village_intake", "base_monitor": "monitor_intake",
            "defense_log": "read_log"}.get(state["mode"], "battle_intake")


# ---------------- battle ----------------
@node("battle_intake")
def battle_intake(state: S) -> dict:
    p = state["profile"]
    missing = []
    if not state.get("image_path"):
        return {"stop": "needs_input", "question": "Upload a screenshot or video of the enemy base first."}
    if not p.get("army"):
        missing.append("your army")
    if not p.get("town_hall_level"):
        return {"stop": "needs_input",
                "question": "What is your Town Hall level? (e.g. 'I am TH13', or connect your player tag)"}
    if missing:
        return {"stop": "needs_input",
                "question": "What is your army? e.g. 'my army is 10 Electro Dragons, 4 heroes, 3 Rage, 3 Freeze'"}
    _log(state, "intake", {"result": "ready", "confidence": 1.0, "assumptions": [], "missing_info": []})
    return {"army": p["army"]}


@node("scout")
def scout_node(state: S) -> dict:
    if state.get("scout_map") and state["mode"] != "scout_only":
        # the Scout already read this upload; reuse its map
        _log(state, "scout (reused)", {"agent": "scout", "result": state["scout_map"],
                                       "confidence": _map_conf(state["scout_map"]),
                                       "assumptions": ["map from the Scout run on this upload"], "missing_info": []})
        return {}
    smap, meta = scout.run(state["image_path"], _b(state), whose="enemy")
    out = smap.model_dump(mode="json")
    env = {"agent": "scout", "result": out, "confidence": _map_conf(out),
           "assumptions": ["confirmed = model confidence above threshold or matched by an icon template"],
           "missing_info": out["notes"]}
    _log(state, "scout", env, meta)
    if not smap.image_quality.ok:
        return {"scout_map": out, "stop": "needs_input",
                "question": f"The screenshot is not clear enough ({smap.image_quality.reason}). "
                            "Please upload a clearer one."}
    if not smap.buildings:
        return {"scout_map": out, "stop": "needs_input",
                "question": "I could not confirm any buildings in this image. Please upload a clearer, zoomed-out screenshot."}
    feats = memory.features(out)
    hint = memory.similar_run(out.get("town_hall_level"), feats, exclude_run=state["run_id"])
    if hint:
        _log(state, "memory", {"result": hint, "confidence": hint["similarity"], "assumptions": [], "missing_info": []})
    res = {"scout_map": out, "memory_hint": hint}
    if state["mode"] == "scout_only":
        res["output"] = {"mode": "scout", "approved": True, "base_map": out, "memory": hint}
    return res


def _map_conf(m: dict) -> float:
    bs = m.get("buildings", [])
    return round(sum(b["confidence"] for b in bs) / len(bs), 2) if bs else 0.0


@node("tactician")
def tactician_node(state: S) -> dict:
    p = state["profile"]
    issues = state.get("critic_env", {}).get("result", {}).get("issues") if state.get("critic_env") else None
    env, meta = battle.tactician(state["scout_map"], state["army"], state.get("validator"), p.get("town_hall_level"),
                                 p.get("goal"), state.get("rules", []), _b(state), critic_issues=issues,
                                 instruction=state.get("instruction"),
                                 previous_plan=state.get("previous_plan") if state["mode"] == "battle_revise" else None,
                                 memory_hint=state.get("memory_hint"))
    _log(state, "tactician", env, meta)
    return {"plan_env": env}


@node("army_validator")
def validator_node(state: S) -> dict:
    p = state["profile"]
    res = army_validator.validate(Army(**state["army"]), p.get("town_hall_level"), p)
    out = res.model_dump()
    _log(state, "army_validator", {"agent": "army_validator", "result": out, "confidence": 1.0,
                                   "assumptions": [res.capacity_source], "missing_info": res.cannot_confirm})
    return {"validator": out}


@node("critic")
def critic_node(state: S) -> dict:
    env, meta = battle.critic(state["plan_env"], state["scout_map"], state["army"], _b(state),
                              state.get("fast", False), state.get("instruction_side"))
    loops = state.get("critic_loops", 0)
    _log(state, f"critic (pass {loops + 1})", env, meta)
    return {"critic_env": env, "critic_loops": loops + 1}


def after_critic(state: S) -> str:
    if state.get("stop"):
        return END
    rejected = state["critic_env"]["result"]["verdict"] == "reject"
    # critic_loops counts critic passes; revisions allowed = passes - 1 < max_revisions
    if rejected and not state.get("fast") and (state["critic_loops"] - 1) < _b(state).max_revisions:
        return "tactician"
    return "chief"


@node("chief")
def chief_node(state: S) -> dict:
    validator = state.get("validator")
    if validator is None:  # re-run critic path
        p = state["profile"]
        validator = army_validator.validate(Army(**state["army"]), p.get("town_hall_level"), p).model_dump()
    env, meta = battle.chief(state["plan_env"], state["critic_env"], validator, state["army"],
                             state.get("rules", []), _b(state), state.get("fast", False))
    _log(state, "chief_reviewer", env, meta)
    return {"chief_env": env, "validator": validator}


@node("blueprint")
def blueprint_node(state: S) -> dict:
    plan = state["plan_env"]["result"]
    smap = state["scout_map"]
    by_id = {b["id"]: b for b in smap["buildings"]}
    approved = state["chief_env"]["result"]["approved"]
    out = {
        "mode": "battle",
        "approved": approved,
        "plan": plan,
        "plan_confidence": state["plan_env"]["confidence"],
        "assumptions": state["plan_env"]["assumptions"],
        "missing_info": state["plan_env"]["missing_info"],
        "base_map": smap,
        "overlay": {
            "entry": plan["entry_point"],
            "funnel": plan["funnel_points"],
            "spells": plan["spell_points"],
            "targets": [by_id[i] for i in plan["target_building_ids"] if i in by_id],
        },
        "validator": state["validator"],
        "critic": state["critic_env"]["result"],
        "critic_passes": state.get("critic_loops", 0),
        "chief": state["chief_env"]["result"],
        "memory": state.get("memory_hint"),
        "changes": battle.diff_plans(state.get("previous_plan"), plan) if state.get("previous_plan") else [],
        "fast_path": state.get("fast", False),
    }
    return {"output": out}


# ---------------- village ----------------
@node("village_intake")
def village_intake(state: S) -> dict:
    if state.get("image_path"):
        env, meta = village.read_timers(state["image_path"], _b(state))
        _log(state, "upgrade_economy.timer_reader", env, meta)
        for t in env["result"]["timers"]:
            db.execute("DELETE FROM timers WHERE slot=? AND kind=?", (t["slot"], t["kind"]))
            db.execute("INSERT INTO timers (kind, slot, what, finishes_at, source) VALUES (?,?,?,?,?)",
                       (t["kind"], t["slot"], t["what"], t["finishes_at"], "screenshot"))
        if env["result"].get("resources"):
            r = {k: v for k, v in env["result"]["resources"].items() if v is not None}
            merged = dict(state["profile"].get("resources") or {})
            merged.update(r)
            state["profile"] = db.update_profile(resources=merged)
        if not env["result"]["timers"]:
            return {"stop": "needs_input", "question": "I could not read any timers on that screenshot. "
                                                       "Upload a clearer builder/lab screen or enter them manually."}
    return {"profile": db.get_profile()}


@node("upgrade_economy")
def upgrade_node(state: S) -> dict:
    timers = db.query("SELECT * FROM timers")
    env, meta = village.upgrade_economy(state["profile"], timers, state.get("rules", []), _b(state),
                                        state.get("fast", False))
    _log(state, "upgrade_economy", env, meta)
    return {"village_env": env}


@node("village_chief")
def village_chief(state: S) -> dict:
    env = village.chief(state["village_env"], state.get("rules", []), state["profile"].get("war_start"))
    _log(state, "chief_reviewer", env)
    return {"chief_env": env, "output": {"mode": "village", "approved": env["result"]["approved"],
                                         "village": state["village_env"]["result"],
                                         "missing_info": state["village_env"]["missing_info"],
                                         "chief": env["result"]}}


# ---------------- base monitor ----------------
@node("monitor_intake")
def monitor_intake(state: S) -> dict:
    if not state.get("image_path"):
        return {"stop": "needs_input", "question": "Upload a screenshot of your own base to review your defense."}
    return {}


@node("scout_own")
def scout_own(state: S) -> dict:
    smap, meta = scout.run(state["image_path"], _b(state), whose="own",
                           known_th=state["profile"].get("town_hall_level"))
    out = smap.model_dump(mode="json")
    _log(state, "scout", {"agent": "scout", "result": out, "confidence": _map_conf(out), "assumptions": [],
                          "missing_info": out["notes"]}, meta)
    if not smap.image_quality.ok:
        return {"scout_map": out, "stop": "needs_input",
                "question": f"The screenshot is not clear enough ({smap.image_quality.reason}). Please upload a clearer one."}
    return {"scout_map": out}


@node("critic_attacker")
def critic_attacker(state: S) -> dict:
    attacks = [json.loads(r["data"]) for r in db.query("SELECT data FROM attacks_on_me ORDER BY id")]
    hist = {"pattern": monitor.attack_pattern(attacks)} if attacks else None
    env, meta = monitor.critic_attacker(state["scout_map"], _b(state), hist)
    _log(state, "critic.attacker", env, meta)
    return {"review_env": env}


@node("defense_fix")
def defense_fix(state: S) -> dict:
    env, meta = monitor.upgrade_fix(state["scout_map"], state["review_env"], _b(state))
    _log(state, "upgrade_economy.defense_fix", env, meta)
    return {"fix_env": env}


@node("monitor_chief")
def monitor_chief(state: S) -> dict:
    env = monitor.chief(state["scout_map"], state["review_env"], state["fix_env"])
    _log(state, "chief_reviewer", env)
    return {"chief_env": env, "output": {
        "mode": "base_monitor", "approved": env["result"]["approved"], "base_map": state["scout_map"],
        "attack_paths": state["review_env"]["result"]["likely_attack_paths"],
        "weak_spots": state["review_env"]["result"]["weak_spots"], "fix": state["fix_env"]["result"],
        "chief": env["result"], "label": "estimate, not a guarantee"}}


@node("read_log")
def read_log(state: S) -> dict:
    images = state.get("images") or ([state["image_path"]] if state.get("image_path") else [])
    if not images:
        return {"stop": "needs_input", "question": "Upload a defense log screenshot or a replay video."}
    is_replay = len(images) > 1
    env, meta = monitor.read_attack_log(images, _b(state), is_replay)
    _log(state, "base_monitor.log_reader", env, meta)
    for a in env["result"]["attacks"]:
        db.execute("INSERT INTO attacks_on_me (upload_id, data, created_at) VALUES (?,?,?)",
                   (state.get("upload_id"), json.dumps(a), db.now_iso()))
    attacks = [json.loads(r["data"]) for r in db.query("SELECT data FROM attacks_on_me ORDER BY id")]
    pattern = monitor.attack_pattern(attacks)
    ok = bool(env["result"]["attacks"])
    chief = {"agent": "chief_reviewer", "confidence": 1.0, "assumptions": [], "missing_info": [],
             "result": {"approved": ok, "reasons": ["all checks passed"] if ok else ["no attack could be read"],
                        "rule_checks": [{"rule": "at least one attack read", "passed": ok, "detail": ""}]}}
    _log(state, "chief_reviewer", chief)
    if not ok:
        return {"stop": "needs_input", "question": "I could not read any attack. Upload a clearer defense log or replay."}
    return {"chief_env": chief, "output": {"mode": "defense_log", "approved": True, "attacks": env["result"]["attacks"],
                                           "why_lost": env["result"]["why_lost"], "pattern": pattern,
                                           "chief": chief["result"]}}


# ---------------- graph ----------------
def _guard(next_node: str):
    return lambda s: END if s.get("stop") else next_node


def build():
    g = StateGraph(S)
    nodes = {
        "battle_intake": battle_intake, "scout": scout_node, "tactician": tactician_node,
        "army_validator": validator_node, "critic": critic_node, "chief": chief_node, "blueprint": blueprint_node,
        "village_intake": village_intake, "upgrade_economy": upgrade_node, "village_chief": village_chief,
        "monitor_intake": monitor_intake, "scout_own": scout_own, "critic_attacker": critic_attacker,
        "defense_fix": defense_fix, "monitor_chief": monitor_chief, "read_log": read_log,
    }
    for n, fn in nodes.items():
        g.add_node(n, fn)
    g.add_conditional_edges(START, route, {k: k for k in
                                           ("scout", "battle_intake", "tactician", "critic", "village_intake",
                                            "monitor_intake", "read_log")})
    g.add_conditional_edges("scout", lambda st: END if st.get("stop") or st["mode"] == "scout_only" else "tactician",
                            {"tactician": "tactician", END: END})
    chain = [("battle_intake", "scout"), ("tactician", "army_validator"),
             ("army_validator", "critic"), ("chief", "blueprint"),
             ("village_intake", "upgrade_economy"), ("upgrade_economy", "village_chief"),
             ("monitor_intake", "scout_own"), ("scout_own", "critic_attacker"),
             ("critic_attacker", "defense_fix"), ("defense_fix", "monitor_chief")]
    for a, b in chain:
        g.add_conditional_edges(a, _guard(b), {b: b, END: END})
    g.add_conditional_edges("critic", after_critic, {"tactician": "tactician", "chief": "chief", END: END})
    for n in ("blueprint", "village_chief", "monitor_chief", "read_log"):
        g.add_edge(n, END)
    return g.compile()


_graph = None


def graph():
    global _graph
    if _graph is None:
        _graph = build()
    return _graph


def run(mode: str, *, upload_id=None, image_path=None, images=None, fast=False, instruction=None,
        instruction_side=None, base_state: Optional[dict] = None, budget: Optional[RunBudget] = None,
        parent_run_id=None) -> dict:
    """Run one request through the graph. Saves the run and every agent's output."""
    profile = db.get_profile()
    rules = db.query("SELECT * FROM user_rules")
    run_mode = "battle" if mode in ("battle", "battle_revise", "rerun_critic", "scout_only") else mode
    run_mode = "base_monitor" if mode == "defense_log" else run_mode
    run_id = db.create_run(run_mode, upload_id, parent_run_id)
    b = budget or RunBudget(profile["budget"]["seconds"], profile["budget"]["tokens"])
    _budgets[run_id] = b
    state: S = {"mode": mode, "run_id": run_id, "upload_id": upload_id, "image_path": image_path,
                "images": images or [], "fast": fast, "instruction": instruction,
                "instruction_side": instruction_side, "profile": profile, "rules": rules,
                "critic_loops": 0}
    if base_state:
        state.update(base_state)
    try:
        final = graph().invoke(state, {"recursion_limit": 50})
    finally:
        _budgets.pop(run_id, None)
    report = b.report()
    status = final.get("stop") or ("approved" if final.get("output", {}).get("approved") else "rejected")
    if mode == "scout_only" and status == "approved":
        status = "scouted"
    output = final.get("output") or {}
    output.update({"run_id": run_id, "status": status, "budget": report,
                   "question": final.get("question"), "stop_detail": final.get("stop_detail")})
    smap = final.get("scout_map")
    db.finish_run(run_id, status, output, report["seconds"], report["tokens"],
                  th_level=(smap or {}).get("town_hall_level") or profile.get("town_hall_level"),
                  features=memory.features(smap) if smap and run_mode == "battle" else None)
    if run_mode == "battle" and final.get("plan_env"):
        db.update_profile(last_plan_run_id=run_id)
    return output


def state_from_run(run_id: int) -> dict:
    """Rebuild the parts of a past battle run needed to revise it or re-run the Critic."""
    r = db.get_run(run_id)
    if not r or not r["output"] or "plan" not in r["output"]:
        raise ValueError("That run has no plan")
    o = r["output"]
    logs = db.run_logs(run_id)
    plan_env = next((x["output"] for x in reversed(logs) if x["agent"] == "tactician"), None)
    return {"scout_map": o["base_map"], "plan_env": plan_env, "previous_plan": o["plan"],
            "army": db.get_profile()["army"], "memory_hint": o.get("memory")}
