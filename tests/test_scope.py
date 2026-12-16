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


def test_channel_rubric_team_example():
    """Team file p. 3: answers 5, 3, 5, blank give 4.33 / 5 and 13 of 15 points."""
    from engine.decision import channel_points, channel_rating
    assert round(channel_rating([5, 3, 5, None]), 2) == 4.33
    assert round(channel_points([5, 3, 5, ""], 15)) == 13
    assert channel_rating([5, None, "", None]) is None      # fewer than two answers: no score


def test_notes_and_competitors():
    from engine.scope_export import build_competitors, build_notes, name_matches
    n = build_notes()
    dec = yaml.safe_load((ROOT / "config" / "decision.yaml").read_text(encoding="utf-8"))
    assert set(n["weights"]) == set(dec["weights"]) == set(n["bands"]) == set(n["criterion_sources"])
    assert all(s in n["sources"] for v in n["criterion_sources"].values() for s in v)
    assert all(s in n["sources"] for v in n["source_cards"].values() for s in v)
    assert name_matches("MEITHEAL PHARMACEUTICALS", ["MEITHEAL"]) and not name_matches("MEITHEALX", ["MEITHEAL"])
    c = build_competitors()["companies"]
    assert sum(x["list"] == "client peer list" for x in c) == 9
    assert {x["class"] for x in c} <= {"exact product overlap", "channel overlap", "business model or manufacturing role"}
    for f in ("notes.json", "competitors.json"):
        assert (ROOT / "dashboard" / "data" / f).exists()
