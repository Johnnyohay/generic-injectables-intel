"""Offline tests: build small raw files that copy the real source formats, then run
the full raw -> adapted -> joined -> signals path without network access."""
import json
import zipfile
from pathlib import Path

import pandas as pd

from engine import normalize as N
from engine import run as R


def test_ndc_642():
    assert N.ndc_642("0641-6060-10") == "000641-6060-10"     # 4-4-2
    assert N.ndc_642("59417-102-10") == "059417-0102-10"     # 5-3-2
    assert N.ndc_642("12345-6789-1") == "012345-6789-01"     # 5-4-1
    assert N.ndc_642("0641-6060") == "000641-6060"           # product NDC
    assert N.ndc_642("0641606010") == ""                     # no hyphens: ambiguous, rejected


def test_appl_key():
    assert N.appl_key("ANDA075243") == "A075243"
    assert N.appl_key(appl_type="A", appl_no="075243") == "A075243"
    assert N.appl_key(appl_type="N", appl_no="21977") == "N021977"
    assert N.appl_key("unapproved drug other") == ""


def test_package_facts():
    f = N.package_facts("10 VIAL, MULTI-DOSE in 1 CARTON (0641-6060-10)  > 10 mL in 1 VIAL, MULTI-DOSE (0641-6060-01)")
    assert f["container_type"] == "VIAL" and f["fill_volume_ml"] == "10" and f["units_per_pack"] == "10"
    assert N.package_facts("")["container_type"] == ""


def _ndc_record(ndc, name, labeler, appl, pkg_desc):
    return {
        "product_ndc": ndc, "generic_name": name, "brand_name": name, "labeler_name": labeler,
        "dosage_form": "INJECTION, SOLUTION", "route": ["INTRAVENOUS"], "marketing_category": "ANDA",
        "application_number": appl, "active_ingredients": [{"name": name.upper(), "strength": "5 mg/mL"}],
        "pharm_class": ["Benzodiazepine [EPC]"], "marketing_start_date": "20000620",
        "listing_expiration_date": "20261231", "openfda": {"spl_set_id": ["set-" + ndc]},
        "packaging": [{"package_ndc": ndc + "-10", "description": pkg_desc, "marketing_start_date": "20000620"}],
    }


def _write_raw(root: Path, ndc_records, shortages):
    (root / "ndc").mkdir(parents=True)
    (root / "ndc" / "page_000.json").write_text(json.dumps({"meta": {"results": {"total": len(ndc_records)}}, "results": ndc_records}))
    (root / "shortages_fda").mkdir()
    (root / "shortages_fda" / "page_000.json").write_text(json.dumps({"results": shortages}))
    (root / "orange_book").mkdir()
    header = "Ingredient~DF;Route~Trade_Name~Applicant~Strength~Appl_Type~Appl_No~Product_No~TE_Code~Approval_Date~RLD~RS~Type~Applicant_Full_Name"
    rows = [
        "MIDAZOLAM HYDROCHLORIDE~INJECTABLE;INJECTION~MIDAZOLAM~HIKMA~EQ 5MG BASE/ML~A~075243~001~AP~Jun 20, 2000~No~No~RX~HIKMA PHARMACEUTICALS USA INC",
        "MIDAZOLAM HYDROCHLORIDE~INJECTABLE;INJECTION~MIDAZOLAM~HIKMA~EQ 1MG BASE/ML~A~075243~002~AP~Jun 20, 2000~No~No~RX~HIKMA PHARMACEUTICALS USA INC",
    ]
    with zipfile.ZipFile(root / "orange_book" / "source.zip", "w") as z:
        z.writestr("products.txt", "\n".join([header] + rows))


def test_full_pipeline_and_signals(tmp_path, monkeypatch):
    pkg = "10 VIAL in 1 CARTON (0641-6060-10)  > 10 mL in 1 VIAL (0641-6060-01)"
    day1 = tmp_path / "raw1"
    _write_raw(day1,
               [_ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", pkg),
                _ndc_record("9999-0001", "Midazolam Hydrochloride", "Repackager Inc.", "ANDA075243", pkg)],
               [])
    data = tmp_path / "data"
    joined, sig = R.run(data, offline=day1, use_sheets=False, today="2026-12-07")

    p = joined["product"]
    assert set(p.application_holder) == {"HIKMA PHARMACEUTICALS USA INC"}           # repackager mapped to holder
    ms = joined["molecule_summary"].iloc[0]
    assert ms.n_labelers == 2 and ms.n_holders == 1                                   # labelers != holders
    assert joined["label_facts"].iloc[0].fill_volume_ml == "10"
    assert not joined["label_facts"].verified.any()                                   # nothing verified by machine
    assert (sig.signal_type == "THIN_COMPETITION").any()

    # day 2: repackager leaves, a shortage starts
    day2 = tmp_path / "raw2"
    _write_raw(day2,
               [_ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", pkg)],
               [{"package_ndc": "0641-6060-10", "generic_name": "Midazolam Hydrochloride Injection", "company_name": "Hikma",
                 "status": "Current", "availability": "Limited", "therapeutic_category": ["Anesthesia"],
                 "dosage_form": "Injection", "presentation": "x", "initial_posting_date": "12/01/2026",
                 "update_date": "12/08/2026", "openfda": {"application_number": ["ANDA075243"], "substance_name": ["MIDAZOLAM HYDROCHLORIDE"]}}])
    joined2, sig2 = R.run(data, offline=day2, use_sheets=False, today="2026-12-08")
    types = set(sig2.signal_type)
    assert "PRODUCT_LEFT_LISTING" in types
    assert joined2["molecule_summary"].iloc[0].on_fda_list
    assert (data / "joined" / "molecule_summary.csv").exists()


def test_area_filter(tmp_path, monkeypatch):
    from engine import config, join
    cfg = config.load()
    cfg["rules"]["therapeutic_areas"] = [{"name": "Anesthesia", "active": True, "substances": ["PROPOFOL"],
                                          "pharm_class_keywords": [], "shortage_categories": ["Anesthesia"]}]
    prod = pd.DataFrame([{"substance_names": "PROPOFOL", "pharm_class": ""}, {"substance_names": "HEPARIN", "pharm_class": ""}])
    p, s = join.filter_areas(cfg, prod, pd.DataFrame())
    assert list(p.substance_names) == ["PROPOFOL"]
