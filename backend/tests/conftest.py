"""Test setup: temp SQLite, a scripted fake model, and (only if LangGraph is not installed)
a minimal stand-in for langgraph.graph so the orchestrator flow can be tested offline."""
import json
import sys
import types

import cv2
import numpy as np
import pytest

try:  # real LangGraph when available
    import langgraph.graph  # noqa: F401
except ImportError:
    END, START = "__end__", "__start__"

    class _Compiled:
        def __init__(self, g):
            self.g = g

        def invoke(self, state, config=None):
            state = dict(state)
            cur = self.g._next(START, state)
            steps = 0
            while cur != END:
                steps += 1
                if steps > (config or {}).get("recursion_limit", 25):
                    raise RuntimeError("recursion limit")
                state.update(self.g.nodes[cur](state) or {})
                cur = self.g._next(cur, state)
            return state

    class StateGraph:
        def __init__(self, schema):
            self.nodes, self.edges, self.cond = {}, {}, {}

        def add_node(self, name, fn):
            self.nodes[name] = fn

        def add_edge(self, a, b):
            self.edges[a] = b

        def add_conditional_edges(self, a, fn, mapping=None):
            self.cond[a] = (fn, mapping)

        def _next(self, a, state):
            if a in self.cond:
                fn, mapping = self.cond[a]
                k = fn(state)
                return mapping[k] if mapping else k
            return self.edges.get(a, END)

        def compile(self):
            return _Compiled(self)

    lg = types.ModuleType("langgraph")
    lgg = types.ModuleType("langgraph.graph")
    lgg.StateGraph, lgg.END, lgg.START = StateGraph, END, START
    lg.graph = lgg
    sys.modules["langgraph"] = lg
    sys.modules["langgraph.graph"] = lgg


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    from app import config, db, orchestrator
    config.settings.UPLOAD_DIR = tmp_path
    db.reset_for_tests(tmp_path / "t.sqlite3")
    orchestrator._graph = None
    yield
    from app import llm
    llm.set_override(None)


@pytest.fixture
def sharp_image(tmp_path):
    rng = np.random.default_rng(0)
    img = (rng.random((900, 1200, 3)) * 255).astype("uint8")
    p = tmp_path / "base.png"
    cv2.imwrite(str(p), img)
    return str(p)


@pytest.fixture
def blurry_image(tmp_path):
    img = np.full((900, 1200, 3), 120, dtype="uint8")
    p = tmp_path / "blur.png"
    cv2.imwrite(str(p), img)
    return str(p)


class FakeModel:
    """Scripted answers per agent. Each value is a list consumed in order (last one repeats)."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []

    def __call__(self, agent, system, user, images, schema):
        self.calls.append(agent)
        q = self.script[agent]
        ans = q.pop(0) if len(q) > 1 else q[0]
        return (ans if isinstance(ans, str) else json.dumps(ans)), 100


def env(result, conf=0.8):
    return {"agent": "", "result": result, "confidence": conf, "assumptions": [], "missing_info": []}


TILE = {"buildings": [{"type": "air defense", "x": 0.5, "y": 0.5, "confidence": 0.9},
                      {"type": "inferno tower", "x": 0.3, "y": 0.6, "confidence": 0.5}],
        "town_hall_level": 13, "unreadable": False}


def plan(entry="bottom", targets=("air_defense_1",), spells=(("Rage", 0.5, 0.5),)):
    return env({"label": "recommended", "style": "Electro Dragon spam", "goal": "both", "entry_side": entry,
                "entry_point": {"x": 0.5, "y": 0.95, "label": "entry"},
                "funnel_points": [{"x": 0.3, "y": 0.9, "label": "left funnel"}],
                "spell_points": [{"spell": s, "x": x, "y": y, "timing": "on core"} for s, x, y in spells],
                "target_building_ids": list(targets),
                "deploy_order": [{"order": 1, "what": "Electro Dragons", "where": "bottom", "why": "core"}],
                "hero_timing": "after funnel", "risks": ["inferno tower is estimated", "air sweeper position unknown"]})


APPROVE = env({"verdict": "approve", "issues": []})
REJECT = env({"verdict": "reject", "issues": [{"severity": "high", "issue": "funnel too thin", "fix": "add funnel"}]})
CHIEF_OK = env({"approve": True, "reasons": ["consistent"]})
