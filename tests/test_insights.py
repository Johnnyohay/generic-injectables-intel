"""Dec 8: supply label, launch potential (holders below average, demand vs other shortage), radar watch/theme."""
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
         "reasons": ["active ingredient shortage"], "discontinuing": ["ACME (2026-12-31)"], "resolved": [], "unavailable": 0},
    ])


def test_launch_potential_uses_average_holders_and_demand_reason():
    g, avg = insights.add(_groups(), _facts(), CFG, "2026-12-08")
    assert avg == 4.0                                                   # (1 + 9 + 2) / 3
    s = g.set_index("molecule")
    assert s.loc["CEFOTAXIME SODIUM", "launch_potential"] == 4 + 2 + 1 + 1   # demand shortage, below avg, no new approval, simple
    assert s.loc["MEROPENEM", "launch_potential"] == 2 + 1                 # other shortage + simple form; 9 >= avg; recent approval
    assert s.loc["AMPHOTERICIN B", "launch_potential"] == 2 + 1            # below avg + no new approval; liposomal not simple
    assert "below average 4.0" in s.loc["CEFOTAXIME SODIUM", "launch_potential_why"]


def test_supply_label_challenge_and_improvement():
    s = insights.add(_groups(), _facts(), CFG, "2026-12-08")[0].set_index("molecule")
    assert s.loc["CEFOTAXIME SODIUM", "supply_label"] == "supply challenge"          # single source + unavailable
    assert "single generic source" in s.loc["CEFOTAXIME SODIUM", "supply_detail"]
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
