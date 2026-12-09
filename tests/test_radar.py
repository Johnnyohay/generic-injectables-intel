"""Radar news labels (Dec 8): context only, matched by ingredient and by thin-market holder."""
import pandas as pd

from engine import radar

MS = pd.DataFrame([
    {"molecule": "VANCOMYCIN HYDROCHLORIDE", "dosage_form_group": "powder for injection", "holders": "HIKMA; XELLIA",
     "on_fda_list": True, "thin_competition": True, "appls_approved_recent": 0},
    {"molecule": "PIPERACILLIN SODIUM; TAZOBACTAM SODIUM", "dosage_form_group": "powder for injection",
     "holders": "PFIZER LABORATORIES DIV PFIZER INC", "on_fda_list": False, "thin_competition": True, "appls_approved_recent": 2},
    {"molecule": "HEPARIN SODIUM", "dosage_form_group": "solution for injection", "holders": "HIKMA; FRESENIUS; PFIZER; SAGENT",
     "on_fda_list": False, "thin_competition": False, "appls_approved_recent": 0},
])
CFG = {"window_days": 30}


def story(i, d, title, companies=()):
    return {"id": i, "d": d, "title": title, "body": "", "src": {"u": "https://example.org/" + i}, "companies": list(companies)}


def test_drug_terms_drop_salts():
    assert radar.drug_terms("PIPERACILLIN SODIUM; TAZOBACTAM SODIUM", set()) == ["PIPERACILLIN", "TAZOBACTAM"]
    assert radar.drug_terms("POTASSIUM PHOSPHATE, MONOBASIC", set()) == []


def test_shortage_story_on_fda_list_gets_correlation_label():
    m = radar.link([story("a", "2026-12-08", "Vancomycin shortage worsens")], MS, CFG, "2026-12-08")
    assert list(m.label) == ["shortage in the news + FDA list"]


def test_approval_story_with_recent_approval():
    m = radar.link([story("b", "2026-12-08", "FDA approves new tazobactam combination")], MS, CFG, "2026-12-08")
    assert list(m.label) == ["approval in the news + recent approval"]


def test_holder_label_only_for_thin_markets_and_market_events():
    m = radar.link([story("c", "2026-12-08", "Hikma recalls lots after plant inspection", ["Hikma"])], MS, CFG, "2026-12-08")
    assert set(m.molecule) == {"VANCOMYCIN HYDROCHLORIDE"}          # heparin has 4 holders: not thin, no label
    assert list(m.label) == ["holder in the news (thin market)"]
    m = radar.link([story("d", "2026-12-08", "Pfizer posts quarterly results", ["Pfizer"])], MS, CFG, "2026-12-08")
    assert m.empty                                                   # earnings: no market event


def test_old_stories_are_not_linked_and_summary_counts():
    stories = [story("e", "2026-10-01", "vancomycin shortage"), story("f", "2026-12-07", "Vancomycin in a new trial")]
    m = radar.link(stories, MS, CFG, "2026-12-08")
    assert list(m.story_id) == ["f"]
    s = radar.add_to_summary(MS, m).set_index("molecule")
    assert s.loc["VANCOMYCIN HYDROCHLORIDE", "radar_drug_mentions"] == 1
    assert s.loc["VANCOMYCIN HYDROCHLORIDE", "radar_label"] == "drug in the news"
    assert s.loc["HEPARIN SODIUM", "radar_label"] == ""


def test_story_naming_a_drug_links_only_that_drug():
    m = radar.link([story("g", "2026-12-08", "Hikma recalls vancomycin lots", ["Hikma"])], MS, CFG, "2026-12-08")
    assert list(m.match_on) == ["drug"] and set(m.molecule) == {"VANCOMYCIN HYDROCHLORIDE"}


def test_shortage_story_not_on_fda_list():
    m = radar.link([story("h", "2026-12-08", "Drug Shortage Detail: Heparin Sodium Injection")], MS, CFG, "2026-12-08")
    assert list(m.label) == ["shortage in the news, not on FDA list"]
