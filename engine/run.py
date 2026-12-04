"""Run the engine: raw -> adapted -> joined -> signals -> outputs.

  python -m engine.run                 # full run, writes CSVs and (if secrets set) the Google Sheet
  python -m engine.run --no-sheets     # local run, CSV output only
  python -m engine.run --offline DIR   # use raw files already in DIR (no downloads); the day is
                                       # taken from the folder name (data/raw/2026-12-04) or --date
"""
import argparse
import json
from datetime import date
from pathlib import Path

import pandas as pd

from . import adapt, ai, companies, join, raw, signals
from .config import DATA_DIR, active_areas, enabled_sources, load


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-sheets", action="store_true")
    ap.add_argument("--offline", type=Path, help="read raw files from this folder instead of downloading")
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR)
    ap.add_argument("--date", help="run date YYYY-MM-DD (default: folder name of --offline, else today)")
    args = ap.parse_args(argv)
    day = args.date
    if not day and args.offline:
        try:
            day = date.fromisoformat(args.offline.name).isoformat()
        except ValueError:
            day = None
    return run(args.data_dir, offline=args.offline, use_sheets=not args.no_sheets, today=day)


def run(data_dir: Path, offline: Path = None, use_sheets: bool = True, today: str = None):
    cfg = load()
    today = today or date.today().isoformat()
    srcs = enabled_sources(cfg)
    raw_root = offline or (data_dir / "raw" / today)
    state_file = data_dir / "state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    log = []

    sheet = None
    if use_sheets:
        from . import sheets
        sheet = sheets.open_sheet()
        sheets.ensure_human_tabs(sheet)

    # ---- RAW ----
    files = {}
    for sid, src in srcs.items():
        d = raw_root / sid
        if src["kind"] in ("sheet_tab", "dailymed", "not_implemented"):
            continue
        try:
            if offline:
                files[sid] = sorted(d.glob("*"))
            elif src["kind"] == "openfda_api":
                files[sid] = raw.fetch_openfda(src, d)
            elif src["kind"] == "zip_file":
                files[sid] = raw.fetch_zip(src, d)
            h = raw.folder_hash(files[sid]) if files[sid] else ""
            log.append((sid, "ok", len(files[sid]), "unchanged" if state.get(sid) == h else "changed"))
            state[sid] = h
        except Exception as e:  # one failing source must not stop the others
            files[sid] = []
            log.append((sid, f"FAILED: {e}", 0, ""))

    # ---- ADAPTED ----
    m = cfg["mappings"]
    adapted = {}
    if files.get("ndc"):
        adapted.update(adapt.adapt_ndc(files["ndc"], m["ndc"], srcs["ndc"], rules=cfg["rules"]))
    else:
        raise SystemExit("NDC source returned no data; stopping (nothing to join).")
    if files.get("shortages_fda"):
        adapted.update(adapt.adapt_shortages_fda(files["shortages_fda"], m["shortages_fda"], srcs["shortages_fda"], rules=cfg["rules"]))
    if files.get("orange_book"):
        adapted.update(adapt.adapt_orange_book(files["orange_book"], m["orange_book"], srcs["orange_book"]))
    ashp_df = sheets.read_ashp(sheet) if sheet is not None else _local_ashp(data_dir)
    adapted.update(adapt.adapt_ashp_manual(ashp_df, m["shortages_ashp"], rules=cfg["rules"]))

    dm = srcs.get("dailymed_packaging")
    if dm and (active_areas(cfg) or not dm.get("only_when_ta_filter_active")):
        prod_in_area, _ = join.filter_areas(cfg, adapted["product"], adapted.get("shortage", pd.DataFrame()))
        d = raw_root / "dailymed_packaging"
        dm_files = sorted(d.glob("*.json")) if offline else raw.fetch_dailymed(dm, d, prod_in_area["spl_set_id"].tolist())
        adapted.update(adapt.adapt_dailymed(dm_files))
        log.append(("dailymed_packaging", "ok", len(dm_files), ""))

    _write_csvs(adapted, data_dir / "adapted")

    # ---- JOINED ----
    company_map = sheets.read_company_map(sheet) if sheet is not None else _local_csv(data_dir / "company_map.csv")
    joined = join.build(cfg, adapted, company_map)
    joined["label_facts"] = ai.fill_gaps(joined["label_facts"], cfg)
    sig = signals.detect(joined, data_dir / "snapshots", cfg, today)
    signals.save_snapshot(joined, data_dir / "snapshots", today)
    _write_csvs(dict(joined, signal_log=sig), data_dir / "joined")

    metrics = run_metrics(today, adapted, joined, sig, company_map)
    run_info = pd.DataFrame(
        [{"run_date": today, "source": s, "status": st, "files": n, "change": c} for s, st, n, c in log]
        + [{"run_date": today, "source": "areas_active", "status": ", ".join(a["name"] for a in active_areas(cfg)) or "none (all generic injectables)", "files": "", "change": ""}]
    )
    if sheet is not None:
        sheets.write_tables(sheet, joined, run_info, metrics)
        sheets.append_signals(sheet, sig)

    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=2))
    print(run_info.to_string(index=False))
    print(metrics.to_string(index=False))
    return joined, sig


def _local_ashp(data_dir: Path) -> pd.DataFrame:
    return _local_csv(data_dir / "ashp_manual.csv")


def _local_csv(f: Path) -> pd.DataFrame:
    if f.exists():
        return pd.read_csv(f, dtype=str).fillna("")
    return pd.DataFrame(columns=companies.COLUMNS) if f.name == "company_map.csv" else pd.DataFrame()


def run_metrics(today, adapted, joined, sig, company_map) -> pd.DataFrame:
    """Counts the team can check every day (run_metrics tab)."""
    pv, prod, sh = joined["package"], joined["product"], joined["shortage_fda"]
    n_sh = len(sh)
    mm = sh.match_method.value_counts() if n_sh else pd.Series(dtype=int)
    has_code = int((sh.package_ndc_642 != "").sum()) if n_sh else 0
    st = sig.signal_type.value_counts() if not sig.empty else pd.Series(dtype=int)
    m = [
        ("ndc_records", len(adapted["product"])),
        ("products_records_kept", len(prod)),
        ("product_codes_unique", prod.product_ndc_642.nunique()),
        ("packages", len(pv)),
        ("package_rows_repeated_in_same_record_removed", adapted["package"].attrs.get("exact_repeats_removed", 0)),
        ("package_codes_duplicated", int(pv.package_ndc_642.duplicated().sum())),
        ("products_with_holder", int(prod.holder_found_in_orange_book.sum())),
        ("packages_with_holder", int(pv.holder_found_in_orange_book.fillna(False).astype(bool).sum())),
        ("fda_shortage_records", n_sh),
        ("fda_shortage_with_package_code", has_code),
        ("fda_shortage_matched_by_package_code", int(mm.get("package_code", 0))),
        ("fda_shortage_matched_by_name_form", int(mm.get("name_form", 0))),
        ("fda_shortage_unmatched_package_not_in_scope", int(mm.get("none_package_not_in_scope", 0))),
        ("fda_shortage_unmatched_no_name_match", int(mm.get("none_no_name_match", 0))),
        ("packages_linked_to_fda_shortage", int((pv.fda_shortage_records > 0).sum())),
        ("companies_raw_names", prod.labeler_name_raw.nunique()),
        ("companies_after_cleaning_rules", prod.company_clean.nunique()),
        ("companies_after_approved_map", prod.company.nunique()),
        ("company_map_rows_approved", len(companies.approved_map(company_map))),
        ("signals_total", len(sig)),
    ] + [(f"signals_{k.lower()}", int(v)) for k, v in st.items()]
    return pd.DataFrame([{"run_date": today, "metric": k, "value": v} for k, v in m])


def _write_csvs(tables: dict, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        if isinstance(df, pd.DataFrame):
            df.to_csv(out / f"{name}.csv", index=False)


if __name__ == "__main__":
    main()
