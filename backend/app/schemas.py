"""Structured JSON passed between agents.

Rule (plan: Rules and open choices): every agent returns
result, confidence, assumptions and missing_info.
Every field that holds game data is labeled by source: api, screenshot, manual or simulated.
"""
from __future__ import annotations

from enum import Enum
from typing import Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Source(str, Enum):
    api = "api"
    screenshot = "screenshot"
    manual = "manual"
    simulated = "simulated"


class Envelope(BaseModel, Generic[T]):
    agent: str = ""
    result: T
    confidence: float = Field(ge=0, le=1)
    assumptions: list[str] = []
    missing_info: list[str] = []


# ---------- Scout ----------
class Building(BaseModel):
    id: str = ""
    type: str
    level: Optional[int] = None
    # normalized box on the full image, 0..1
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(default=0.04, ge=0, le=1)
    h: float = Field(default=0.04, ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    status: Literal["confirmed", "estimated"] = "estimated"
    source: Source = Source.screenshot


class ImageQuality(BaseModel):
    ok: bool
    blur_score: float
    width: int
    height: int
    reason: str = ""


class ScoutMap(BaseModel):
    town_hall_level: Optional[int] = None
    town_hall_source: Optional[Source] = None
    buildings: list[Building] = []
    image_quality: ImageQuality
    whose_base: Literal["enemy", "own"] = "enemy"
    notes: list[str] = []


# What the model is asked to return for ONE tile (kept small for an 8b model)
class TileBuilding(BaseModel):
    type: str
    level: Optional[int] = None
    x: float = Field(ge=0, le=1, description="center x inside this tile, 0..1")
    y: float = Field(ge=0, le=1, description="center y inside this tile, 0..1")
    confidence: float = Field(ge=0, le=1)


class TileRead(BaseModel):
    buildings: list[TileBuilding] = []
    town_hall_level: Optional[int] = None
    unreadable: bool = False


# ---------- Army ----------
class ArmyItem(BaseModel):
    name: str
    count: int = Field(ge=1)


class Army(BaseModel):
    troops: list[ArmyItem] = []
    spells: list[ArmyItem] = []
    heroes: list[str] = []
    siege: list[str] = []
    source: Source = Source.manual


class ValidatorCheck(BaseModel):
    check: str
    passed: bool
    detail: str


class ValidatorResult(BaseModel):
    passed: bool
    troop_housing_used: int
    troop_capacity: Optional[int]
    spell_housing_used: int
    spell_capacity: Optional[int]
    capacity_source: str
    checks: list[ValidatorCheck]
    cannot_confirm: list[str] = []


# ---------- Tactician ----------
class Point(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    label: str = ""


class SpellPoint(BaseModel):
    spell: str
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    timing: str = ""


class DeployStep(BaseModel):
    order: int
    what: str
    where: str
    why: str = ""


class AttackPlan(BaseModel):
    label: Literal["recommended"] = "recommended"
    style: str
    goal: Literal["multiplayer", "war", "both"] = "both"
    entry_side: Literal["top", "bottom", "left", "right", "top-left", "top-right", "bottom-left", "bottom-right"]
    entry_point: Point
    funnel_points: list[Point] = []
    spell_points: list[SpellPoint] = []
    target_building_ids: list[str] = []
    deploy_order: list[DeployStep] = []
    hero_timing: str = ""
    risks: list[str] = Field(default_factory=list, min_length=1)


# ---------- Critic ----------
class CriticIssue(BaseModel):
    severity: Literal["low", "medium", "high"]
    issue: str
    fix: str


class CriticReview(BaseModel):
    verdict: Literal["approve", "reject"]
    issues: list[CriticIssue] = []


class AttackPath(BaseModel):
    entry_side: str
    reason: str
    target_building_ids: list[str] = []


class DefenseReview(BaseModel):
    likely_attack_paths: list[AttackPath] = Field(default_factory=list, max_length=3)
    weak_spots: list[str] = []


# ---------- Upgrade and Economy ----------
class Timer(BaseModel):
    id: Optional[int] = None
    kind: Literal["builder", "lab", "hero", "pet", "other"]
    slot: str  # "Builder 2", "Lab", "Archer Queen"
    what: str  # what is upgrading
    finishes_at: Optional[str] = None  # ISO time; None = idle
    source: Source = Source.manual


class Resources(BaseModel):
    gold: Optional[int] = None
    elixir: Optional[int] = None
    dark_elixir: Optional[int] = None
    gold_cap: Optional[int] = None
    elixir_cap: Optional[int] = None
    dark_elixir_cap: Optional[int] = None
    source: Source = Source.manual


class Assignment(BaseModel):
    slot: str
    upgrade: str
    reason: str
    cost: Optional[int] = None
    resource: Optional[str] = None
    time_hours: Optional[float] = None
    data_source: str = "game_data_table"
    affordable: Optional[bool] = None


class HeroWindow(BaseModel):
    hero: str
    busy_until: Optional[str]
    war_start: Optional[str]
    clash: bool
    detail: str


class VillagePlan(BaseModel):
    idle_slots: list[str] = []
    assignments: list[Assignment] = []
    hero_timeline: list[HeroWindow] = []
    storage_warnings: list[str] = []
    explanation: str = ""


# ---------- Chief Reviewer ----------
class RuleCheck(BaseModel):
    rule: str
    passed: bool
    detail: str


class ChiefDecision(BaseModel):
    approved: bool
    reasons: list[str] = []
    rule_checks: list[RuleCheck] = []


class ChiefLLMView(BaseModel):
    approve: bool
    reasons: list[str] = []


# ---------- Intake / router ----------
class UserRuleParsed(BaseModel):
    kind: Literal["keep_hero_available_for_war", "never_upgrade", "never_use_troop", "custom"]
    target: str = ""
    text: str


class ExtractedTimers(BaseModel):
    timers: list[Timer] = []
    resources: Optional[Resources] = None


class AttackLogEntry(BaseModel):
    entry_side: Literal["top", "bottom", "left", "right", "top-left", "top-right", "bottom-left", "bottom-right", "unknown"]
    stars: Optional[int] = Field(default=None, ge=0, le=3)
    destruction_pct: Optional[int] = Field(default=None, ge=0, le=100)
    first_buildings_lost: list[str] = []


class AttackLogRead(BaseModel):
    attacks: list[AttackLogEntry] = []
    why_lost: list[str] = []
