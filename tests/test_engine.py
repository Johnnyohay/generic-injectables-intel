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


def _ndc_record(ndc, name, labeler, appl, pkg_desc, pkg_suffix="10", set_id=None, form="INJECTION, SOLUTION",
                route=("INTRAVENOUS",), ingredients=None, strength="5 mg/mL", packages=None):
    return {
        "product_id": ndc + "_" + (set_id or "set-" + ndc), "product_ndc": ndc, "generic_name": name, "brand_name": name, "labeler_name": labeler,
        "dosage_form": form, "route": list(route), "marketing_category": "ANDA",
        "application_number": appl,
        "active_ingredients": [{"name": i.upper(), "strength": strength} for i in (ingredients or [name])],
        "pharm_class": ["Benzodiazepine [EPC]"], "marketing_start_date": "20000620",
        "listing_expiration_date": "20261231", "openfda": {"spl_set_id": [set_id or "set-" + ndc]},
        "packaging": [{"package_ndc": ndc + "-" + sfx, "description": pkg_desc, "marketing_start_date": "20000620"}
                      for sfx in (packages or [pkg_suffix])],
    }


SHORTAGE_DEFAULTS = {"package_ndc": "", "generic_name": "", "company_name": "Some Company", "status": "Current",
                     "availability": "Available", "therapeutic_category": ["Anesthesia"], "dosage_form": "Injection",
                     "presentation": "x", "initial_posting_date": "12/01/2026", "update_date": "12/01/2026",
                     "openfda": {"application_number": ["ANDA075243"], "substance_name": []}}


def _shortage(**kw):
    rec = json.loads(json.dumps(SHORTAGE_DEFAULTS))
    rec.update(kw)
    rec["openfda"] = {**SHORTAGE_DEFAULTS["openfda"], **kw.get("openfda", {})}
    return rec


def _write_raw(root: Path, ndc_records, shortages, ob_rows=(), titles=None):
    shortages = [_shortage(**x) for x in shortages]            # complete records, like the real source
    (root / "ndc").mkdir(parents=True)
    (root / "ndc" / "page_000.json").write_text(json.dumps({"meta": {"results": {"total": len(ndc_records)}}, "results": ndc_records}))
    (root / "shortages_fda").mkdir()
    (root / "shortages_fda" / "page_000.json").write_text(json.dumps({"results": shortages}))
    (root / "orange_book").mkdir()
    header = "Ingredient~DF;Route~Trade_Name~Applicant~Strength~Appl_Type~Appl_No~Product_No~TE_Code~Approval_Date~RLD~RS~Type~Applicant_Full_Name"
    rows = [
        "MIDAZOLAM HYDROCHLORIDE~INJECTABLE;INJECTION~MIDAZOLAM~HIKMA~EQ 5MG BASE/ML~A~075243~001~AP~Jun 20, 2000~No~No~RX~HIKMA PHARMACEUTICALS USA INC",
        "MIDAZOLAM HYDROCHLORIDE~INJECTABLE;INJECTION~MIDAZOLAM~HIKMA~EQ 1MG BASE/ML~A~075243~002~AP~Jun 20, 2000~No~No~RX~HIKMA PHARMACEUTICALS USA INC",
    ] + list(ob_rows)
    with zipfile.ZipFile(root / "orange_book" / "source.zip", "w") as z:
        z.writestr(zipfile.ZipInfo("products.txt", date_time=(2026, 11, 13, 0, 0, 0)), "\n".join([header] + rows))
    if titles is not None:                                     # DailyMed label titles by set ID
        (root / "dailymed_label_titles").mkdir()
        (root / "dailymed_label_titles" / "titles.json").write_text(json.dumps(titles))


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
    assert "POSSIBLE_TRANSFER" in types                                               # approval still active under Hikma (decision N)
    assert "THIN_COMPETITION" not in types                                            # logged only on the first day
    assert joined2["molecule_summary"].iloc[0].on_fda_list
    sh = joined2["shortage_fda"].iloc[0]
    assert sh.match_method == "package_code" and sh.status_std == "current" and sh.availability_std == "limited"
    assert sh.status == "Current"                                                     # raw text kept
    assert (data / "joined" / "molecule_summary.csv").exists()


def test_keep_every_record_and_relabel(tmp_path):
    pkg = "25 VIAL in 1 TRAY (63323-221-38)  / 10 mL in 1 VIAL (63323-221-33)"
    # same product code in 2 label documents, different packages (real pattern: vancomycin 63323-221)
    day1 = tmp_path / "raw1"
    _write_raw(day1, [_ndc_record("63323-221", "Vancomycin", "Fresenius Kabi USA, LLC", "ANDA075243", pkg, "38", "doc-a"),
                      _ndc_record("63323-221", "Vancomycin", "Fresenius Kabi USA, LLC", "ANDA075243", pkg, "10", "doc-b")], [])
    data = tmp_path / "data"
    j1, _ = R.run(data, offline=day1, use_sheets=False, today="2026-12-07")
    assert len(j1["product"]) == 2 and len(j1["package"]) == 2                        # nothing dropped
    # day 2: package -38 leaves, -10 of the same drug, strength and company stays
    day2 = tmp_path / "raw2"
    _write_raw(day2, [_ndc_record("63323-221", "Vancomycin", "Fresenius Kabi USA, LLC", "ANDA075243", pkg, "10", "doc-b")], [])
    _, sig = R.run(data, offline=day2, use_sheets=False, today="2026-12-08")
    assert list(sig[sig.signal_type.isin(["EXIT", "POSSIBLE_RELABEL"])].signal_type) == ["POSSIBLE_RELABEL"]


def test_shortage_join_package_first_then_name_form():
    from engine import join
    pv = pd.DataFrame([
        {"package_ndc_642": "000409-4776-01", "substance_names": "LIDOCAINE HYDROCHLORIDE", "dosage_form": "INJECTION, SOLUTION"},
        {"package_ndc_642": "000409-9999-01", "substance_names": "LIDOCAINE HYDROCHLORIDE; EPINEPHRINE", "dosage_form": "INJECTION, SOLUTION"},
        {"package_ndc_642": "000409-1111-01", "substance_names": "SODIUM CHLORIDE", "dosage_form": "INJECTION, SOLUTION"},
    ])
    sh = pd.DataFrame([
        {"package_ndc_642": "000409-4776-01", "generic_name": "X", "substance_names": "", "dosage_form": "Injection"},
        {"package_ndc_642": "", "generic_name": "LIDOCAINE HYDROCHLORIDE INJECTION", "substance_names": "", "dosage_form": "Injection"},
        {"package_ndc_642": "", "generic_name": "LIDOCAINE TABLET", "substance_names": "LIDOCAINE HYDROCHLORIDE", "dosage_form": "Tablet"},
        {"package_ndc_642": "012345-0001-01", "generic_name": "SODIUM CHLORIDE", "substance_names": "SODIUM CHLORIDE", "dosage_form": "Injection"},
    ])
    out, links = join.match_shortages(sh, pv)
    assert list(out.match_method) == ["package_code", "name_form", "none_no_name_match", "none_package_not_in_scope"]
    assert set(links[links.match_method == "name_form"].package_ndc_642) == {"000409-4776-01"}   # combo not overmatched


def test_categories_and_company_clean():
    from engine import config
    r = config.load()["rules"]
    st, av = r["shortage_categories"]["status"], r["shortage_categories"]["availability"]
    assert [N.category(x, st) for x in ["Current", "To Be Discontinued", "Resolved", ""]] == ["current", "discontinuing", "resolved", "unknown"]
    assert [N.category(x, av) for x in ["Available", "Limited Availability", "Unavailable, 45 days", "Unvailable", None]] == \
        ["available", "limited", "unavailable", "unavailable", "unknown"]
    cr = r["company_names"]
    assert N.company_clean("Hospira, Inc.", cr) == N.company_clean("Hospira, Inc", cr) == "HOSPIRA"
    assert N.company_clean("Amneal Pharmaceuticals Private Limited", cr) == "AMNEAL PHARMACEUTICALS"
    assert N.company_clean("Fresenius Kabi USA, LLC", cr) == "FRESENIUS KABI USA"           # USA kept: map decides
    assert N.company_clean("Becton Dickinson and Company", cr) == "BECTON DICKINSON"


def test_company_map_only_approved_rows():
    from engine import companies
    df = pd.DataFrame({"company_clean": ["FRESENIUS KABI USA", "FRESENIUS KABI", "HOSPIRA"]})
    cm = pd.DataFrame([
        {"clean_name": "FRESENIUS KABI", "canonical_name": "FRESENIUS KABI USA", "status": "approved"},
        {"clean_name": "HOSPIRA", "canonical_name": "PFIZER", "status": "pending"},
    ])
    out = companies.apply(df, cm)
    assert list(out.company) == ["FRESENIUS KABI USA", "FRESENIUS KABI USA", "HOSPIRA"]


def test_area_filter(tmp_path, monkeypatch):
    from engine import config, join
    cfg = config.load()
    cfg["rules"]["therapeutic_areas"] = [{"name": "Anesthesia", "active": True, "substances": ["PROPOFOL"],
                                          "pharm_class_keywords": [], "shortage_categories": ["Anesthesia"]}]
    prod = pd.DataFrame([{"substance_names": "PROPOFOL", "pharm_class": ""}, {"substance_names": "HEPARIN", "pharm_class": ""}])
    p, s = join.filter_areas(cfg, prod, pd.DataFrame())
    assert list(p.substance_names) == ["PROPOFOL"]


def test_rebuild_day_from_archive(tmp_path):
    """Raw is kept permanently as one archive per day. Rebuilding a day with --offline
    from the archive must give the same joined tables as the original run."""
    from engine import archive
    pkg = "10 VIAL in 1 CARTON (0641-6060-10)  > 10 mL in 1 VIAL (0641-6060-01)"
    raw_day = tmp_path / "data" / "raw" / "2026-12-07"
    _write_raw(raw_day, [_ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", pkg)],
               [{"package_ndc": "0641-6060-10", "generic_name": "Midazolam Hydrochloride Injection", "status": "Current",
                 "dosage_form": "Injection", "openfda": {"application_number": ["ANDA075243"]}}])
    original, _ = R.run(tmp_path / "data", offline=raw_day, use_sheets=False, today="2026-12-07")
    f = archive.pack(raw_day, tmp_path / "archive")
    assert f.name == "raw-2026-12-07.tar.gz" and f.stat().st_size > 0
    restored = archive.unpack(f, tmp_path / "restore" / "raw")
    rebuilt, _ = R.main(["--offline", str(restored), "--no-sheets", "--data-dir", str(tmp_path / "rebuilt")])
    for t in ["package", "molecule_summary", "shortage_fda"]:
        cols = [c for c in original[t].columns if c != "pulled_at"]
        pd.testing.assert_frame_equal(original[t][cols].reset_index(drop=True), rebuilt[t][cols].reset_index(drop=True))


def test_early_exit_logged_once(tmp_path):
    pkg = "10 VIAL in 1 CARTON (0641-6060-10)  > 10 mL in 1 VIAL (0641-6060-01)"
    rec = [_ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", pkg)]
    def short(status):
        return [{"package_ndc": "0641-6060-10", "generic_name": "Midazolam Hydrochloride Injection", "status": status,
                 "dosage_form": "Injection", "openfda": {"application_number": ["ANDA075243"]}}]
    data = tmp_path / "data"
    for i, (day, status) in enumerate([("2026-12-07", "Current"), ("2026-12-08", "To Be Discontinued"), ("2026-12-09", "To Be Discontinued")]):
        raw_day = tmp_path / f"raw{i}"
        _write_raw(raw_day, rec, short(status))
        _, sig = R.run(data, offline=raw_day, use_sheets=False, today=day)
        n = int((sig.signal_type == "EARLY_EXIT").sum())
        assert n == (1 if day == "2026-12-08" else 0)
