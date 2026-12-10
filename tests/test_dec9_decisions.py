"""Decisions of Dec 9: salt-free ingredient key, NDC excluded file (raw only), shortage age context."""
import zipfile

import pandas as pd

from engine import excluded, insights
from engine import normalize as N
from engine.config import load

SALT = load()["rules"]["ingredient_key"]["salt_words"]


def test_ingredient_key_merges_salts_but_keeps_salt_only_drugs_and_esters():
    k = lambda s: N.ingredient_key(s, SALT)
    assert k("VANCOMYCIN HYDROCHLORIDE") == k("VANCOMYCIN") == "VANCOMYCIN"
    assert k("CLINDAMYCIN PHOSPHATE") == "CLINDAMYCIN"
    assert k("PIPERACILLIN SODIUM; TAZOBACTAM SODIUM") == k("TAZOBACTAM SODIUM; PIPERACILLIN SODIUM") == "PIPERACILLIN; TAZOBACTAM"
    assert k("SODIUM CHLORIDE") == "SODIUM CHLORIDE"           # only salt words: kept as it is
    assert k("MAGNESIUM SULFATE") == "MAGNESIUM SULFATE"
    assert k("HALOPERIDOL DECANOATE") != k("HALOPERIDOL LACTATE")   # an ester is a different product
    assert k("") == ""


def test_excluded_file_counts_rows_and_codes(tmp_path):
    rows = ["PRODUCTNDC\tMARKETINGCATEGORYNAME\tAPPLICATIONNUMBER\tENDMARKETINGDATE\tNDC_EXCLUDE_FLAG",
            "1111-001\tANDA\tANDA075243\t20260601\tD",
            "1111-001\tANDA\tANDA075243\t20260601\tD",      # same product code twice: 2 rows, 1 code
            "2222-002\tANDA\tANDA099999\t20260601\tD",      # not injectable in Orange Book
            "3333-003\tANDA\tANDA075243\t20240101\tI",      # end date outside the 12 months
            "4444-004\tNDA\tNDA021977\t20260601\tD",        # not ANDA
            "5555-005\tANDA\tANDA088888\t20260601\tD"]      # newer route words: full filter only
    z = tmp_path / "source.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("Products_excluded.txt", "\n".join(rows))
    app = pd.DataFrame({"appl_type": ["A", "A", "A"], "appl_no": ["075243", "099999", "088888"],
                        "df_route": ["INJECTABLE;INJECTION", "TABLET;ORAL", "SOLUTION;INTRAVENOUS"]})
    m = dict(excluded.metrics([z], app, "2026-12-09"))
    assert m["excluded_anda_injectable_records"] == 4
    assert m["excluded_anda_injectable_end_last_12m_records"] == 3
    assert m["excluded_anda_injectable_end_last_12m_product_codes"] == 2
    assert m["excluded_anda_injectable_end_last_12m_flags"] == "D 3"
    assert m["excluded_anda_injectable_end_last_12m_records_narrow_inject_filter"] == 2   # the old method


def test_duration_is_an_upper_bound_per_drug_and_pooled_with_benchmark():
    sh = pd.DataFrame({"status_std": ["resolved", "resolved", "resolved", "current"], "ingredient_key": ["A", "A", "B", "C"],
                       "generic_name": ["a", "a", "b", "c"],
                       "initial_posting_date": ["01/01/2020", "01/01/2021", "01/01/2022", "01/01/2023"],
                       "update_date": ["01/01/2024", "01/01/2024", "01/01/2023", "01/01/2025"]})
    per, pooled = insights.resolution_reference(sh, by_drug=True)
    assert pooled == {"median_years": 3.0, "records": 3, "drugs": 2}
    assert per["A"] == {"median_years": 3.5, "records": 2}
    bench = load()["rules"]["duration_benchmark"]
    m = insights.add_resolution(pd.DataFrame({"molecule": ["A", "Z", "C"], "shortage_first_posted": ["2023-12-09", "2024-12-09", ""]}),
                                pooled, "2026-12-09", per, bench)
    assert m.shortage_age_years.tolist() == [3.0, 2.0, ""]
    assert m.resolved_upper_bound_records_this_drug.tolist() == [2, 0, 0]
    t = m.resolution_context[0]
    assert "upper bound (end date = FDA last update)" in t and "this drug 3.5 years (2 records)" in t
    assert "all drugs 3.0 years (3 records, 2 drugs)" in t and "4.60 years" in t and "p. 12" in t
    assert "this drug: no resolved record" in m.resolution_context[1] and m.resolution_context[2] == ""


def test_status_change_date_is_the_first_day_seen_resolved(tmp_path):
    from engine import status_change as S
    row = lambda st: {"package_ndc_642": "000409-1111-10", "company_name": "X", "generic_name": "drug", "status_std": st,
                      "update_date": "06/01/2026"}
    prev = pd.DataFrame([row("current"), dict(row("current"), package_ndc_642="000409-2222-10")])
    now = pd.DataFrame([row("resolved"), dict(row("current"), package_ndc_642="000409-2222-10"),
                        dict(row("resolved"), package_ndc_642="000409-3333-10")])   # new and already resolved: not a change
    ch = S.detect(prev, "2026-12-09", now, "2026-12-10")
    assert ch.record_key.tolist() == ["000409-1111-10|X|drug"] and ch.status_change_date[0] == "2026-12-10"
    store = S.append(tmp_path, ch)
    later = S.detect(prev, "2026-12-11", now, "2026-12-12")                       # seen again later
    store = S.append(tmp_path, later)
    assert store.status_change_date.tolist() == ["2026-12-10"]                    # append-only: first date kept
    out = S.attach(now, store)
    assert out.status_change_date.tolist() == ["2026-12-10", "", ""]
    assert out.end_date_last_update.tolist() == ["06/01/2026", "", "06/01/2026"]   # old method kept apart


def test_signal_hold_is_off_after_owner_approval():
    assert load()["rules"]["signals"].get("hold") is False   # owner approved the final run on Dec 9


def test_signal_hold_does_not_change_the_scope_hash():
    import copy
    from engine.config import scope_hash
    cfg = load(); off = copy.deepcopy(cfg); off["rules"]["signals"]["hold"] = False
    assert scope_hash(cfg) == scope_hash(off)


def test_ashp_manual_has_the_owner_fields_and_no_code_fetches_ashp():
    import pathlib
    from engine import adapt, sheets
    assert sheets.HUMAN_TABS["ashp_manual"][:8] == ["drug", "presentation", "supplier", "availability_status",
                                                     "ashp_page_url", "ashp_update_date", "date_checked", "notes_own_words"]
    cfg = load()
    row = pd.DataFrame([{"drug": "Vancomycin Hydrochloride", "presentation": "1 g vial", "supplier": "X",
                         "availability_status": "Available", "ashp_page_url": "https://www.ashp.org/x",
                         "ashp_update_date": "2026-12-01", "date_checked": "2026-12-09",
                         "notes_own_words": "my note", "package_ndc": ""}])
    out = adapt.adapt_ashp_manual(row, cfg["mappings"]["shortages_ashp"], rules=cfg["rules"])["shortage_ashp"]
    assert out.loc[0, "ashp_update_date"] == "2026-12-01" and out.loc[0, "checked_on"] == "2026-12-09"
    assert out.loc[0, "notes_own_words"] == "my note" and out.loc[0, "company_name"] == "X"
    for f in pathlib.Path("engine").glob("*.py"):        # the URL may appear as a label, never in a request
        for line in f.read_text().splitlines():
            if "ashp.org" in line:
                assert "requests." not in line and "_get(" not in line and "fetch" not in line, (f, line)


def test_salt_review_reads_orange_book():
    from engine import salt_review as SR
    rv = pd.DataFrame({"ingredient_key": ["ZINC", "VANCOMYCIN", "X"],
                       "raw_spellings": ["ZINC CHLORIDE | ZINC SULFATE", "VANCOMYCIN | VANCOMYCIN HYDROCHLORIDE", "X | X SODIUM"],
                       "n_spellings": [2, 2, 2], "n_product_records": [3, 2, 2]})
    product = pd.DataFrame({"substance_names": ["ZINC CHLORIDE", "ZINC SULFATE", "VANCOMYCIN", "VANCOMYCIN HYDROCHLORIDE", "X", "X SODIUM"],
                            "appl_key": ["A1", "A2", "A3", "A4", "A5", ""]})
    app = pd.DataFrame({"appl_key": ["A1", "N1", "A2", "N2", "A3", "A4", "N3", "A5"],
                        "ingredient": ["ZINC CHLORIDE", "ZINC CHLORIDE", "ZINC SULFATE", "ZINC SULFATE"] + ["VANCOMYCIN HYDROCHLORIDE"] * 3 + ["X"],
                        "df_route": ["SOLUTION;INTRAVENOUS"] * 4 + ["INJECTABLE;INJECTION"] * 3 + ["SOLUTION;INTRAVENOUS"],
                        "te_code": ["AP", "", "AP", "", "AP", "AP", "", "AP"],
                        "rs": ["No", "Yes", "No", "Yes", "No", "No", "Yes", "Yes"]})
    pv = pd.DataFrame({"ingredient_key": ["ZINC"] * 3, "substance_names": ["ZINC CHLORIDE", "ZINC SULFATE", "ZINC SULFATE"],
                       "dosage_form_group": ["solution for injection"] * 3, "holder_company": ["H1", "H2", "H3"],
                       "company": ["c"] * 3, "market": ["generic"] * 3})
    out = SR.check(rv, product, app, pv).set_index("ingredient_key")
    assert out.loc["ZINC", ["rld_same", "te_code_match"]].tolist() == ["N", "N"]
    assert out.loc["ZINC", "holder_counts_if_split"] == "solution for injection: merged 3 -> ZINC CHLORIDE 1, ZINC SULFATE 2"
    assert out.loc["VANCOMYCIN", ["rld_same", "te_code_match"]].tolist() == ["Y", "Y"]   # newer route words count
    assert out.loc["X", "rld_same"] == "unknown" and out.loc["X", "proposed_action"].startswith("split")


def test_word_order_never_creates_or_splits_a_group():
    from engine import normalize as N
    salt = load()["rules"]["ingredient_key"]["salt_words"]
    a = "CALCIUM CHLORIDE; MAGNESIUM CHLORIDE; POTASSIUM CHLORIDE; SODIUM CHLORIDE"
    b = "POTASSIUM CHLORIDE; SODIUM CHLORIDE; CALCIUM CHLORIDE; MAGNESIUM CHLORIDE"
    assert N.ingredient_key(a, salt) == N.ingredient_key(b, salt)
    assert N.ingredient_key(a, []) == N.ingredient_key(b, [])          # the salt-kept key of a split family too


def test_thin_competition_counts_rx_holders_only():
    import inspect
    from engine import join
    assert "g.n_holders_rx >= 1) & (g.n_holders_rx <= thin)" in inspect.getsource(join.molecule_summary)
