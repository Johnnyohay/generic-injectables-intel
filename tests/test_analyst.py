"""AI analyst: the model is faked, so these tests need no key and no network."""
import json

import pandas as pd

from engine import analyst

CFG = {"rules": {"analyst": {"enabled": True, "provider": "groq", "model": "test", "api_key_env": "TEST_KEY"}}}


def _joined():
    ms = pd.DataFrame([
        {"molecule": "HYDROXOCOBALAMIN", "dosage_form_group": "vial", "launch_potential": "9", "n_holders_rx": "1",
         "on_fda_list": "TRUE", "thin_competition": "TRUE", "trend": "opening: gap still open", "supply_label": "supply challenge"},
        {"molecule": "CEFAZOLIN", "dosage_form_group": "vial", "launch_potential": "4", "n_holders_rx": "12",
         "on_fda_list": "FALSE", "thin_competition": "FALSE", "trend": "", "supply_label": ""},
    ])
    sh = pd.DataFrame([{"status_std": "current", "company_name": "A"}, {"status_std": "discontinuing", "company_name": "B"}])
    return {"molecule_summary": ms, "shortage_fda": sh}


def test_check_rejects_numbers_and_drugs_not_in_the_data():
    facts = analyst.fact_pack(_joined(), None, None, "2026-12-12")
    mols = {"HYDROXOCOBALAMIN", "CEFAZOLIN"}
    ok = {"headline": "HYDROXOCOBALAMIN has 1 holder and 9 points", "detail": "", "so_what": "Study Hydroxocobalamin first", "drug_groups": ["Hydroxocobalamin"]}
    assert analyst.check(ok, facts, mols) == ""
    assert "number 37" in analyst.check(dict(ok, detail="37 groups"), facts, mols)
    assert "drug group" in analyst.check(dict(ok, drug_groups=["ASPIRIN"]), facts, mols)
    assert analyst.check(dict(ok, detail="since 2024"), facts, mols) == ""      # years are allowed


def test_fact_pack_finds_changes_since_the_last_day():
    prev = pd.DataFrame([{"molecule": "HYDROXOCOBALAMIN", "dosage_form_group": "vial", "launch_potential": "7"}])
    facts = analyst.fact_pack(_joined(), prev, None, "2026-12-12", "2026-12-11")
    assert facts["launch_potential_changes"] == ["HYDROXOCOBALAMIN (vial): 7 to 9 points"]
    assert facts["new_drug_groups"] == 1


def test_run_step_tags_stories_keeps_good_insights_drops_bad(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_KEY", "x")
    monkeypatch.setattr(analyst, "countries", lambda: {"NGA": "Nigeria", "IND": "India"})

    def fake(cfg, system, user, max_tokens=4000):
        if system == analyst.GEO_SYSTEM:
            ids = [s["id"] for s in json.loads(user)]
            return json.dumps({"tags": [{"id": ids[0], "country": "NGA", "theme": "antimicrobial resistance", "relevance": 1, "why": "x — y"},
                                        {"id": ids[1], "country": "XXX", "theme": "nonsense", "relevance": 9, "why": ""}]})
        return "```json\n" + json.dumps({"insights": [
            {"category": "opportunity", "headline": "HYDROXOCOBALAMIN: 1 holder, 9 points", "detail": "d", "so_what": "Pull the Hydroxocobalamin labels", "drug_groups": ["HYDROXOCOBALAMIN"]},
            {"category": "opportunity", "headline": "55 groups are open", "detail": "", "so_what": "", "drug_groups": []},
        ]}) + "\n```"
    monkeypatch.setattr(analyst, "ask", fake)
    stories = [{"id": "s1", "d": "2026-12-10", "title": "Abuja compact", "src": {"t": "T", "u": "u"}},
               {"id": "s2", "d": "2026-12-11", "title": "Other", "src": {}}]
    j = _joined()
    m = analyst.run_step(CFG, j, stories, tmp_path, "2026-12-12")
    geo = j["radar_geo"].set_index("story_id")
    assert geo.at["s1", "country_iso3"] == "NGA" and geo.at["s1", "why_it_matters"] == "x, y"
    assert geo.at["s2", "country_iso3"] == "" and geo.at["s2", "theme"] == "other" and geo.at["s2", "relevance"] == 2
    assert list(j["ai_insights"].headline) == ["Hydroxocobalamin: 1 holder, 9 points"]   # plain case
    assert m["ai_insights_kept"] == 1 and m["ai_insights_dropped"] == 2   # fewer than 3 kept: one retry
    assert (tmp_path / "radar_geo.csv").exists() and (tmp_path / "points_2026-12-12.csv.gz").exists()
    # the next day: stories already tagged are not sent again
    calls = []
    monkeypatch.setattr(analyst, "ask", lambda c, s, u, max_tokens=4000: calls.append(s) or fake(c, s, u))
    analyst.run_step(CFG, _joined(), stories, tmp_path, "2026-12-13")
    assert analyst.GEO_SYSTEM not in calls


def test_off_without_key(tmp_path, monkeypatch):
    monkeypatch.delenv("TEST_KEY", raising=False)
    j = _joined()
    assert analyst.run_step(CFG, j, [], tmp_path, "2026-12-12") == {"analyst_enabled": 0}
    assert "ai_insights" not in j


def test_free_tier_falls_back_to_the_next_model_on_429(monkeypatch):
    import requests
    monkeypatch.setenv("TEST_KEY", "x")
    cfg = {"rules": {"analyst": dict(CFG["rules"]["analyst"], model="big", fallback_models=["small"])}}
    tried = []

    def fake(url, key, model, system, user, max_tokens):
        tried.append(model)
        if model == "big":
            r = requests.Response(); r.status_code = 429
            raise requests.HTTPError(response=r)
        return "reply"
    monkeypatch.setattr(analyst, "_openai_style", fake)
    assert analyst.ask(cfg, "s", "u") == "reply" and tried == ["big", "small"]
    assert analyst.USED["model"] == "small"


def test_check_catches_numbers_in_words_and_changes_with_no_previous_day():
    facts = analyst.fact_pack(_joined(), None, None, "2026-12-12")
    mols = {"HYDROXOCOBALAMIN", "CEFAZOLIN"}
    base = {"headline": "x", "detail": "", "so_what": "Study Hydroxocobalamin first", "drug_groups": [], "category": "opportunity"}
    assert "twenty" in analyst.check(dict(base, detail="Twenty-three stories"), facts, mols) or "23" in analyst.check(dict(base, detail="Twenty-three stories"), facts, mols)
    assert analyst.check(dict(base, detail="two groups"), facts, mols) == ""          # 2 is in the data
    assert "no change" in analyst.check(dict(base, category="change since last run"), facts, mols)


def test_short_names_resolve_to_the_full_drug_group():
    mols = {"ALANINE; ARGININE; GLYCINE", "HYDROXOCOBALAMIN"}
    assert analyst.short("ALANINE; ARGININE; GLYCINE") == "ALANINE + 2 more"
    assert analyst.resolve("Alanine + 2 more", mols) == "ALANINE; ARGININE; GLYCINE"
    assert analyst.resolve("hydroxocobalamin", mols) == "HYDROXOCOBALAMIN"
    assert analyst.resolve("ASPIRIN", mols) == ""


def test_owner_rules_no_repeat_of_totals_and_a_specific_so_what():
    facts = {"dashboard_already_shows": {"real_openings": 19, "on_fda_shortage_list": 63, "score_7_or_more": 17},
             "x": "19 63 17 4"}
    mols = {"HYDROXOCOBALAMIN"}
    ins = {"category": "opportunity", "headline": "19 real openings", "detail": "", "so_what": "Study Hydroxocobalamin first", "drug_groups": []}
    assert "repeats" in analyst.check(ins, facts, mols)
    ins["headline"] = "Hydroxocobalamin: 4 holders"
    assert analyst.check(ins, facts, mols) == ""
    assert "not specific" in analyst.check(dict(ins, so_what="Monitor the market closely"), facts, mols)
    assert "not specific" in analyst.check(dict(ins, so_what="Act fast"), facts, mols)
    assert analyst.plain("HYDROXOCOBALAMIN leads; FDA list", analyst._vocab(mols)) == "Hydroxocobalamin leads; FDA list"
