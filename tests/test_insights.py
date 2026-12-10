"""Dec 8-9: supply label, launch potential (shortage + trend, holders below average), radar watch/theme, precedents."""
import pandas as pd

from engine import config, insights, radar

CFG = config.load()


def _groups():
    return pd.DataFrame([
        # demand shortage, 1 holder (below average), no recent approval, simple form
        {"molecule": "CEFOTAXIME SODIUM", "dosage_form_group": "powder for injection", "n_holders": 1, "on_fda_list": True,
         "appls_approved_recent": 0, "newest_appl_approval": "2002-11-20", "therapeutic_classes": "Anti-infectives"},
        # supply shortage (not demand), 9 holders (above average), recent approval
        {"molecule": "MEROPENEM", "dosage_form_group": "powder for injection", "n_holders": 9, "on_fda_list": True,
         "appls_approved_recent": 1, "newest_appl_approval": "2026-10-01", "therapeutic_classes": "Anti-infectives"},
        # no shortage, 2 holders, liposomal (not simple)
        {"molecule": "AMPHOTERICIN B", "dosage_form_group": "liposomal", "n_holders": 2, "on_fda_list": False,
         "appls_approved_recent": 0, "newest_appl_approval": "2021-01-01", "therapeutic_classes": "Anti-infectives"},
    ])


def _facts():
    return pd.DataFrame([
        {"molecule": "CEFOTAXIME SODIUM", "dosage_form_group": "powder for injection", "demand_records": 1, "reasons": [],
         "discontinuing": [], "resolved": [], "unavailable": 1},
        {"molecule": "MEROPENEM", "dosage_form_group": "powder for injection", "demand_records": 0,
         "reasons": ["active ingredient shortage"], "discontinuing": ["ACME (2026-12-31)"], "resolved": [], "unavailable": 0,
         "first_posted": "2025-01-01", "leaving": True},
    ])


def _entries():
    # MEROPENEM: a rival entered after the shortage was posted (2025-01-01) -> gap closed, entry rising
    return pd.DataFrame([{"molecule": "MEROPENEM", "dosage_form_group": "powder for injection", "appl_key": "A111111",
                          "approval_date": "2026-10-01", "holder": "NEWCO"}])


def test_launch_potential_shortage_plus_trend():
    g, avg = insights.add(_groups(), _facts(), CFG, "2026-12-08", _entries())
    assert avg == 4.0                                                   # (1 + 9 + 2) / 3
    s = g.set_index("molecule")
    # change 2 + gap open 2 + below average 2 + simple 1; demand gets no extra points.
    # No generic approval in 4 years (0 and 0): no "entry not rising" point (owner decision Dec 9, 6a).
    assert s.loc["CEFOTAXIME SODIUM", "launch_potential"] == 2 + 2 + 2 + 1
    assert "0 pts: no generic approvals in 4 years" in s.loc["CEFOTAXIME SODIUM", "launch_potential_why"]
    assert s.loc["CEFOTAXIME SODIUM", "shortage_driver"] == "demand"
    assert s.loc["CEFOTAXIME SODIUM", "trend"] == "opening"
    # change 2 + supply leaving 1 + simple 1; a rival entered after the shortage: no gap points, entry rising
    assert s.loc["MEROPENEM", "launch_potential"] == 2 + 1 + 1
    assert s.loc["MEROPENEM", "shortage_driver"] == "supply"
    assert s.loc["MEROPENEM", "trend"] == "opening, rivals entering"
    assert "others already responded: 1 generic approval(s) since 2025-01-01, first NEWCO" in s.loc["MEROPENEM", "trend_detail"]
    # no shortage: below average 2; no approvals in 4 years gives no point (6a); liposomal not simple
    assert s.loc["AMPHOTERICIN B", "launch_potential"] == 2
    assert s.loc["AMPHOTERICIN B", "trend"] == ""
    assert "below average 4.0" in s.loc["CEFOTAXIME SODIUM", "launch_potential_why"]


def test_fda_dates_become_iso():
    assert insights.iso("03/21/2023") == "2023-03-21"
    assert insights.iso("2023-03-21") == "2023-03-21"
    assert insights.iso("") == ""


def test_precedent_links_shortage_to_a_later_entrant():
    from engine import precedents
    mol = pd.DataFrame([
        {"molecule": "DRUG A", "dosage_form_group": "solution for injection", "on_fda_list": True, "n_holders": 2,
         "therapeutic_classes": "Anti-infectives", "shortage_driver": "supply", "shortage_first_posted": "2024-01-01"},
        {"molecule": "DRUG B", "dosage_form_group": "solution for injection", "on_fda_list": False, "n_holders": 3,
         "therapeutic_classes": "Anti-infectives", "shortage_driver": "", "shortage_first_posted": ""}])
    sh = pd.DataFrame([
        {"shortage_row": 1, "package_ndc_642": "x", "status_std": "current", "shortage_reason": "Shortage of an active ingredient", "initial_posting_date": "01/01/2024"},
        {"shortage_row": 2, "package_ndc_642": "y", "status_std": "resolved", "shortage_reason": "Shortage of an active ingredient", "initial_posting_date": "06/01/2020"}])
    links = sh[["shortage_row", "package_ndc_642"]]
    pv = pd.DataFrame([{"package_ndc_642": "x", "substance_names": "DRUG A", "dosage_form_group": "solution for injection", "appl_key": "A1"},
                       {"package_ndc_642": "y", "substance_names": "DRUG B", "dosage_form_group": "solution for injection", "appl_key": "A2"},
                       {"package_ndc_642": "z", "substance_names": "DRUG B", "dosage_form_group": "solution for injection", "appl_key": "A2"}])
    ent = pd.DataFrame([{"molecule": "DRUG B", "dosage_form_group": "solution for injection", "appl_key": "A2",
                         "approval_date": "2021-06-01", "holder": "NEWCO"}])
    out = precedents.build(mol, sh, links, pv, ent, CFG, "2026-12-08")
    assert len(out) == 1
    r = out.iloc[0]
    assert (r.molecule, r.precedent_molecule, r.entrant, r.years_to_entry, r.entrant_package_codes) == ("DRUG A", "DRUG B", "NEWCO", 1.0, 2)
    assert "cause: active ingredient shortage" in r.match_on and "class: Anti-infectives" in r.match_on
    assert r.precedent_status_now == "shortage resolved"
    assert "Sales and market share are not in public FDA data" in r.insight


def test_supply_label_challenge_and_improvement():
    s = insights.add(_groups(), _facts(), CFG, "2026-12-08")[0].set_index("molecule")
    assert s.loc["CEFOTAXIME SODIUM", "supply_label"] == "supply challenge"          # single source + unavailable
    assert "single generic RX holder" in s.loc["CEFOTAXIME SODIUM", "supply_detail"]
    assert s.loc["MEROPENEM", "supply_label"] == "supply challenge, improving"       # discontinuing + new supplier
    assert "discontinuing: ACME (2026-12-31)" in s.loc["MEROPENEM", "supply_detail"]
    assert "new generic supplier approved 2026-10-01" in s.loc["MEROPENEM", "supply_detail"]
    assert s.loc["AMPHOTERICIN B", "supply_label"] == ""
    assert s.loc["CEFOTAXIME SODIUM", "shortage_demand_records"] == 1


def test_radar_watch_list_and_theme_heat():
    src = CFG["sources"]["sources"]["radar_hub"]
    ents = [{"kind": "drug", "name": "Meropenem", "aliases": ["Merrem"]}, {"kind": "drug", "name": "Pfizer Inc", "aliases": ["PFE"]}]
    sectors = [{"id": "antimicrobialresistance", "heat": 5}, {"id": "approvals", "heat": 1}]
    m = radar.combine(radar.add_watch_and_theme(_groups(), ents, sectors, src)).set_index("molecule")
    assert m.loc["MEROPENEM", "radar_watch"] == "Meropenem"
    assert m.loc["CEFOTAXIME SODIUM", "radar_watch"] == ""
    assert m.loc["AMPHOTERICIN B", "radar_theme"] == "antimicrobialresistance theme heat 5"
    assert bool(m.loc["MEROPENEM", "radar_flag"])
    assert m.loc["MEROPENEM", "radar_correlation"] == "on radar watch list: Meropenem; antimicrobialresistance theme heat 5"


def test_brand_holders_do_not_count_as_generic_competition():
    from engine import join
    rows = [("A", "ANDA", "generic", "HIKMA"), ("B", "NDA", "brand", "PFIZER"), ("C", "NDA AUTHORIZED GENERIC", "generic", "PFIZER")]
    pv = pd.DataFrame([{"package_ndc_642": f"00000-000{i}-01", "product_ndc_642": f"00000-000{i}", "substance_names": "X",
                        "dosage_form_group": "solution for injection", "dosage_form": "INJECTION, SOLUTION",
                        "therapeutic_area": "", "company": h, "holder_company": h, "appl_key": f"{k[0]}00000{i}",
                        "marketing_category": cat, "market": mk, "brand_name": "BRANDX" if mk == "brand" else "",
                        "therapeutic_classes": "Unclassified", "appl_approval_date": "", "recalls_recent": 0}
                       for i, (k, cat, mk, h) in enumerate(rows)])
    ms = join.molecule_summary(CFG, pv, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), {"current"}).iloc[0]
    assert ms.n_holders == 2 and ms.holders == "HIKMA; PFIZER"         # ANDA + authorized generic
    assert ms.n_brand_holders == 1 and ms.brand_names == "BRANDX"
    assert ms.market_type == "brand + generic"


def test_sheet_text_never_runs_as_formula():
    from engine import sheets
    v = sheets._values(pd.DataFrame([{"a": "=HYPERLINK(1)", "b": "+4 pts", "c": "-1", "d": "@x", "e": "ok"}]))[1]
    assert v == ["'=HYPERLINK(1)", "'+4 pts", "-1", "'@x", "ok"]


def test_score_weights_do_not_change_scope_hash():
    import copy
    cfg = copy.deepcopy(CFG)
    h = config.scope_hash(cfg)
    cfg["rules"]["launch_potential"]["gap_open"] = 3
    cfg["rules"]["precedents"]["min_points"] = 4
    assert config.scope_hash(cfg) == h
    cfg["rules"]["signals"]["thin_competition_max_holders"] = 9   # a real scope rule still counts
    assert config.scope_hash(cfg) != h
