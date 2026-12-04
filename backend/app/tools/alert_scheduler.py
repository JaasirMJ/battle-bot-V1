"""Alert Scheduler: reads the timers you give it and sends reminders.
Browser notifications by default (the web app polls /api/alerts); Telegram / Discord optional.
It never touches the game."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import requests

from .. import db
from ..config import settings
from . import village_scheduler

log = logging.getLogger("alerts")


def _send_external(text: str) -> None:
    if settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID:
        try:
            requests.post(f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage",
                          json={"chat_id": settings.TELEGRAM_CHAT_ID, "text": text}, timeout=10)
        except requests.RequestException as e:
            log.warning("telegram failed: %s", e)
    if settings.DISCORD_WEBHOOK_URL:
        try:
            requests.post(settings.DISCORD_WEBHOOK_URL, json={"content": text}, timeout=10)
        except requests.RequestException as e:
            log.warning("discord failed: %s", e)


def alert(text: str, kind: str) -> None:
    db.add_alert(text, kind)
    _send_external(text)


def _dt(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def tick(now: datetime | None = None) -> list[str]:
    """One pass. Returns the alert texts it created (also used by tests)."""
    now = now or datetime.now(timezone.utc)
    sent = []
    profile = db.get_profile()
    timers = db.query("SELECT * FROM timers")
    for t in timers:
        if not t["finishes_at"]:
            continue
        end = _dt(t["finishes_at"])
        label = "Lab research" if t["kind"] == "lab" else f"{t['slot']} ({t['what']})"
        if t["remind"] and t["reminded"] < 1 and now < end <= now + timedelta(hours=1):
            mins = int((end - now).total_seconds() // 60)
            txt = f"{label} ends in {'1 hour' if mins >= 55 else f'{mins} minutes'}"
            alert(txt, "timer_soon")
            sent.append(txt)
            db.execute("UPDATE timers SET reminded=1 WHERE id=?", (t["id"],))
        if t["reminded"] < 2 and end <= now:
            if t["kind"] == "builder":
                vp = village_scheduler.plan(profile, db.query("SELECT * FROM timers WHERE id != ?", (t["id"],)),
                                            profile.get("wishlist") or [], db.query("SELECT * FROM user_rules"), now)
                sug = next((a.upgrade for a in vp.assignments if a.slot != "Lab"), None)
                txt = f"{t['slot']} is free." + (f" Suggested next upgrade: {sug}" if sug else
                                                  " Add upgrades to your wishlist to get a suggestion")
            elif t["kind"] == "lab":
                txt = "Lab is free. Queue the next research"
            else:
                txt = f"{label} finished"
            alert(txt, "timer_done")
            sent.append(txt)
            db.execute("UPDATE timers SET reminded=2, finishes_at=NULL WHERE id=?", (t["id"],))

    # storages: once per day per resource
    res = profile.get("resources") or {}
    for r in ("gold", "elixir", "dark_elixir"):
        v, cap = res.get(r), res.get(f"{r}_cap")
        if v is not None and cap and v >= 0.9 * cap:
            recent = db.one("SELECT id FROM alerts WHERE kind=? AND created_at > ?",
                            (f"storage_{r}", (now - timedelta(days=1)).isoformat(timespec="seconds")))
            if not recent:
                txt = f"{r.replace('_', ' ').title()} storage is nearly full. Spend it or queue an upgrade"
                alert(txt, f"storage_{r}")
                sent.append(txt)
    return sent


async def loop() -> None:
    while True:
        try:
            await asyncio.to_thread(tick)
        except Exception as e:  # noqa: BLE001
            log.exception("alert tick failed: %s", e)
        await asyncio.sleep(settings.ALERT_POLL_SECONDS)


def pending_for_browser() -> list[dict]:
    rows = db.query("SELECT * FROM alerts WHERE delivered=0 ORDER BY id")
    if rows:
        db.execute(f"UPDATE alerts SET delivered=1 WHERE id IN ({','.join(str(r['id']) for r in rows)})")
    return rows

