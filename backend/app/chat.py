"""One chat for battle, village and base monitoring. Mode router + the short answers that need no agent run.
The bot asks one short question before guessing."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import db, orchestrator
from .agents import parsing, scout, village
from .gamedata import service as gd
from .tools import army_validator

BTN_BATTLE = ["Plan attack", "Village check", "Review my defense"]


def reply(text: str, payload=None, buttons=None, kind="text") -> dict:
    db.add_chat("bot", text, payload)
    return {"reply": text, "payload": payload, "buttons": buttons or [], "kind": kind}


def _last_upload(purpose: str) -> Optional[dict]:
    return db.one("SELECT * FROM uploads WHERE purpose=? ORDER BY id DESC LIMIT 1", (purpose,))


def _last_scout_map(purpose="enemy_base") -> tuple[Optional[dict], Optional[int]]:
    up = _last_upload(purpose)
    if not up:
        return None, None
    r = db.one("SELECT id FROM runs WHERE upload_id=? AND output LIKE '%base_map%' ORDER BY id DESC LIMIT 1",
               (up["id"],))
    if not r:
        return None, up["id"]
    run = db.get_run(r["id"])
    return run["output"].get("base_map"), up["id"]


def _run_text(out: dict) -> str:
    """Short text that goes with a run result; the UI renders the structured payload."""
    b = out.get("budget", {})
    cost = f"({b.get('seconds', 0)}s, {b.get('tokens', 0)} tokens, {b.get('model_calls', 0)} model calls)"
    st = out.get("status")
    if st == "needs_input":
        return out["question"]
    if st == "budget_stop":
        d = out.get("stop_detail") or {}
        return (f"I stopped at the {d.get('at')} step: the {d.get('what')} budget was hit "
                f"({d.get('used')} of {d.get('limit')}). Continue with a bigger budget? {cost}")
    if st == "error":
        return f"Something failed at {out['stop_detail'].get('at')}: {out['stop_detail'].get('error')}"
    m = out.get("mode")
    if m == "scout":
        bs = out["base_map"]["buildings"]
        c = sum(1 for x in bs if x["status"] == "confirmed")
        th = out["base_map"].get("town_hall_level")
        t = (f"Scout read {len(bs)} buildings: {c} confirmed, {len(bs) - c} estimated. "
             f"Town Hall: {('TH' + str(th)) if th else 'not confirmed'}. {cost}")
        if out.get("memory"):
            t += "\n" + out["memory"]["text"]
        return t
    if m == "battle":
        if out["approved"]:
            p = out["plan"]
            t = (f"Recommended plan (approved by the Chief Reviewer): {p['style']}, enter from the "
                 f"{p['entry_side']}. Risks: " + "; ".join(p["risks"]) + f" {cost}")
        else:
            t = "The Chief Reviewer rejected the plan: " + "; ".join(out["chief"]["reasons"]) + f" {cost}"
        if out.get("changes"):
            t += "\nWhat changed: " + "; ".join(out["changes"])
        if out.get("memory"):
            t += "\n" + out["memory"]["text"]
        return t
    if m == "village":
        v = out["village"]
        lines = [v.get("explanation") or ""]
        for a in v["assignments"]:
            lines.append(f"- {a['slot']}: {a['upgrade']}"
                         + (f" ({a['cost']:,} {a['resource']}, {a['time_hours']}h, source {a['data_source']})"
                            if a.get("cost") is not None else " (cost/time not in data table)"))
        lines += [f"- {h['detail']}" for h in v["hero_timeline"]]
        lines += [f"- {w}" for w in v["storage_warnings"]]
        if out.get("missing_info"):
            lines.append("Still missing: " + ", ".join(out["missing_info"]))
        if not out["approved"]:
            lines.insert(0, "Chief Reviewer flagged: " + "; ".join(out["chief"]["reasons"]))
        return "\n".join(x for x in lines if x) + f" {cost}"
    if m == "base_monitor":
        t = "Defense review (estimate, not a guarantee). Likely attack paths:\n" + "\n".join(
            f"- from the {p['entry_side']}: {p['reason']}" for p in out["attack_paths"])
        t += f"\nSuggested fix ({out['fix']['kind']}): {out['fix']['change']} {cost}"
        return t
    if m == "defense_log":
        t = f"Read {len(out['attacks'])} attack(s)."
        if out.get("pattern"):
            t += " " + out["pattern"] + "."
        if out.get("why_lost"):
            t += "\nWhy stars were lost (from what is visible): " + "; ".join(out["why_lost"])
        return t + f" {cost}"
    return f"Done. {cost}"


def run_and_reply(mode: str, **kw) -> dict:
    out = orchestrator.run(mode, **kw)
    buttons = []
    if out.get("status") == "budget_stop":
        buttons = ["Continue with bigger budget"]
    elif out.get("mode") == "scout":
        buttons = ["Plan attack"]
    elif out.get("mode") == "battle":
        buttons = ["Why this entry?", "Re-run Critic", "Reject plan"]
    return reply(_run_text(out), out, buttons, kind=out.get("mode") or "run")


# ---------------- intents ----------------
def handle(text: str, mode: Optional[str] = None) -> dict:
    db.add_chat("user", text)
    t = text.strip()
    low = t.lower()
    p = db.get_profile()

    # Buttons
    if low in ("plan attack", "plan attack fast") or mode == "battle":
        return plan_attack(fast=low.endswith("fast"))
    if low == "village check" or mode == "village":
        return run_and_reply("village")
    if low in ("review my defense", "review my defence") or mode == "base_monitor":
        up = _last_upload("own_base")
        if not up:
            return reply("Upload a screenshot of your own base (choose 'My base') and I'll review it.")
        return run_and_reply("base_monitor", upload_id=up["id"], image_path=up["path"])
    if low == "re-run critic":
        return rerun_critic()
    if low == "reject plan":
        return override_reject(p.get("last_plan_run_id"), "rejected from chat")
    if low == "continue with bigger budget":
        b = p["budget"]
        db.update_profile(budget={"seconds": b["seconds"] * 1.5, "tokens": int(b["tokens"] * 1.5)})
        db.log_override(None, "raise_budget", {"from": b})
        return reply(f"Budget raised to {round(b['seconds'] * 1.5)}s / {int(b['tokens'] * 1.5)} tokens. "
                     "Tap the action again.", buttons=BTN_BATTLE)

    # Army
    if re.search(r"\barmy\b", low) and re.search(r"\d", low):
        army, unknown = parsing.parse_army(t)
        if unknown:
            return reply(f"Which troop or spell is '{unknown[0]}'? I don't want to guess.")
        if army and (army.troops or army.spells or army.heroes):
            db.update_profile(army=army.model_dump(mode="json"))
            th = p.get("town_hall_level")
            res = army_validator.validate(army, th, p)
            txt = (f"Saved your army: {res.troop_housing_used}/{res.troop_capacity or '?'} troop space, "
                   f"{res.spell_housing_used}/{res.spell_capacity or '?'} spell space. ")
            txt += "Army Validator: passed." if res.passed else "Army Validator: not passed. " + "; ".join(
                [c.detail for c in res.checks if not c.passed] + res.cannot_confirm)
            return reply(txt, {"validator": res.model_dump()}, ["Plan attack"], kind="validator")

    # Town Hall
    th = parsing.parse_th(t)
    if th and re.search(r"\b(i am|i'm|im|my)\b", low):
        db.update_profile(town_hall_level=th, town_hall_source="manual")
        return reply(f"Saved: Town Hall {th} (source: manual).")

    # Goal (open choice in the plan)
    if re.search(r"\b(goal|attacking for|i play)\b", low):
        g = "both" if "both" in low else "war" if "war" in low else "multiplayer" if "multi" in low else None
        if g:
            db.update_profile(goal=g)
            return reply(f"Saved: goal is {g} attacks.")

    # Builders / war date / resources (manual entry)
    m = re.search(r"\b(?:i have|my)\s+(\d)\s+builders?\b", low)
    if m:
        db.update_profile(builders=int(m.group(1)))
        return reply(f"Saved: {m.group(1)} builders (source: manual).")

    # Rules
    rule = None
    if low.startswith("rule:"):
        rule = parsing.parse_rule_simple(t[5:].strip()) or {"kind": "custom", "target": "", "text": t[5:].strip()}
    elif re.match(r"^(always|never|keep|don't|do not)\b", low):
        rule = parsing.parse_rule_simple(t)
    if rule:
        db.execute("INSERT INTO user_rules (text, kind, target, created_at) VALUES (?,?,?,?)",
                   (rule["text"], rule["kind"], rule.get("target", ""), db.now_iso()))
        return reply(f"Saved rule ({rule['kind'].replace('_', ' ')}). The Chief Reviewer will check it.")

    # Where are the X?
    m = re.search(r"where (?:are|is) (?:the |my )?(.+?)\??$", low)
    if m:
        own = " my " in f" {low} "
        smap, _ = _last_scout_map("own_base" if own else "enemy_base")
        if not smap:
            return reply("Upload a base screenshot first.")
        hits = scout.find(smap, m.group(1))
        if not hits:
            return reply(f"I could not confirm any {m.group(1)} on this screenshot.")
        c = [h for h in hits if h["status"] == "confirmed"]
        return reply(f"Found {len(hits)} {m.group(1)}: {len(c)} confirmed, {len(hits) - len(c)} estimated. "
                     "Highlighted on the image.", {"highlight": [h["id"] for h in hits], "base_map": smap},
                     kind="highlight")

    # Why this entry?
    if low.startswith("why") and ("entry" in low or "plan" in low or "this" in low):
        rid = p.get("last_plan_run_id")
        if not rid:
            return reply("There is no plan yet. Tap 'Plan attack' first.")
        return reply(f"Here is each agent's actual structured output for run #{rid}.",
                     {"run_id": rid, "logs": db.run_logs(rid)}, kind="agent_log")

    # Enter from the left instead
    side = parsing.parse_side(low)
    if side and re.search(r"\b(enter|attack|start|come in|go in)\b", low):
        return revise_plan(t, side)

    # What is idle right now?
    if "idle" in low or "free right now" in low:
        from .tools import village_scheduler
        vp = village_scheduler.plan(p, db.query("SELECT * FROM timers"), p.get("wishlist") or [],
                                    db.query("SELECT * FROM user_rules"))
        if p.get("builders") is None and not db.query("SELECT id FROM timers"):
            return reply("I can't confirm what is idle: I have no builder count or timers yet. "
                         "Say 'I have 5 builders' or upload your builder screen.")
        return reply("Idle right now: " + (", ".join(vp.idle_slots) or "nothing") + ".", {"village": vp.model_dump()})

    # Remind me when X finishes
    m = re.search(r"remind me when (?:the |my )?(.+?) (?:finishes|is done|ends)", low)
    if m:
        what = m.group(1)
        kind = "lab" if what in ("lab", "laboratory", "research", "lab research") else None
        row = (db.one("SELECT * FROM timers WHERE kind='lab' AND finishes_at IS NOT NULL") if kind else
               db.one("SELECT * FROM timers WHERE (lower(slot) LIKE ? OR lower(what) LIKE ?) AND finishes_at IS NOT NULL",
                      (f"%{what}%", f"%{what}%")))
        if not row:
            return reply(f"I don't have a running timer for {what}. Upload the screen or add the timer, then ask again.")
        db.execute("UPDATE timers SET remind=1 WHERE id=?", (row["id"],))
        return reply(f"OK. I'll remind you 1 hour before and when {row['slot']} finishes ({row['finishes_at']}).")

    # Can I start this hero upgrade before war?
    if "before war" in low and ("hero" in low or any(k in low for k in parsing.HEROES)):
        hero = next((v for k, v in parsing.HEROES.items() if re.search(rf"\b{k}\b", low)), None)
        if not hero:
            return reply("Which hero? (King, Queen, Warden, Royal Champion or Minion Prince)")
        hm = re.search(r"(\d+(?:\.\d+)?)\s*(h|hours?|d|days?)\b", low)
        hours = None
        if hm:
            hours = float(hm.group(1)) * (24 if hm.group(2).startswith("d") else 1)
        else:
            wl = next((w for w in (p.get("wishlist") or []) if w["name"].lower() == hero.lower()), None)
            info = gd.upgrade_info(hero, wl.get("to_level")) if wl else None
            hours = (info or {}).get("time_hours") or (wl or {}).get("time_hours")
        if hours is None:
            return reply(f"How long is the {hero} upgrade? (e.g. 'Queen upgrade 7 days before war?') "
                         "It is not in the data table, so I won't guess.")
        if not p.get("war_start"):
            return reply("I don't know when the next war starts. Connect your clan tag or enter the war start.")
        res = village.hero_before_war(hero, hours, p.get("war_start"))
        return reply(res["detail"] + ".", {"hero_check": res})

    # Replay / defense log question
    if "replay" in low or "why did i lose" in low:
        up = _last_upload("replay") or _last_upload("defense_log")
        if not up:
            return reply("Upload the replay video or defense log screenshot (choose 'Replay' or 'Defense log').")
        return run_defense_log(up)

    # Router fallback: ask one short question instead of guessing
    return reply("Do you want an attack plan, a village check, or a defense review?", buttons=BTN_BATTLE)


def plan_attack(fast: bool = False) -> dict:
    smap, up_id = _last_scout_map("enemy_base")
    up = db.one("SELECT * FROM uploads WHERE id=?", (up_id,)) if up_id else None
    base = {"scout_map": smap} if smap else None
    return run_and_reply("battle", upload_id=up_id, image_path=up["path"] if up else None,
                         fast=fast, base_state=base)


def revise_plan(text: str, side: Optional[str]) -> dict:
    rid = db.get_profile().get("last_plan_run_id")
    if not rid:
        return reply("There is no plan to change yet. Tap 'Plan attack' first.")
    st = orchestrator.state_from_run(rid)
    db.log_override(rid, "change_entry", {"text": text, "side": side})
    return run_and_reply("battle_revise", instruction=text, instruction_side=side, base_state=st, parent_run_id=rid)


def rerun_critic() -> dict:
    rid = db.get_profile().get("last_plan_run_id")
    if not rid:
        return reply("There is no plan yet.")
    st = orchestrator.state_from_run(rid)
    db.log_override(rid, "rerun_critic", {})
    return run_and_reply("rerun_critic", base_state=st, parent_run_id=rid)


def override_reject(run_id: Optional[int], why: str) -> dict:
    if not run_id:
        return reply("There is no plan to reject.")
    db.execute("UPDATE runs SET status='rejected_by_user' WHERE id=?", (run_id,))
    db.log_override(run_id, "reject_plan", {"why": why})
    return reply(f"Plan #{run_id} rejected and logged. Tap 'Plan attack' for a new one, or tell me what to change.",
                 buttons=["Plan attack"])


def run_defense_log(up: dict) -> dict:
    images = [up["path"]]
    if up["kind"] == "video":
        _, frames = scout.resolve_image(up["path"])
        images = frames[:: max(1, len(frames) // 6)][:6]
    return run_and_reply("defense_log", upload_id=up["id"], images=images, image_path=images[0] if images else None)


def handle_upload(upload_id: int) -> dict:
    up = db.one("SELECT * FROM uploads WHERE id=?", (upload_id,))
    purpose = up["purpose"]
    if purpose == "enemy_base":
        db.update_profile(last_enemy_upload_id=upload_id)
        return run_and_reply("scout_only", upload_id=upload_id, image_path=up["path"])
    if purpose == "own_base":
        db.update_profile(last_own_upload_id=upload_id)
        return reply("Got your base. Tap 'Review my defense' to run the review.", buttons=["Review my defense"])
    if purpose == "village":
        return run_and_reply("village", upload_id=upload_id, image_path=up["path"])
    if purpose in ("defense_log", "replay"):
        return run_defense_log(up)
    return reply("Upload saved.")


def record_outcome(run_id: int, stars: int, destruction_pct: int) -> None:
    db.execute("UPDATE runs SET outcome=? WHERE id=?",
               (json.dumps({"stars": stars, "destruction_pct": destruction_pct, "recorded_at": db.now_iso()}), run_id))


def manual_timer(kind: str, slot: str, what: str, hours: Optional[float]) -> int:
    fin = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds") if hours else None
    db.execute("DELETE FROM timers WHERE slot=? AND kind=?", (slot, kind))
    return db.execute("INSERT INTO timers (kind, slot, what, finishes_at, source) VALUES (?,?,?,?,?)",
                      (kind, slot, what, fin, "manual"))


__all__ = ["handle", "handle_upload", "plan_attack", "revise_plan", "rerun_critic", "override_reject",
           "record_outcome", "manual_timer"]
