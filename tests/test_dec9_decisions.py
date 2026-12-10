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
            "4444-004\tNDA\tNDA021977\t20260601\tD"]        # not ANDA
    z = tmp_path / "source.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("Products_excluded.txt", "\n".join(rows))
    app = pd.DataFrame({"appl_type": ["A", "A"], "appl_no": ["075243", "099999"],
                        "df_route": ["INJECTABLE;INJECTION", "TABLET;ORAL"]})
    m = dict(excluded.metrics([z], app, "2026-12-09"))
    assert m["excluded_anda_injectable_records"] == 3
    assert m["excluded_anda_injectable_end_last_12m_records"] == 2
    assert m["excluded_anda_injectable_end_last_12m_product_codes"] == 1
    assert m["excluded_anda_injectable_end_last_12m_flags"] == "D 2"


def test_shortage_age_and_resolution_context_show_the_sample():
    sh = pd.DataFrame({"status_std": ["resolved", "resolved", "current"], "generic_name": ["A", "B", "C"],
                       "initial_posting_date": ["01/01/2020", "01/01/2022", "01/01/2023"],
                       "update_date": ["01/01/2024", "01/01/2023", "01/01/2025"]})
    ref = insights.resolution_reference(sh)
    assert ref == {"median_years": 2.5, "records": 2, "drugs": 2}
    m = insights.add_resolution(pd.DataFrame({"shortage_first_posted": ["2023-12-09", ""]}), ref, "2026-12-09")
    assert m.shortage_age_years.tolist() == [3.0, ""]
    assert "2 records, 2 drugs" in m.resolution_context[0] and m.resolution_context[1] == ""


def test_signal_hold_is_on_until_the_owner_approves():
    assert load()["rules"]["signals"].get("hold") is True


def test_signal_hold_does_not_change_the_scope_hash():
    import copy
    from engine.config import scope_hash
    cfg = load(); off = copy.deepcopy(cfg); off["rules"]["signals"]["hold"] = False
    assert scope_hash(cfg) == scope_hash(off)
