"""SQLite on local disk. No account needed (plan: Free-first stack)."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from .config import settings

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    kind TEXT NOT NULL,            -- image | video
    purpose TEXT NOT NULL,         -- enemy_base | own_base | village | defense_log | replay
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,            -- battle | village | base_monitor
    created_at TEXT NOT NULL,
    upload_id INTEGER,
    status TEXT NOT NULL,          -- approved | rejected | needs_input | budget_stop | error
    th_level INTEGER,
    features TEXT,                 -- json: building type counts (for memory similarity)
    output TEXT,                   -- json: final output shown to user
    parent_run_id INTEGER,         -- when a plan is revised
    seconds REAL DEFAULT 0,
    tokens INTEGER DEFAULT 0,
    outcome TEXT                   -- json: what happened when the user played it
);
CREATE TABLE IF NOT EXISTS agent_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    agent TEXT NOT NULL,
    output TEXT NOT NULL,          -- the agent's actual structured output
    seconds REAL DEFAULT 0,
    tokens INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS overrides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    action TEXT NOT NULL,          -- reject_plan | edit_army | lock_builder | unlock_builder | rerun_critic | change_entry
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS timers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    slot TEXT NOT NULL,
    what TEXT NOT NULL,
    finishes_at TEXT,
    source TEXT NOT NULL,
    locked INTEGER DEFAULT 0,
    remind INTEGER DEFAULT 0,
    reminded INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL,
    delivered INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS user_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    kind TEXT NOT NULL,
    target TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attacks_on_me (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    upload_id INTEGER,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    payload TEXT,
    created_at TEXT NOT NULL
);
"""

DEFAULT_PROFILE: dict[str, Any] = {
    "player_tag": None,
    "clan_tag": None,
    "town_hall_level": None,
    "town_hall_source": None,
    "army": None,
    "army_capacity": None,         # override when your camps are not maxed
    "spell_capacity": None,
    "unlocked": None,              # {"troops": {...}, "spells": {...}, "heroes": {...}} from API
    "goal": None,                  # multiplayer | war | both  (open choice in plan)
    "builders": None,              # number of builders
    "resources": None,
    "war_start": None,
    "war_source": None,
    "budget": {"seconds": settings.RUN_TIME_BUDGET_S, "tokens": settings.RUN_TOKEN_BUDGET},
    "last_enemy_upload_id": None,
    "last_own_upload_id": None,
    "last_plan_run_id": None,
    "pending_question": None,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(settings.DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


_con: Optional[sqlite3.Connection] = None


def con() -> sqlite3.Connection:
    global _con
    if _con is None:
        _con = connect()
        _con.executescript(SCHEMA)
        _con.commit()
    return _con


def reset_for_tests(path) -> None:
    global _con
    settings.DB_PATH = path
    _con = None


def execute(sql: str, params: tuple = ()) -> int:
    with _lock:
        cur = con().execute(sql, params)
        con().commit()
        return cur.lastrowid


def query(sql: str, params: tuple = ()) -> list[dict]:
    with _lock:
        return [dict(r) for r in con().execute(sql, params).fetchall()]


def one(sql: str, params: tuple = ()) -> Optional[dict]:
    rows = query(sql, params)
    return rows[0] if rows else None


# ---------- profile ----------
def get_profile() -> dict:
    row = one("SELECT data FROM profile WHERE id = 1")
    data = dict(DEFAULT_PROFILE)
    if row:
        data.update(json.loads(row["data"]))
    return data


def update_profile(**changes) -> dict:
    p = get_profile()
    p.update(changes)
    execute("INSERT INTO profile (id, data) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET data = excluded.data",
            (json.dumps(p),))
    return p


# ---------- runs and logs ----------
def create_run(mode: str, upload_id=None, parent_run_id=None) -> int:
    return execute("INSERT INTO runs (mode, created_at, upload_id, status, parent_run_id) VALUES (?,?,?,?,?)",
                   (mode, now_iso(), upload_id, "running", parent_run_id))


def finish_run(run_id: int, status: str, output: Any, seconds: float, tokens: int,
               th_level=None, features=None) -> None:
    execute("UPDATE runs SET status=?, output=?, seconds=?, tokens=?, th_level=?, features=? WHERE id=?",
            (status, json.dumps(output, default=str), seconds, tokens, th_level,
             json.dumps(features) if features is not None else None, run_id))


def log_agent(run_id: int, agent: str, output: Any, seconds: float = 0, tokens: int = 0) -> None:
    seq = (one("SELECT COALESCE(MAX(seq),0) AS s FROM agent_logs WHERE run_id=?", (run_id,)) or {"s": 0})["s"] + 1
    execute("INSERT INTO agent_logs (run_id, seq, agent, output, seconds, tokens, created_at) VALUES (?,?,?,?,?,?,?)",
            (run_id, seq, agent, json.dumps(output, default=str), seconds, tokens, now_iso()))


def run_logs(run_id: int) -> list[dict]:
    rows = query("SELECT * FROM agent_logs WHERE run_id=? ORDER BY seq", (run_id,))
    for r in rows:
        r["output"] = json.loads(r["output"])
    return rows


def get_run(run_id: int) -> Optional[dict]:
    r = one("SELECT * FROM runs WHERE id=?", (run_id,))
    if r:
        for k in ("output", "features", "outcome"):
            r[k] = json.loads(r[k]) if r.get(k) else None
    return r


def log_override(run_id, action: str, detail: Any) -> int:
    return execute("INSERT INTO overrides (run_id, action, detail, created_at) VALUES (?,?,?,?)",
                   (run_id, action, json.dumps(detail, default=str), now_iso()))


def add_alert(text: str, kind: str) -> int:
    return execute("INSERT INTO alerts (created_at, text, kind) VALUES (?,?,?)", (now_iso(), text, kind))


def add_chat(role: str, text: str, payload: Any = None) -> int:
    return execute("INSERT INTO chat (role, text, payload, created_at) VALUES (?,?,?,?)",
                   (role, text, json.dumps(payload, default=str) if payload is not None else None, now_iso()))
