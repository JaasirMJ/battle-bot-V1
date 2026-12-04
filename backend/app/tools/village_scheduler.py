"""Rule-based scheduler: fills builders and lab by priority, checks resources,
and builds a hero-downtime timeline against war dates. No AI involved."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from ..gamedata import service as gd
from ..schemas import Assignment, HeroWindow, VillagePlan


def _dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _cost_and_time(item: dict) -> tuple[Optional[int], Optional[str], Optional[float], str]:
    """Data table first; otherwise what you entered (labeled manual); otherwise unknown."""
    info = gd.upgrade_info(item["name"], item.get("to_level"))
    if info:
        return info.get("cost"), info.get("resource"), info.get("time_hours"), f"game_data_{gd.version()}"
    if item.get("cost") is not None or item.get("time_hours") is not None:
        return item.get("cost"), item.get("resource"), item.get("time_hours"), "manual"
    return None, item.get("resource"), None, "unknown"


def _breaks_rule(item: dict, rules: list[dict]) -> Optional[str]:
    for r in rules:
        if r["kind"] == "never_upgrade" and r.get("target") and r["target"].lower() in item["name"].lower():
            return f"your rule: \"{r['text']}\""
    return None


def hero_war_check(hero: str, hours: Optional[float], war_start: Optional[str], now: datetime) -> HeroWindow:
    ws = _dt(war_start)
    if hours is None:
        return HeroWindow(hero=hero, busy_until=None, war_start=war_start, clash=False,
                          detail="I can't confirm: the upgrade time is not in the data table or your entry")
    end = now + timedelta(hours=hours)
    if ws is None:
        return HeroWindow(hero=hero, busy_until=end.isoformat(timespec="minutes"), war_start=None, clash=False,
                          detail="No war date known (connect clan tag or enter it)")
    clash = end > ws
    return HeroWindow(hero=hero, busy_until=end.isoformat(timespec="minutes"), war_start=war_start, clash=clash,
                      detail=(f"This {hero} upgrade would still be running when war starts. Hold it"
                              if clash else f"{hero} finishes before war starts"))


def plan(profile: dict, timers: list[dict], wishlist: list[dict], rules: list[dict],
         now: Optional[datetime] = None) -> VillagePlan:
    now = now or datetime.now(timezone.utc)
    vp = VillagePlan()
    builders = profile.get("builders")
    res = dict(profile.get("resources") or {})
    war_start = profile.get("war_start")
    keep_heroes = {r["target"].lower() for r in rules if r["kind"] == "keep_hero_available_for_war" and r.get("target")}
    keep_all_heroes = any(r["kind"] == "keep_hero_available_for_war" and not r.get("target") for r in rules)

    def busy(t):
        f = _dt(t.get("finishes_at"))
        return f is not None and f > now

    builder_timers = [t for t in timers if t["kind"] == "builder"]
    busy_builders = [t for t in builder_timers if busy(t)]
    locked = {t["slot"] for t in timers if t.get("locked")}
    lab_busy = any(busy(t) for t in timers if t["kind"] == "lab")

    # idle slots
    idle: list[str] = []
    if builders is None:
        vp.explanation = "I can't confirm how many builders you have. Tell me, or upload your builder screen. "
        named = {t["slot"] for t in builder_timers}
        idle = sorted(s for s in named if s not in {t["slot"] for t in busy_builders} and s not in locked)
    else:
        busy_slots = {t["slot"] for t in busy_builders}
        for i in range(1, int(builders) + 1):
            s = f"Builder {i}"
            if s not in busy_slots and s not in locked:
                idle.append(s)
        # timers saved with other slot names still count as busy
        extra_busy = len([t for t in busy_builders if not t["slot"].startswith("Builder ")])
        idle = idle[: max(0, len(idle) - extra_busy)]
    if not lab_busy and "Lab" not in locked:
        idle.append("Lab")
    vp.idle_slots = idle

    # hero timeline for heroes currently upgrading
    for t in timers:
        if t["kind"] == "hero" and busy(t):
            ws = _dt(war_start)
            clash = bool(ws and _dt(t["finishes_at"]) > ws)
            vp.hero_timeline.append(HeroWindow(
                hero=t["slot"], busy_until=t["finishes_at"], war_start=war_start, clash=clash,
                detail="busy through war start" if clash else "free before war" if ws else "no war date known"))

    # fill slots by priority
    pr_b = gd.table()["priorities"]["builders"]
    pr_l = gd.table()["priorities"]["lab"]
    cands = sorted(wishlist, key=lambda w: (pr_l if w.get("slot_type") == "lab" else pr_b).index(w["category"])
                   if w.get("category") in (pr_l if w.get("slot_type") == "lab" else pr_b) else 99)
    used = set()
    for slot in idle:
        want_lab = slot == "Lab"
        for i, item in enumerate(cands):
            if i in used or (item.get("slot_type") == "lab") != want_lab:
                continue
            reason_block = _breaks_rule(item, rules)
            if reason_block:
                continue
            cost, resource, hours, src = _cost_and_time(item)
            if item.get("category") == "hero":
                hw = hero_war_check(item["name"], hours, war_start, now)
                hero_rule = keep_all_heroes or item["name"].lower() in keep_heroes
                if hw.clash or (hero_rule and hours is None and war_start):
                    vp.hero_timeline.append(hw)
                    continue
            affordable = None
            if cost is not None and resource and res.get(resource) is not None:
                affordable = res[resource] >= cost
                if not affordable:
                    continue
                res[resource] -= cost
            used.add(i)
            vp.assignments.append(Assignment(
                slot=slot, upgrade=item["name"] + (f" to level {item['to_level']}" if item.get("to_level") else ""),
                reason=f"highest priority idle item ({item.get('category', 'uncategorised')})",
                cost=cost, resource=resource, time_hours=hours, data_source=src, affordable=affordable))
            break

    # storage warnings
    full = profile.get("resources") or {}
    for r in ("gold", "elixir", "dark_elixir"):
        v, cap = full.get(r), full.get(f"{r}_cap")
        if v is not None and cap:
            if v >= 0.9 * cap:
                vp.storage_warnings.append(f"{r.replace('_', ' ').title()} storage is nearly full "
                                           f"({v:,}/{cap:,}). Spend it or queue an upgrade")
    return vp
