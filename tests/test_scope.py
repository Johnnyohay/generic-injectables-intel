"""G7: the dashboard scope config must agree with the engine scope in config/decision.yaml."""
import json
from pathlib import Path

import yaml

from engine.scope_export import build

ROOT = Path(__file__).resolve().parent.parent


def test_scope_defaults_match_engine():
    dec = yaml.safe_load((ROOT / "config" / "decision.yaml").read_text(encoding="utf-8"))["scope"]
    sc = build()
    route = next(r for r in sc["routes"] if r["name"] == sc["default"]["route"])
    assert route["loaded"] and route["formats"] == dec["formats"]
    assert [c["name"] for c in sc["classes"] if c["loaded"]] == dec["classes"]
    assert sc["default"]["class"] in dec["classes"]


def test_exported_file_is_current():
    assert json.loads((ROOT / "dashboard" / "data" / "scope.json").read_text(encoding="utf-8")) == build()
