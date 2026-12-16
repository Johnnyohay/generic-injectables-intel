"""Regression tests from real cases found in FDA data (guardrail G3) and tests for the
guardrails G1, G2, G4 and G5. Each test must stay true forever."""
import json

import pandas as pd
import pytest

from engine import config, raw
from engine import run as R
from tests.test_engine import _ndc_record, _write_raw

VANCO_OB = [
    "VANCOMYCIN HYDROCHLORIDE~INJECTABLE;INJECTION~VANCOMYCIN~FRESENIUS~EQ 500MG BASE/VIAL~A~204107~001~AP~Oct 26, 2017~No~No~RX~FRESENIUS KABI USA LLC",
    "VANCOMYCIN HYDROCHLORIDE~INJECTABLE;INJECTION~VANCOMYCIN~FRESENIUS~EQ 500MG BASE/VIAL~A~062663~001~AP~Sep 20, 2000~No~No~RX~FRESENIUS KABI USA LLC",
]
PKG = "25 VIAL in 1 TRAY (63323-221-38)  / 10 mL in 1 VIAL (63323-221-33)"


def _vanco(pkg, appl, doc):
    return _ndc_record("63323-221", "Vancomycin Hydrochloride", "Fresenius Kabi USA, LLC", appl, PKG,
                       pkg_suffix=pkg, set_id=doc, form="INJECTION, POWDER, LYOPHILIZED, FOR SOLUTION")


def _run(data, raw_dir, day):
    return R.run(data, offline=raw_dir, use_sheets=False, today=day)


def _csv(data, name):
    return pd.read_csv(data / "joined" / f"{name}.csv", dtype=str).fillna("")


def test_vancomycin_63323_221_four_packages_two_approvals(tmp_path):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    _write_raw(raw_dir, [_vanco("38", "ANDA204107", "d1"), _vanco("48", "ANDA204107", "d2"),
                         _vanco("10", "ANDA062663", "d3"), _vanco("16", "ANDA062663", "d4")], [], VANCO_OB)
    j, _ = _run(tmp_path / "data", raw_dir, "2026-12-07")
    pv = j["package"][j["package"].product_ndc_642 == "063323-0221"]
    assert sorted(pv.package_ndc_642) == ["063323-0221-10", "063323-0221-16", "063323-0221-38", "063323-0221-48"]
    assert set(pv.appl_key) == {"A204107", "A062663"}
    assert pv.holder_found_in_orange_book.all()
    rec = _csv(tmp_path / "data", "reconciliation")
    assert (rec.unexplained.astype(int) == 0).all()                       # nothing dropped without a reason


def test_sodium_chloride_shortage_never_flags_other_products(tmp_path):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    nacl = _ndc_record("0409-1111", "Sodium Chloride", "Hospira, Inc.", "ANDA075243", "x")
    nacl2 = _ndc_record("0338-5555", "Sodium Chloride", "Baxter Healthcare Corporation", "ANDA075243", "x")
    combo = _ndc_record("0409-2222", "Dextrose and Sodium Chloride", "Hospira, Inc.", "ANDA075243", "x",
                        ingredients=["Dextrose Monohydrate", "Sodium Chloride"])
    # shortage on the combination product's package, by package code
    _write_raw(raw_dir, [nacl, nacl2, combo], [{"package_ndc": "0409-2222-10", "generic_name": "Dextrose and Sodium Chloride Injection",
                                               "openfda": {"substance_name": ["DEXTROSE MONOHYDRATE", "SODIUM CHLORIDE"]}}])
    j, _ = _run(tmp_path / "data", raw_dir, "2026-12-07")
    pv = j["package"].set_index("package_ndc_642")
    assert pv.loc["000409-2222-10", "fda_shortage_records"] == 1
    assert pv.loc["000409-1111-10", "fda_shortage_records"] == 0       # sodium chloride alone: not flagged
    assert pv.loc["000338-5555-10", "fda_shortage_records"] == 0
    ms = j["molecule_summary"].set_index("molecule")
    assert not ms.loc["SODIUM CHLORIDE", "on_fda_list"]
    assert ms.loc["DEXTROSE; SODIUM CHLORIDE", "on_fda_list"]     # ingredient key (Dec 9): salt words removed


def test_northstar_furosemide_repeat_inside_one_record_is_one_row(tmp_path):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    rec = _ndc_record("72603-133", "Furosemide", "Northstar Rx LLC", "ANDA075243",
                      "25 VIAL in 1 CARTON (72603-133-25)  / 2 mL in 1 VIAL (72603-133-01)", packages=["25", "25"])
    _write_raw(raw_dir, [rec], [])
    j, _ = _run(tmp_path / "data", raw_dir, "2026-12-07")
    assert list(j["package"].package_ndc_642) == ["072603-0133-25"]
    rec = _csv(tmp_path / "data", "reconciliation")
    row = rec[rec.reason == "exact repeat of a package inside one record"]
    assert row.rows_removed.astype(int).tolist() == [1] and (rec.unexplained.astype(int) == 0).all()


def test_sevelamer_tablet_excluded_and_listed(tmp_path):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    sev = _ndc_record("0904-7209", "sevelamer hydrochloride", "Major Pharmaceuticals", "ANDA204724", "x",
                      form="TABLET, FILM COATED", route=("PARENTERAL",))
    keep = _ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")
    _write_raw(raw_dir, [sev, keep], [])
    j, _ = _run(tmp_path / "data", raw_dir, "2026-12-07")
    assert "0904-7209" not in set(j["product"].product_ndc)
    dq = _csv(tmp_path / "data", "dq_report")
    row = dq[dq.check.str.startswith("dosage form vs route")].iloc[0]
    assert row.status == "WARN" and "0904-7209" in row.detail
    rec = _csv(tmp_path / "data", "reconciliation")
    assert "never_injected_dosage_form" in set(rec.reason)


def test_dehydrated_alcohol_injection_included(tmp_path):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    alc = _ndc_record("50742-539", "dehydrated alcohol", "Ingenus Pharmaceuticals, LLC", "ANDA075243", "x",
                      form="INJECTION, SOLUTION", route=("PERCUTANEOUS",))
    _write_raw(raw_dir, [alc], [])
    j, _ = _run(tmp_path / "data", raw_dir, "2026-12-07")
    assert list(j["product"].product_ndc) == ["50742-539"]
    assert 'dosage_form:"INJECTION"' in raw.build_search(config.load()["sources"]["sources"]["ndc"])


def test_scope_change_produces_zero_signals(tmp_path, monkeypatch):
    data = tmp_path / "data"
    d1, d2 = data / "raw" / "2026-12-07", data / "raw" / "2026-12-08"
    a = _ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")
    b = _ndc_record("0641-7070", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x",
                    form="SOLUTION", route=("INTRAVESICAL",))       # out of scope today, in scope after the change
    c = _ndc_record("0641-8080", "Ketamine", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")
    _write_raw(d1, [a, b, c], [{"package_ndc": "0641-6060-10", "status": "Current"}])
    _run(data, d1, "2026-12-07")
    # day 2: one package leaves, a shortage turns "To Be Discontinued", AND the scope widens
    _write_raw(d2, [a, b], [{"package_ndc": "0641-6060-10", "status": "To Be Discontinued"}])
    real_load = config.load

    def widened():
        cfg = real_load()
        cfg["sources"]["sources"]["ndc"]["routes_any"] = cfg["sources"]["sources"]["ndc"]["routes_any"] + ["INTRAVESICAL"]
        return cfg
    monkeypatch.setattr(R, "load", widened)
    _, sig = _run(data, d2, "2026-12-08")
    assert sig.empty                                                    # 0 change signals logged
    sup = _csv(data, "signal_log_suppressed")
    assert {"EXIT", "EARLY_EXIT"} <= set(sup.signal_type)              # real changes kept for review
    assert "NEW_PACKAGE" not in set(sup.signal_type)                   # compared with day 1 REBUILT with the new scope
    m = _csv(data, "run_metrics").set_index("metric").value
    assert m["scope_change"] == "1"
    # the next day with the same scope logs normally again
    _write_raw(data / "raw" / "2026-12-09", [a, b], [{"package_ndc": "0641-6060-10", "status": "To Be Discontinued"}])
    _, sig3 = _run(data, data / "raw" / "2026-12-09", "2026-12-09")
    assert _csv(data, "run_metrics").set_index("metric").value["scope_change"] == "0"


# ---------------------------------------------------------------- decisions L, M, N, O (Dec 4)

def _groups_run(tmp_path, recs, titles):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    _write_raw(raw_dir, recs, [], titles=titles)
    return _run(tmp_path / "data", raw_dir, "2026-12-07")


def test_vancomycin_one_dosage_form_group(tmp_path):
    a = _ndc_record("63323-221", "Vancomycin Hydrochloride", "Fresenius Kabi USA, LLC", "ANDA062663", PKG,
                    form="INJECTION, POWDER, LYOPHILIZED, FOR SOLUTION", ingredients=["VANCOMYCIN HYDROCHLORIDE"])
    b = _ndc_record("70594-123", "Vancomycin Hydrochloride", "Xellia", "ANDA204107", PKG,
                    form="INJECTION, POWDER, FOR SOLUTION", ingredients=["VANCOMYCIN HYDROCHLORIDE"])
    j, _ = _groups_run(tmp_path, [a, b], {})
    ms = j["molecule_summary"]
    v = ms[ms.molecule == "VANCOMYCIN"]                      # ingredient key (Dec 9)
    assert len(v) == 1 and v.iloc[0].dosage_form_group == "powder for injection"
    assert v.iloc[0].n_labelers == 2                                    # both labelers counted in one group
    # no Orange Book file in this fixture: owner decision Dec 9 (6a), a labeler is never counted as a holder
    assert v.iloc[0].n_holders == 0 and v.iloc[0].n_packages_holder_unknown == 2
    assert "INJECTION, POWDER, FOR SOLUTION" in v.iloc[0].dosage_forms_raw   # raw spellings kept


def test_cefotaxime_bare_injection_resolved_from_label_title(tmp_path):
    # real case: Hikma 0143-9935 lists dosage form "INJECTION"; its label title is "Cefotaxime for Injection, USP"
    hik = _ndc_record("0143-9935", "Cefotaxime", "Hikma Pharmaceuticals USA Inc.", "ANDA065049", "x",
                      form="INJECTION", set_id="hik", ingredients=["CEFOTAXIME SODIUM"])
    oth = _ndc_record("0409-1111", "Cefotaxime", "Hospira, Inc.", "ANDA065050", "x",
                      form="INJECTION, POWDER, FOR SOLUTION", ingredients=["CEFOTAXIME SODIUM"])
    leu = _ndc_record("63323-631", "Leucovorin Calcium", "Fresenius Kabi USA, LLC", "ANDA040347", "x",
                      form="INJECTION", set_id="leu")
    unk = _ndc_record("0409-2222", "Heparin Lock Flush", "Hospira, Inc.", "ANDA040348", "x",
                      form="INJECTION", set_id="unk")
    j, _ = _groups_run(tmp_path, [hik, oth, leu, unk], {"hik": "Cefotaxime for Injection, USP",
                                                        "leu": "LEUCOVORIN CALCIUM INJECTION, USP Rx only",
                                                        "unk": "Heparin Lock Flush Solution"})
    ms = j["molecule_summary"]
    assert list(ms[ms.molecule == "CEFOTAXIME"].dosage_form_group) == ["powder for injection"]
    p = j["product"].set_index("product_ndc")
    assert p.loc["63323-631", "dosage_form_group"] == "solution for injection"
    assert p.loc["0409-2222", "dosage_form_group"] == "unspecified"   # title does not settle it
    dq = _csv(tmp_path / "data", "dq_report")
    row = dq[dq.check == "dosage form group unspecified"].iloc[0]
    assert row.status == "WARN" and "0409-2222" in row.detail


def test_azelastine_eye_drops_excluded(tmp_path):
    aze = _ndc_record("61314-308", "Azelastine Hydrochloride", "Sandoz Inc", "ANDA090000", "x",
                      form="SOLUTION/ DROPS", route=("INTRAOCULAR",))
    keep = _ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")
    j, _ = _groups_run(tmp_path, [aze, keep], {})
    assert "61314-308" not in set(j["product"].product_ndc)
    dq = _csv(tmp_path / "data", "dq_report")
    assert "61314-308" in dq[dq.check.str.startswith("dosage form vs route")].iloc[0].detail


def test_azithromycin_oral_suspension_excluded_by_label_title(tmp_path):
    azi = _ndc_record("71205-253", "Azithromycin", "Proficient Rx LP", "ANDA065000", "x",
                      form="POWDER, FOR SUSPENSION", route=("PARENTERAL",), set_id="azi")
    keep = _ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")
    j, _ = _groups_run(tmp_path, [azi, keep], {"azi": "These highlights do not include all the information needed "
                                                      "to use AZITHROMYCIN FOR ORAL SUSPENSION safely and effectively."})
    assert "71205-253" not in set(j["product"].product_ndc)
    rec = _csv(tmp_path / "data", "reconciliation")
    assert rec[(rec.reason == "never_injected_label_title") & rec.step.str.startswith("product records")].rows_removed.astype(int).sum() == 1
    assert (rec.unexplained.astype(int) == 0).all()


def test_irrigation_only_dropped_alcohol_kept(tmp_path):
    irr = _ndc_record("65219-495", "Water", "Fresenius Kabi USA, LLC", "ANDA018000", "x",
                      form="INJECTION", route=("IRRIGATION",))
    acd = _ndc_record("43203-852", "Anticoagulant Citrate Dextrose", "Arteriocyte", "ANDA018001", "x",
                      form="INJECTION", route=("EXTRACORPOREAL",))
    alc = _ndc_record("50742-539", "Dehydrated Alcohol", "Ingenus Pharmaceuticals, LLC", "ANDA075243", "x",
                      form="INJECTION, SOLUTION", route=("PERCUTANEOUS",))
    both = _ndc_record("0409-7777", "Sodium Chloride", "Hospira, Inc.", "ANDA075243", "x",
                       form="INJECTION", route=("IRRIGATION", "INTRAVENOUS"))
    j, _ = _groups_run(tmp_path, [irr, acd, alc, both], {})
    assert sorted(j["product"].product_ndc) == ["0409-7777", "50742-539"]
    rec = _csv(tmp_path / "data", "reconciliation")
    assert rec[(rec.reason == "only_route_irrigation_or_extracorporeal") & rec.step.str.startswith("product records")].rows_removed.astype(int).sum() == 2


def test_possible_transfer_when_approval_moves_to_another_labeler(tmp_path):
    data = tmp_path / "data"
    old = _ndc_record("25021-311", "Furosemide", "Sagent Pharmaceuticals", "ANDA075243", "x")
    new = _ndc_record("70860-311", "Furosemide", "Athenex Pharmaceutical Division", "ANDA075243", "x")
    gone = _ndc_record("0641-9090", "Ketamine", "Hikma Pharmaceuticals USA Inc.", "ANDA099999", "x")
    _write_raw(data / "raw" / "2026-12-07", [old, gone], [])
    _run(data, data / "raw" / "2026-12-07", "2026-12-07")
    _write_raw(data / "raw" / "2026-12-08", [new], [])
    _, sig = _run(data, data / "raw" / "2026-12-08", "2026-12-08")
    t = dict(zip(sig.entity_key, sig.signal_type))
    assert t["025021-0311-10"] == "POSSIBLE_TRANSFER"                  # A075243 now listed by Athenex
    assert "ATHENEX" in sig.set_index("entity_key").loc["025021-0311-10", "evidence"].upper()
    assert t["000641-9090-10"] == "EXIT"                                # approval not active anywhere


def test_dailymed_package_text_stored_as_text():
    from engine import adapt
    assert adapt.dailymed_text({"package_descriptions": ["5  in 1 CARTON", "1 mL in 1 VIAL, SINGLE-DOSE"]}) \
        == "5  in 1 CARTON / 1 mL in 1 VIAL, SINGLE-DOSE"
    assert adapt.dailymed_text({"description": "1 VIAL in 1 CARTON"}) == "1 VIAL in 1 CARTON"


def test_orange_book_freshness_uses_file_date_inside_zip(tmp_path):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    _write_raw(raw_dir, [_ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")], [])
    _run(tmp_path / "data", raw_dir, "2026-12-07")
    dq = _csv(tmp_path / "data", "dq_report").set_index("check")
    assert dq.loc["source freshness: orange_book", "value"] == "24"     # 2026-11-13 -> 2026-12-07
    assert "2026-11-13" in dq.loc["source freshness: orange_book", "detail"]


# ---------------------------------------------------------------- Dec 8: class tags, Drugs@FDA

def test_class_tags_keep_all_records(tmp_path):
    vanc = _ndc_record("63323-221", "Vancomycin Hydrochloride", "Fresenius Kabi USA, LLC", "ANDA062663", PKG,
                       form="INJECTION, POWDER, LYOPHILIZED, FOR SOLUTION")
    vanc["pharm_class"] = ["Glycopeptide Antibacterial [EPC]", "Glycopeptides [CS]"]
    mid = _ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")
    other = _ndc_record("0409-1234", "Exampleine", "Hospira, Inc.", "ANDA075244", "x")   # no class word, no listed substance
    other["pharm_class"] = []
    j, _ = _groups_run(tmp_path, [vanc, mid, other], {})
    p = j["product"].set_index("product_ndc").therapeutic_classes
    assert p["63323-221"] == "Anti-infectives"
    assert p["0641-6060"] == "Anesthesia and analgesia"                   # Benzodiazepine [EPC]
    assert p["0409-1234"] == "Unclassified"
    assert len(j["product"]) == 3                                          # tags only, nothing dropped


def test_drugs_at_fda_original_approval_date(tmp_path):
    import zipfile
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    _write_raw(raw_dir, [_ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")], [])
    (raw_dir / "drugs_at_fda").mkdir()
    with zipfile.ZipFile(raw_dir / "drugs_at_fda" / "source.zip", "w") as z:
        z.writestr("Submissions.txt", "ApplNo\tSubmissionClassCodeID\tSubmissionType\tSubmissionNo\tSubmissionStatus\tSubmissionStatusDate\n"
                   "075243\t1\tORIG\t1\tAP\t2000-06-20 00:00:00\n075243\t2\tSUPPL\t5\tAP\t2010-01-01 00:00:00\n")
        z.writestr("Applications.txt", "ApplNo\tApplType\tApplPublicNotes\tSponsorName\n075243\tANDA\t\tHIKMA\n")
    j, _ = _run(tmp_path / "data", raw_dir, "2026-12-07")
    p = j["product"].iloc[0]
    assert p.appl_approval_date == "2000-06-20" and p.appl_sponsor == "HIKMA"
    ms = j["molecule_summary"].iloc[0]
    assert ms.newest_appl_approval == "2000-06-20" and ms.appls_approved_recent == 0
    dq = _csv(tmp_path / "data", "dq_report").set_index("check")
    assert dq.loc["columns:drugs_at_fda", "status"] == "PASS"


# ---------------------------------------------------------------- G2 / G5 BLOCK checks

def test_block_missing_column_stops_before_outputs(tmp_path):
    raw_dir = tmp_path / "data" / "raw" / "2026-12-07"
    rec = _ndc_record("0641-6060", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x")
    del rec["labeler_name"]                                             # the source renamed a field
    _write_raw(raw_dir, [rec], [])
    with pytest.raises(SystemExit, match="BLOCK"):
        _run(tmp_path / "data", raw_dir, "2026-12-07")
    dq = _csv(tmp_path / "data", "dq_report")
    assert (dq.status == "BLOCK").any()
    assert not (tmp_path / "data" / "snapshots").exists()               # no snapshot saved on BLOCK


def test_block_records_change_over_10_pct(tmp_path, monkeypatch):
    real_load = config.load

    def small():
        cfg = real_load()
        cfg["rules"]["dq"]["min_records_for_change_check"] = 1
        return cfg
    monkeypatch.setattr(R, "load", small)
    data = tmp_path / "data"
    recs = [_ndc_record(f"0641-{i:04d}", "Midazolam Hydrochloride", "Hikma Pharmaceuticals USA Inc.", "ANDA075243", "x") for i in range(20)]
    _write_raw(data / "raw" / "2026-12-07", recs, [])
    _run(data, data / "raw" / "2026-12-07", "2026-12-07")
    _write_raw(data / "raw" / "2026-12-08", recs[:15], [])               # -25%, same scope
    with pytest.raises(SystemExit, match="BLOCK"):
        _run(data, data / "raw" / "2026-12-08", "2026-12-08")


def test_reconciliation_flags_unexplained_rows():
    from engine import dq
    rec = pd.DataFrame([{"run_date": "d", "source": "ndc", "step": "x", "rows_before": 10, "rows_after": 8,
                         "reason": "(none)", "rows_removed": 0, "unexplained": 2}])
    rows = dq.run_checks("2026-12-07", config.load(), {}, {}, {}, False,
                         {"_ndc_audit": {}, "shortage": pd.DataFrame()},
                         {"package": pd.DataFrame({"package_ndc_642": ["a", "a"], "holder_found_in_orange_book": [True, True]}),
                          "product": pd.DataFrame({"labeler_name_raw": ["x"]}), "shortage_fda": pd.DataFrame()}, rec, {})
    blocks = {r["check"] for r in rows if r["status"] == "BLOCK"}
    assert blocks == {"row reconciliation", "package code unique (joined)"}


# ---------------------------------------------------------------- G4 config change log

def test_every_config_change_is_in_changelog():
    h = config.config_files_hash()
    text = (config.CONFIG_DIR / "CHANGELOG.md").read_text()
    assert f"config hash: {h}" in text, (
        f"config/ changed. Add an entry to config/CHANGELOG.md with date, what changed, why, and 'config hash: {h}'.")


def test_context_name_keys():
    from engine import context
    assert context.key("Piperacillin Sodium/Tazobactam Sod") == "PIPERACILLIN|TAZOBACTAM"
    assert context.key("PIPERACILLIN SODIUM; TAZOBACTAM SODIUM") == "PIPERACILLIN|TAZOBACTAM"
    assert context.base("Vancomycin HCl") == "VANCOMYCIN"
    assert context.base("CALCIUM GLUCONATE") == "CALCIUM GLUCONATE"     # a cation first word is kept


def test_license_levels():
    import pandas as pd
    from engine import context
    row = lambda m, dea="", cls="": next(pd.DataFrame([{"molecule": m, "dosage_form_group": "x", "dea_schedule": dea,
                                                         "therapeutic_classes": cls}]).itertuples())
    ip = {"NEWDRUG": {"patents": {("123", "2031-01-01", True)}, "excl": set()}}
    assert context.licenses(row("SUFENTANIL", "CII"), "SUFENTANIL", {}, "2026-12-14")["license_level"] == "high"
    assert context.licenses(row("LORAZEPAM", "CIV"), "LORAZEPAM", {}, "2026-12-14")["license_level"] == "medium"
    assert context.licenses(row("TECHNETIUM TC-99M SESTAMIBI"), "X", {}, "2026-12-14")["license_level"] == "high"
    r = context.licenses(row("NEWDRUG"), "NEWDRUG", ip, "2026-12-14")
    assert r["license_level"] == "high" and r["license_until"] == "2031-01-01"
    assert context.licenses(row("WATER"), "WATER", {}, "2026-12-14")["license_level"] == "low"


def test_agent_tasks():
    from agents import dispatch
    t = {"schema": "agent-task/1", "task_type": "gpo_bid", "agent": "contracting", "drug": {"molecule": "X", "dosage_form_group": "y"},
         "inputs": {}, "human_approval": True, "created_from": "test", "run_date": "2026-12-14"}
    ok, msg = dispatch.dispatch("text\n```json\n" + __import__("json").dumps(t) + "\n```")
    assert ok and "queued" in msg
    t["human_approval"] = False
    assert not dispatch.dispatch(__import__("json").dumps(t))[0]          # outward agent needs approval
    t.update(human_approval=True, agent="analyst")
    assert not dispatch.dispatch(__import__("json").dumps(t))[0]          # wrong agent for the task type


def test_workflows_parse():
    """Dec 15: YAML typos stopped the daily and AI runs for a day without anyone seeing it."""
    import glob
    import yaml
    for f in glob.glob(".github/workflows/*.yml"):
        assert isinstance(yaml.safe_load(open(f)), dict), f


def test_decision_product_line_and_score():
    from engine import decision as d
    assert d.container("25 VIAL in 1 CARTON (1-2-3)  / 2 mL in 1 VIAL") == ("VIAL", 2.0)
    assert d.container("24 BAG in 1 CARTON (1)  / 50 mL in 1 BAG (2)")[0] == "BAG"
    assert d.fmt("VIAL", "INJECTION, SOLUTION", "150 mg/mL") == "vial"
    assert d.fmt("VIAL", "INJECTION", "1 g/1") == "powder vial"            # amount per container = powder
    assert d.fmt("BAG", "INJECTION", "100 g/1") == "pharmacy bulk"
    assert d.fmt("BAG", "INJECTION, SOLUTION", "900 mg/50mL") == "IV bag"
    assert d.amount("500 mg/2 mL", 4) == (1000.0, "mg") and d.amount("1 g/1", None) == (1000.0, "mg")
    assert d.hcpcs_unit("Injection, cefazolin sodium, 500 mg") == (500.0, "mg")
    w = {"a": 60, "b": 40}
    assert d.score_row({"a": 5, "b": None}, w) == (68.0, 0.6, 68.0, 100.0)  # missing b: low counts 1, high counts 5
    assert d.band(0.95, 0.9, 0.6) == 5 and d.band(0.7, 0.9, 0.6) == 3 and d.band(0.1, 0.9, 0.6) == 1


def test_decision_weights_add_to_100():
    from engine import config
    assert sum(config.load()["decision"]["weights"].values()) == 100


def test_decision_amount_label_and_text():
    from engine import decision as d
    assert d.amount("1 g/20mL", 20) == (1000.0, "mg") and d.amount("1 g/1", None) == (1000.0, "mg")
    assert d.amount("1 g/1.5g; .5 g/1.5g", None) == (1000.0, "mg")          # per container powder weight
    assert d.amount_label(1000.0, "mg", 20, "vial") == "1000 mg"              # same label: one line
    assert d.amount_label(400.0, "mg", 250, "IV bag") == "400 mg in 250 mL"
    assert d.parse_presentation("Carboplatin, Injection, 600 mg/65 mL (NDC 1)") == {"format": "vial?", "amount": 600.0, "unit": "mg"}
    assert d.parse_presentation("Heparin 1,000 units/mL; 10 mL vial")["amount"] == 10000.0
    assert d.parse_presentation("Propranolol, Injection, 1 mg/1 mL (NDC 1)") == {}   # not sure: goes to the AI
    assert d._norm("Hospira, Inc.") == d._norm("HOSPIRA INC") == "HOSPIRA"


def test_ai_answers_are_checked():
    from engine import analyst as a
    assert a.name_ok("Cytarabine (Conventional)", "CYTARABINE")
    assert not a.name_ok("Bupivacaine with Epinephrine", "EPINEPHRINE; LIDOCAINE")
    assert not a.name_ok("Ferric Gluconate Complex", "FERRIC CARBOXYMALTOSE")
    assert a._amount_ok("Heparin 1,000 units/mL, 10 mL vial", 10000) and not a._amount_ok("Heparin 1,000 units/mL", 5000)


def test_orange_book_reads_route_only_injectables(tmp_path):
    """Dec 15: 'POWDER;INTRAVENOUS' and 'SOLUTION;INTRAMUSCULAR' are injectables; eye drops and tablets are not."""
    import zipfile
    from engine.decision import orange_book_injectables
    rows = ["Ingredient~DF;Route~Trade_Name~Applicant~Strength~Appl_Type~Appl_No~Product_No~TE_Code~Approval_Date~RLD~RS~Type~Applicant_Full_Name",
            "DALBAVANCIN HYDROCHLORIDE~POWDER;INTRAVENOUS~X~A~1~A~000001~001~~~No~No~RX~A INC",
            "MOXIFLOXACIN HYDROCHLORIDE~SOLUTION;INTRAVENOUS~X~B~1~A~000002~001~~~No~No~RX~B INC",
            "GENTAMICIN SULFATE~INJECTABLE;INJECTION~X~C~1~A~000003~001~~~No~No~RX~C INC",
            "MOXIFLOXACIN HYDROCHLORIDE~SOLUTION/DROPS;OPHTHALMIC~X~D~1~A~000004~001~~~No~No~RX~D INC",
            "AMOXICILLIN~TABLET;ORAL~X~E~1~A~000005~001~~~No~No~RX~E INC"]
    z = tmp_path / "ob.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("products.txt", "\n".join(rows))
    ob = orange_book_injectables(z)
    assert sorted(ob.appl_key) == ["A000001", "A000002", "A000003"]


def test_cms_name_drops_marks_and_diluents():
    """Dec 16: 'Ceftriaxone In Is-Osm Dextrose*' must match ceftriaxone, so the price is per unit, not per claim."""
    from engine.decision import cms_name
    assert cms_name("Ceftriaxone In Is-Osm Dextrose*") == "Ceftriaxone"
    assert cms_name("Clindamycin Phosphate/D5W*") == "Clindamycin Phosphate"
    assert cms_name("Ciprofloxacin In 5 % Dextrose*") == "Ciprofloxacin"
    assert cms_name("Ampicillin Sod/Sulbactam Sod*") == "Ampicillin Sod/Sulbactam Sod"
