"""Scout: reads screenshots (split into tiles) into a base map with confirmed/estimated flags."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from .. import llm
from ..budget import RunBudget
from ..config import settings
from ..schemas import Building, ScoutMap, Source, TileRead
from ..tools import vision
from . import prompts


def resolve_image(path: str) -> tuple[Optional[str], list[str]]:
    """For a video, pick the sharpest frame. Returns (image path, all frames)."""
    if Path(path).suffix.lower() in vision.VIDEO_EXT:
        best, frames = vision.best_frame_from_video(path)
        return (str(best) if best else None), [str(f) for f in frames]
    return path, [path]


def run(path: str, budget: RunBudget, whose: str = "enemy", known_th: Optional[int] = None) -> tuple[ScoutMap, dict]:
    t0 = time.monotonic()
    tokens0 = budget.tokens
    img_path, _ = resolve_image(path)
    if not img_path:
        q = vision.ImageQuality(ok=False, blur_score=0, width=0, height=0, reason="could not read any frame from the video")
        return ScoutMap(image_quality=q, whose_base=whose), {"seconds": 0, "tokens": 0}
    img = vision.load(img_path)
    q = vision.quality(img)
    if not q.ok:
        # A blurry image triggers a request for a clearer one, not a guess.
        return ScoutMap(image_quality=q, whose_base=whose,
                        notes=["Low image quality: upload a clearer screenshot"]), {"seconds": 0, "tokens": 0}

    # 1) fixed icons by template matching, no model
    tpl = vision.template_matches(img)
    found: list[Building] = list(tpl)

    # 2) each quadrant read by the model
    th_reads: list[int] = []
    unreadable_tiles = []
    for tile in vision.tiles(img):
        read, _meta = llm.call("scout", prompts.SCOUT_TILE,
                               f"This is the {tile['name']} quarter of the {whose} base.", TileRead, budget,
                               images=[tile["png"]])
        if read.unreadable:
            unreadable_tiles.append(tile["name"])
        if read.town_hall_level:
            th_reads.append(read.town_hall_level)
        for b in read.buildings:
            gx, gy = vision.tile_to_global(tile["box"], b.x, b.y)
            found.append(Building(
                type=vision.normalize_type(b.type), level=b.level, x=round(gx, 4), y=round(gy, 4),
                confidence=b.confidence,
                status="confirmed" if b.confidence >= settings.SCOUT_CONFIRM_THRESHOLD else "estimated",
                source=Source.screenshot))

    buildings = vision.merge(found)
    # a template hit confirms the merged building of the same type at that spot
    for b in buildings:
        if any(t.type == b.type and abs(t.x - b.x) < 0.035 and abs(t.y - b.y) < 0.035 for t in tpl):
            b.status = "confirmed"

    # Town Hall level: template > consistent model reads > what the player told us
    th, th_src = None, None
    tpl_th = next((b.level for b in tpl if b.type == "town_hall" and b.level), None)
    notes = []
    if tpl_th:
        th, th_src = tpl_th, Source.screenshot
    elif th_reads and len(set(th_reads)) == 1:
        th, th_src = th_reads[0], Source.screenshot
    elif th_reads:
        notes.append(f"Tiles disagree on the Town Hall level ({sorted(set(th_reads))}); not confirmed")
    if th is None and known_th and whose == "own":
        th, th_src = known_th, Source.manual
    if unreadable_tiles:
        notes.append(f"Could not read: {', '.join(unreadable_tiles)}")

    smap = ScoutMap(town_hall_level=th, town_hall_source=th_src, buildings=buildings,
                    image_quality=q, whose_base=whose, notes=notes)
    return smap, {"seconds": round(time.monotonic() - t0, 2), "tokens": budget.tokens - tokens0,
                  "image": img_path}


def find(smap: dict, query: str) -> list[dict]:
    """'where are the Air Defenses?' -> matching buildings on the map."""
    key = vision.normalize_type(query)
    key = key.replace("the_", "").replace("my_", "")
    out = []
    for b in smap.get("buildings", []):
        if b["type"] == key or key in b["type"] or b["type"] in key:
            out.append(b)
    return out
