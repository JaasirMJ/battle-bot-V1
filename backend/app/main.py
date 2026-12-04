"""FastAPI backend: uploads, chat, mode endpoints, error handling and logging."""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import chat, db, llm
from .config import settings
from .gamedata import service as gd
from .schemas import Army
from .tools import alert_scheduler, supercell, vision
from .tools.army_validator import validate

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.con()
    task = asyncio.create_task(alert_scheduler.loop())
    yield
    task.cancel()


app = FastAPI(title="Interactive Battle Strategy Bot", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(Exception)
async def on_error(request, exc):  # noqa: ANN001
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"error": str(exc)})


# ---------- health ----------
@app.get("/api/health")
def health():
    return {"model": llm.health(), "game_data_version": gd.version(),
            "supercell_api_key": bool(settings.COC_API_TOKEN), "scout_provider": settings.SCOUT_PROVIDER or settings.MODEL_PROVIDER}


@app.get("/api/gamedata")
def gamedata():
    t = gd.table()
    return {"version": t["version"], "notes": t["notes"],
            "sources": {k: {"source": v.get("source"), "verified": v.get("verified")}
                        for k, v in t.items() if isinstance(v, dict) and "source" in v},
            "troops": t["troops"]["items"], "spells": t["spells"]["items"],
            "attack_styles": gd.attack_styles()}


# ---------- chat ----------
class ChatIn(BaseModel):
    text: str
    mode: Optional[str] = None


@app.post("/api/chat")
def post_chat(body: ChatIn):
    return chat.handle(body.text, body.mode)


@app.get("/api/chat/history")
def chat_history(limit: int = 100):
    rows = db.query("SELECT * FROM chat ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["payload"] = json.loads(r["payload"]) if r["payload"] else None
    return list(reversed(rows))


# ---------- uploads ----------
PURPOSES = {"enemy_base", "own_base", "village", "defense_log", "replay"}


@app.post("/api/upload")
def upload(file: UploadFile = File(...), purpose: str = Form("enemy_base")):
    if purpose not in PURPOSES:
        raise HTTPException(400, f"purpose must be one of {sorted(PURPOSES)}")
    ext = Path(file.filename or "").suffix.lower()
    if ext in vision.IMAGE_EXT:
        kind = "image"
    elif ext in vision.VIDEO_EXT:
        kind = "video"
    else:
        raise HTTPException(400, "upload a screenshot (png/jpg/webp) or a video (mp4/mov/webm)")
    dest = settings.UPLOAD_DIR / f"{uuid.uuid4().hex}{ext}"
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    up_id = db.execute("INSERT INTO uploads (path, kind, purpose, created_at) VALUES (?,?,?,?)",
                       (str(dest), kind, purpose, db.now_iso()))
    db.add_chat("user", f"[uploaded {purpose.replace('_', ' ')}: {file.filename}]", {"upload_id": up_id})
    res = chat.handle_upload(up_id)
    res["upload_id"] = up_id
    return res


@app.get("/api/uploads/{upload_id}/image")
def upload_image(upload_id: int):
    up = db.one("SELECT * FROM uploads WHERE id=?", (upload_id,))
    if not up:
        raise HTTPException(404)
    path = up["path"]
    if up["kind"] == "video":
        from .agents.scout import resolve_image
        path, _ = resolve_image(path)
        if not path:
            raise HTTPException(404, "no readable frame")
    return FileResponse(path)


@app.get("/api/uploads/latest")
def latest_uploads():
    out = {}
    for p in PURPOSES:
        r = db.one("SELECT id, kind, created_at FROM uploads WHERE purpose=? ORDER BY id DESC LIMIT 1", (p,))
        out[p] = r
    return out


# ---------- profile ----------
@app.get("/api/profile")
def get_profile():
    return db.get_profile()


class ProfileIn(BaseModel):
    player_tag: Optional[str] = None
    clan_tag: Optional[str] = None
    town_hall_level: Optional[int] = None
    army_capacity: Optional[int] = None
    spell_capacity: Optional[int] = None
    goal: Optional[str] = None
    builders: Optional[int] = None
    resources: Optional[dict] = None
    war_start: Optional[str] = None
    wishlist: Optional[list[dict]] = None
    budget: Optional[dict] = None


@app.put("/api/profile")
def put_profile(body: ProfileIn):
    changes: dict[str, Any] = {k: v for k, v in body.model_dump().items() if v is not None}
    if "town_hall_level" in changes:
        changes["town_hall_source"] = "manual"
    if "war_start" in changes:
        changes["war_source"] = "manual"
    if "resources" in changes:
        changes["resources"] = {**changes["resources"], "source": "manual"}
    return db.update_profile(**changes)


@app.post("/api/profile/sync")
def sync_profile():
    """Pull profile, troop/hero/spell levels and war data from the Supercell API."""
    p = db.get_profile()
    if not p.get("player_tag"):
        raise HTTPException(400, "Set your player tag first")
    try:
        pl = supercell.player(p["player_tag"])
    except supercell.CocApiError as e:
        raise HTTPException(400, str(e))
    changes = {"town_hall_level": pl["town_hall_level"], "town_hall_source": "api", "unlocked": pl["unlocked"],
               "clan_tag": p.get("clan_tag") or pl["clan_tag"], "player_name": pl["name"]}
    war = None
    if changes["clan_tag"]:
        try:
            war = supercell.current_war(changes["clan_tag"])
            if war.get("state") in ("preparation", "inWar") and war.get("start"):
                changes.update(war_start=war["start"], war_source="api")
        except supercell.CocApiError as e:
            war = {"error": str(e)}
        cwl = supercell.cwl_group(changes["clan_tag"])
        changes["cwl"] = cwl
    prof = db.update_profile(**changes)
    return {"profile": prof, "war": war}


# ---------- army ----------
@app.post("/api/army/validate")
def army_validate(army: Army):
    p = db.get_profile()
    return validate(army, p.get("town_hall_level"), p)


# ---------- runs, memory, outcome ----------
@app.get("/api/runs")
def runs(limit: int = 30):
    return db.query("SELECT id, mode, created_at, status, th_level, seconds, tokens, parent_run_id, outcome "
                    "FROM runs ORDER BY id DESC LIMIT ?", (limit,))


@app.get("/api/runs/active")
def active_run():
    r = db.one("SELECT id, mode, created_at FROM runs WHERE status='running' ORDER BY id DESC LIMIT 1")
    if not r:
        return {"run": None, "logs": []}
    return {"run": r, "logs": db.run_logs(r["id"])}


@app.get("/api/runs/{run_id}")
def run_detail(run_id: int):
    r = db.get_run(run_id)
    if not r:
        raise HTTPException(404)
    return {"run": r, "logs": db.run_logs(run_id),
            "overrides": db.query("SELECT * FROM overrides WHERE run_id=? ORDER BY id", (run_id,))}


class OutcomeIn(BaseModel):
    stars: int
    destruction_pct: int


@app.post("/api/runs/{run_id}/outcome")
def outcome(run_id: int, body: OutcomeIn):
    chat.record_outcome(run_id, body.stars, body.destruction_pct)
    return {"ok": True}


# ---------- overrides (all logged) ----------
class OverrideIn(BaseModel):
    action: str  # reject_plan | edit_army | lock_builder | unlock_builder | rerun_critic
    run_id: Optional[int] = None
    detail: Optional[dict] = None


@app.post("/api/override")
def override(body: OverrideIn):
    d = body.detail or {}
    if body.action == "reject_plan":
        return chat.override_reject(body.run_id, d.get("why", "rejected in war room"))
    if body.action == "edit_army":
        army = Army(**d)
        db.update_profile(army=army.model_dump(mode="json"))
        db.log_override(body.run_id, "edit_army", d)
        p = db.get_profile()
        return {"validator": validate(army, p.get("town_hall_level"), p).model_dump()}
    if body.action in ("lock_builder", "unlock_builder"):
        slot = d.get("slot")
        if not slot:
            raise HTTPException(400, "detail.slot required")
        if not db.one("SELECT id FROM timers WHERE slot=?", (slot,)):
            db.execute("INSERT INTO timers (kind, slot, what, finishes_at, source) VALUES ('builder',?,?,NULL,'manual')",
                       (slot, "(locked)"))
        db.execute("UPDATE timers SET locked=? WHERE slot=?", (1 if body.action == "lock_builder" else 0, slot))
        db.log_override(body.run_id, body.action, d)
        return {"ok": True}
    if body.action == "rerun_critic":
        return chat.rerun_critic()
    raise HTTPException(400, "unknown action")


@app.get("/api/overrides")
def overrides():
    return db.query("SELECT * FROM overrides ORDER BY id DESC LIMIT 100")


# ---------- village: timers, rules, alerts ----------
class TimerIn(BaseModel):
    kind: str
    slot: str
    what: str
    hours_left: Optional[float] = None


@app.get("/api/timers")
def timers():
    return db.query("SELECT * FROM timers ORDER BY finishes_at IS NULL, finishes_at")


@app.post("/api/timers")
def add_timer(body: TimerIn):
    return {"id": chat.manual_timer(body.kind, body.slot, body.what, body.hours_left)}


@app.delete("/api/timers/{timer_id}")
def del_timer(timer_id: int):
    db.execute("DELETE FROM timers WHERE id=?", (timer_id,))
    return {"ok": True}


class RuleIn(BaseModel):
    text: str


@app.get("/api/rules")
def rules():
    return db.query("SELECT * FROM user_rules ORDER BY id")


@app.post("/api/rules")
def add_rule(body: RuleIn):
    return chat.handle("rule: " + body.text)


@app.delete("/api/rules/{rule_id}")
def del_rule(rule_id: int):
    db.execute("DELETE FROM user_rules WHERE id=?", (rule_id,))
    return {"ok": True}


@app.get("/api/alerts")
def alerts():
    return alert_scheduler.pending_for_browser()


@app.get("/api/alerts/all")
def all_alerts():
    return db.query("SELECT * FROM alerts ORDER BY id DESC LIMIT 50")


@app.get("/api/attacks")
def attacks():
    return db.query("SELECT * FROM attacks_on_me ORDER BY id DESC LIMIT 50")
