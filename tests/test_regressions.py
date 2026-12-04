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
    assert ms.loc["DEXTROSE MONOHYDRATE; SODIUM CHLORIDE", "on_fda_list"]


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
