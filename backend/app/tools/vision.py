"""Vision helpers for the Scout: image quality, quadrant tiles, video frames, OpenCV template matching.
Fixed icons like the Town Hall are matched without the model."""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from ..config import settings
from ..schemas import Building, ImageQuality, Source

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi"}


def load(path: str | Path) -> np.ndarray:
    img = cv2.imread(str(path))
    if img is None:
        raise ValueError(f"Could not read image {path}")
    return img


def blur_score(img: np.ndarray) -> float:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def quality(img: np.ndarray) -> ImageQuality:
    h, w = img.shape[:2]
    score = round(blur_score(img), 1)
    reasons = []
    if min(h, w) < settings.MIN_IMAGE_SIDE:
        reasons.append(f"image is small ({w}x{h}); shorter side should be at least {settings.MIN_IMAGE_SIDE}px")
    if score < settings.BLUR_THRESHOLD:
        reasons.append(f"image looks blurry (sharpness {score} < {settings.BLUR_THRESHOLD})")
    return ImageQuality(ok=not reasons, blur_score=score, width=w, height=h, reason="; ".join(reasons))


def best_frame_from_video(path: str | Path, samples: int = 12) -> tuple[Optional[Path], list[Path]]:
    """Sample frames evenly, save them, return (sharpest frame, all saved frames)."""
    cap = cv2.VideoCapture(str(path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    if total <= 0:
        cap.release()
        return None, []
    out_dir = Path(path).with_suffix("")
    out_dir.mkdir(exist_ok=True)
    frames, best, best_score = [], None, -1.0
    for i in range(samples):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i * (total - 1) / max(samples - 1, 1)))
        ok, frame = cap.read()
        if not ok:
            continue
        p = out_dir / f"frame_{i:02d}.png"
        cv2.imwrite(str(p), frame)
        frames.append(p)
        s = blur_score(frame)
        if s > best_score:
            best, best_score = p, s
    cap.release()
    return best, frames


def tiles(img: np.ndarray, overlap: float = 0.1) -> list[dict]:
    """Split into 4 quadrants with a small overlap. Each tile: png bytes + its box on the full image (0..1)."""
    h, w = img.shape[:2]
    out = []
    for row in range(2):
        for col in range(2):
            x0 = max(0.0, col * 0.5 - overlap / 2)
            y0 = max(0.0, row * 0.5 - overlap / 2)
            x1 = min(1.0, (col + 1) * 0.5 + overlap / 2)
            y1 = min(1.0, (row + 1) * 0.5 + overlap / 2)
            crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            ok, buf = cv2.imencode(".png", crop)
            out.append({"name": ["top-left", "top-right", "bottom-left", "bottom-right"][row * 2 + col],
                        "box": (x0, y0, x1, y1), "png": buf.tobytes()})
    return out


def png_bytes(img: np.ndarray, max_side: int = 1600) -> bytes:
    h, w = img.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1:
        img = cv2.resize(img, (int(w * scale), int(h * scale)))
    return cv2.imencode(".png", img)[1].tobytes()


def tile_to_global(tile_box, x: float, y: float) -> tuple[float, float]:
    x0, y0, x1, y1 = tile_box
    return x0 + x * (x1 - x0), y0 + y * (y1 - y0)


def normalize_type(t: str) -> str:
    t = re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()
    t = re.sub(r"\s+", "_", t)
    return t[:-1] if t.endswith("s") and not t.endswith("ss") else t


def merge(buildings: list[Building], dist: float = 0.035) -> list[Building]:
    """Merge duplicates found in overlapping tile edges: same type, centers closer than `dist`."""
    merged: list[Building] = []
    for b in sorted(buildings, key=lambda b: -b.confidence):
        dup = next((m for m in merged if m.type == b.type and math.hypot(m.x - b.x, m.y - b.y) < dist), None)
        if dup is None:
            merged.append(b)
    for i, b in enumerate(merged):
        b.id = f"{b.type}_{i + 1}"
    return merged


# ---------- template matching (fixed icons, no model) ----------
def _templates() -> list[tuple[str, Optional[int], np.ndarray]]:
    out = []
    d = settings.TEMPLATE_DIR
    if not d.exists():
        return out
    for p in sorted(d.iterdir()):
        if p.suffix.lower() not in IMAGE_EXT:
            continue
        m = re.match(r"([a-z_]+?)(?:_(\d+))?$", p.stem.lower())
        if not m:
            continue
        tpl = cv2.imread(str(p))
        if tpl is not None:
            out.append((m.group(1), int(m.group(2)) if m.group(2) else None, tpl))
    return out


def template_matches(img: np.ndarray, threshold: float = 0.8) -> list[Building]:
    """Match each template in vision_templates/ (e.g. town_hall_13.png). Multi-scale, best hit per template."""
    found = []
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    for btype, level, tpl in _templates():
        tg = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
        best = (0.0, None, None)
        for scale in (0.6, 0.8, 1.0, 1.25, 1.5):
            t = cv2.resize(tg, None, fx=scale, fy=scale)
            if t.shape[0] >= h or t.shape[1] >= w:
                continue
            res = cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(res)
            if mx > best[0]:
                best = (mx, loc, t.shape)
        if best[0] >= threshold:
            (lx, ly), (th, tw) = best[1], best[2]
            found.append(Building(type=btype, level=level, x=(lx + tw / 2) / w, y=(ly + th / 2) / h,
                                  w=tw / w, h=th / h, confidence=round(best[0], 3), status="confirmed",
                                  source=Source.screenshot))
    return found


def side_of(x: float, y: float) -> str:
    """Which side of the base a point is on (for 'attacks came from the left')."""
    dx, dy = x - 0.5, y - 0.5
    ang = math.degrees(math.atan2(dy, dx)) % 360
    sides = ["right", "bottom-right", "bottom", "bottom-left", "left", "top-left", "top", "top-right"]
    return sides[int(((ang + 22.5) % 360) // 45)]
