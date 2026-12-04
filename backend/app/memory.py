"""Memory of past runs: every run is saved; a new plan shows "last time on a similar base..."."""
from __future__ import annotations

import math
from collections import Counter
from typing import Optional

from . import db


def features(scout_map: dict) -> dict:
    return dict(Counter(b["type"] for b in scout_map.get("buildings", [])))


def _cos(a: dict, b: dict) -> float:
    keys = set(a) | set(b)
    dot = sum(a.get(k, 0) * b.get(k, 0) for k in keys)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def similar_run(th: Optional[int], feats: dict, exclude_run: Optional[int] = None,
                min_sim: float = 0.8) -> Optional[dict]:
    rows = db.query("SELECT * FROM runs WHERE mode='battle' AND status='approved' AND features IS NOT NULL "
                    "ORDER BY id DESC LIMIT 200")
    best, best_s = None, 0.0
    for r in rows:
        if exclude_run and r["id"] == exclude_run:
            continue
        if th is not None and r["th_level"] is not None and abs(r["th_level"] - th) > 0:
            continue
        run = db.get_run(r["id"])
        s = _cos(feats, run["features"] or {})
        if s > best_s:
            best, best_s = run, s
    if best is None or best_s < min_sim:
        return None
    plan = (best["output"] or {}).get("plan", {})
    return {
        "run_id": best["id"],
        "similarity": round(best_s, 2),
        "created_at": best["created_at"],
        "style": plan.get("style"),
        "entry_side": plan.get("entry_side"),
        "outcome": best.get("outcome"),
        "text": (f"Last time on a similar base (run #{best['id']}, {round(best_s * 100)}% similar) "
                 f"the plan was {plan.get('style', '?')} from the {plan.get('entry_side', '?')}"
                 + (f" and you got {best['outcome'].get('stars')} stars, {best['outcome'].get('destruction_pct')}%."
                    if best.get("outcome") else ". You did not record a result for it.")),
    }
