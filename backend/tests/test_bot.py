from datetime import datetime, timedelta, timezone

from app import db, llm, memory, orchestrator
from app.agents import monitor, parsing, village
from app.schemas import Army, ArmyItem
from app.tools import alert_scheduler, army_validator, village_scheduler

from .conftest import APPROVE, CHIEF_OK, REJECT, TILE, FakeModel, env, plan


def ed_army():
    return Army(troops=[ArmyItem(name="Electro Dragon", count=10)], heroes=["any hero"] * 4,
                spells=[ArmyItem(name="Rage", count=3), ArmyItem(name="Freeze", count=3)])


# ---------- Army Validator (plain code) ----------
def test_validator_passes_th13():
    r = army_validator.validate(ed_army(), 13, {})
    assert r.passed, r
    assert r.troop_housing_used == 300 and r.troop_capacity == 300
    assert r.spell_housing_used == 9 and r.spell_capacity == 11


def test_validator_fails_over_capacity_and_locked_troop():
    r = army_validator.validate(ed_army(), 10, {})
    assert not r.passed
    failed = {c.check for c in r.checks if not c.passed}
    assert "Electro Dragon unlocked" in failed and "troop housing" in failed


def test_validator_cannot_confirm_unknowns():
    r = army_validator.validate(Army(troops=[ArmyItem(name="Mega Wizard", count=2)]), 13, {})
    assert not r.passed and any("Mega Wizard" in c for c in r.cannot_confirm)
    r2 = army_validator.validate(ed_army(), None, {})
    assert not r2.passed and r2.troop_capacity is None
    r3 = army_validator.validate(Army(spells=[ArmyItem(name="Rage", count=1)]), 17, {})
    assert any("Spell capacity for TH17" in c for c in r3.cannot_confirm)  # not in data table -> ask


def test_parse_plan_example_army():
    army, unknown = parsing.parse_army("my army is 10 Electro Dragons, 4 heroes, 3 Rage, 3 Freeze")
    assert not unknown
    assert army.troops[0].name == "Electro Dragon" and army.troops[0].count == 10
    assert len(army.heroes) == 4
    assert {s.name: s.count for s in army.spells} == {"Rage": 3, "Freeze": 3}
    _, unk = parsing.parse_army("my army is 5 dragonz2000")
    assert unk


# ---------- Battle pipeline ----------
def _setup_profile():
    db.update_profile(town_hall_level=13, army=ed_army().model_dump(mode="json"))


def test_battle_pipeline_with_one_revision(sharp_image):
    _setup_profile()
    fm = FakeModel({"scout": [TILE], "tactician": [plan()], "critic": [REJECT, APPROVE], "chief": [CHIEF_OK]})
    llm.set_override(fm)
    out = orchestrator.run("battle", image_path=sharp_image)
    assert out["status"] == "approved", out
    assert out["critic_passes"] == 2
    assert fm.calls.count("tactician") == 2
    assert out["plan"]["label"] == "recommended"
    assert out["overlay"]["targets"][0]["id"] == "air_defense_1"
    statuses = {b["status"] for b in out["base_map"]["buildings"]}
    assert statuses == {"confirmed", "estimated"}
    agents = [l["agent"] for l in db.run_logs(out["run_id"])]
    assert agents[:4] == ["intake", "scout", "tactician", "army_validator"]
    assert agents[-1] == "chief_reviewer"
    assert out["budget"]["tokens"] > 0


def test_revision_loop_capped_at_two(sharp_image):
    _setup_profile()
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan()], "critic": [REJECT], "chief": [CHIEF_OK]}))
    out = orchestrator.run("battle", image_path=sharp_image)
    assert out["critic_passes"] == 3  # first pass + 2 revisions
    assert out["status"] == "rejected" and not out["approved"]


def test_invented_building_is_rejected_by_code(sharp_image):
    _setup_profile()
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan(targets=("eagle_artillery_1",))],
                                "critic": [APPROVE], "chief": [CHIEF_OK]}))
    out = orchestrator.run("battle", image_path=sharp_image)
    assert not out["approved"]
    assert any("not on the base map" in i["issue"] for i in out["critic"]["issues"])


def test_too_many_spells_rejected(sharp_image):
    _setup_profile()
    sp = (("Freeze", 0.4, 0.4),) * 4  # army has 3 Freeze
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan(spells=sp)], "critic": [APPROVE],
                                "chief": [CHIEF_OK]}))
    out = orchestrator.run("battle", image_path=sharp_image)
    assert not out["approved"]


def test_chief_blocks_when_validator_fails(sharp_image):
    db.update_profile(town_hall_level=10, army=ed_army().model_dump(mode="json"))
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan()], "critic": [APPROVE], "chief": [CHIEF_OK]}))
    out = orchestrator.run("battle", image_path=sharp_image)
    assert not out["approved"]
    assert any("Army Validator" in r for r in out["chief"]["reasons"])


def test_blurry_image_asks_for_clearer(blurry_image):
    _setup_profile()
    llm.set_override(FakeModel({"scout": [TILE]}))
    out = orchestrator.run("battle", image_path=blurry_image)
    assert out["status"] == "needs_input" and "clearer" in out["question"]


def test_intake_asks_before_guessing(sharp_image):
    out = orchestrator.run("battle", image_path=sharp_image)
    assert out["status"] == "needs_input" and "Town Hall" in out["question"]


def test_budget_stop_and_ask(sharp_image):
    _setup_profile()
    from app.budget import RunBudget
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan()], "critic": [APPROVE], "chief": [CHIEF_OK]}))
    out = orchestrator.run("battle", image_path=sharp_image, budget=RunBudget(max_tokens=250))
    assert out["status"] == "budget_stop"
    assert out["stop_detail"]["what"] == "tokens"


def test_bad_json_retried_once(sharp_image):
    _setup_profile()
    llm.set_override(FakeModel({"scout": ["not json", TILE], "tactician": [plan()], "critic": [APPROVE],
                                "chief": [CHIEF_OK]}))
    out = orchestrator.run("battle", image_path=sharp_image)
    assert out["status"] == "approved"


def test_fast_path_single_pass(sharp_image):
    _setup_profile()
    fm = FakeModel({"scout": [TILE], "tactician": [plan()]})
    llm.set_override(fm)
    out = orchestrator.run("battle", image_path=sharp_image, fast=True)
    assert out["approved"] and "critic" not in fm.calls and "chief" not in fm.calls


def test_revise_enter_from_left_shows_changes(sharp_image):
    _setup_profile()
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan(), plan(entry="left")],
                                "critic": [APPROVE], "chief": [CHIEF_OK]}))
    first = orchestrator.run("battle", image_path=sharp_image)
    st = orchestrator.state_from_run(first["run_id"])
    out = orchestrator.run("battle_revise", instruction="enter from the left instead", instruction_side="left",
                           base_state=st, parent_run_id=first["run_id"])
    assert out["approved"] and out["plan"]["entry_side"] == "left"
    assert any("entry side: bottom -> left" in c for c in out["changes"])


def test_memory_last_time_on_similar_base(sharp_image):
    _setup_profile()
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan()], "critic": [APPROVE], "chief": [CHIEF_OK]}))
    first = orchestrator.run("battle", image_path=sharp_image)
    from app import chat
    chat.record_outcome(first["run_id"], 2, 85)
    second = orchestrator.run("battle", image_path=sharp_image)
    assert second["memory"] and second["memory"]["run_id"] == first["run_id"]
    assert "2 stars" in second["memory"]["text"]
    assert memory.features(second["base_map"])["air_defense"] == 4


# ---------- Village ----------
def test_scheduler_holds_hero_before_war_and_fills_builders():
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    war = (now + timedelta(days=2)).isoformat()
    prof = {"builders": 2, "war_start": war,
            "resources": {"gold": 9_500_000, "gold_cap": 10_000_000, "dark_elixir": 300_000},
            "wishlist": [{"name": "Archer Queen", "category": "hero", "time_hours": 168, "cost": 200000,
                          "resource": "dark_elixir"},
                         {"name": "Inferno Tower", "category": "defense", "time_hours": 100, "cost": 1000,
                          "resource": "gold"},
                         {"name": "Gold Mine", "category": "resource"}]}
    vp = village_scheduler.plan(prof, [], prof["wishlist"], [], now)
    ups = [a.upgrade for a in vp.assignments]
    assert "Archer Queen" not in ups and "Inferno Tower" in ups and "Gold Mine" in ups
    assert any(h.clash and "Hold it" in h.detail for h in vp.hero_timeline)
    assert vp.storage_warnings and "nearly full" in vp.storage_warnings[0]
    gm = next(a for a in vp.assignments if a.upgrade == "Gold Mine")
    assert gm.cost is None and gm.data_source == "unknown"  # never invents a cost


def test_village_chief_strips_invented_numbers():
    e = env({"idle_slots": ["Builder 1"], "assignments": [], "hero_timeline": [], "storage_warnings": [],
             "explanation": "Upgrade costs 450000 gold."})
    out = village.chief(e, [])
    assert out["result"]["approved"]
    assert "removed" in e["result"]["explanation"]


def test_village_rule_keep_queen_for_war():
    war = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    e = env({"idle_slots": ["Builder 1"], "hero_timeline": [], "storage_warnings": [], "explanation": "",
             "assignments": [{"slot": "Builder 1", "upgrade": "Archer Queen", "reason": "x", "time_hours": None}]})
    rule = parsing.parse_rule_simple("keep my Queen available for war")
    assert rule["kind"] == "keep_hero_available_for_war" and rule["target"] == "Archer Queen"
    out = village.chief(e, [rule], war)
    assert not out["result"]["approved"]


def test_alert_builder_free_with_suggestion():
    db.update_profile(builders=2, wishlist=[{"name": "Inferno Tower", "category": "defense"}])
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    db.execute("INSERT INTO timers (kind, slot, what, finishes_at, source) VALUES ('builder','Builder 2','Cannon',?, 'manual')",
               (past,))
    soon = (datetime.now(timezone.utc) + timedelta(minutes=59)).isoformat()
    db.execute("INSERT INTO timers (kind, slot, what, finishes_at, source, remind) VALUES ('lab','Lab','Rage',?, 'manual', 1)",
               (soon,))
    sent = alert_scheduler.tick()
    assert any(s.startswith("Builder 2 is free. Suggested next upgrade: Inferno Tower") for s in sent)
    assert "Lab research ends in 1 hour" in sent
    assert alert_scheduler.tick() == []  # no duplicates


# ---------- Base Monitor ----------
def test_attack_pattern():
    a = [{"entry_side": "left"}] * 3
    assert monitor.attack_pattern(a) == "Your last 3 attackers all entered from the left"


def test_base_monitor_pipeline(sharp_image):
    db.update_profile(town_hall_level=13)
    review = env({"likely_attack_paths": [{"entry_side": "left", "reason": "no air defense cover",
                                           "target_building_ids": ["air_defense_1"]}], "weak_spots": ["left"]})
    fix = env({"change": "move an air defense to the left", "kind": "layout", "closes_path": "left"})
    llm.set_override(FakeModel({"scout": [TILE], "critic": [review], "upgrade_economy": [fix]}))
    out = orchestrator.run("base_monitor", image_path=sharp_image)
    assert out["approved"] and out["fix"]["label"] == "estimate"


# ---------- Chat ----------
def test_chat_flow(sharp_image):
    from app import chat
    llm.set_override(FakeModel({"scout": [TILE], "tactician": [plan()], "critic": [APPROVE], "chief": [CHIEF_OK]}))
    assert "Town Hall 13" in chat.handle("I am TH13")["reply"]
    r = chat.handle("my army is 10 Electro Dragons, 4 heroes, 3 Rage, 3 Freeze")
    assert "passed" in r["reply"]
    up = db.execute("INSERT INTO uploads (path, kind, purpose, created_at) VALUES (?,?,?,?)",
                    (sharp_image, "image", "enemy_base", db.now_iso()))
    r = chat.handle_upload(up)
    assert r["kind"] == "scout" and "confirmed" in r["reply"]
    r = chat.handle("where are the Air Defenses?")
    assert r["kind"] == "highlight" and len(r["payload"]["highlight"]) == 4
    assert "could not confirm" in chat.handle("where are the eagle artillery?")["reply"]
    r = chat.handle("Plan attack")
    assert r["payload"]["approved"] and "scout (reused)" in [l["agent"] for l in db.run_logs(r["payload"]["run_id"])]
    r = chat.handle("why this entry?")
    assert r["kind"] == "agent_log" and r["payload"]["logs"]
    r = chat.handle("keep my Queen available for war")
    assert "Saved rule" in r["reply"]
    assert "Which troop or spell" in chat.handle("my army is 3 Mega Wizards")["reply"]
    r = chat.handle("Reject plan")
    assert "rejected and logged" in r["reply"]
    assert db.query("SELECT * FROM overrides WHERE action='reject_plan'")
