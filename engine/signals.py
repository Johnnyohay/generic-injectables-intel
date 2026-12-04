"""Signal detection by comparing today's joined data with the previous snapshot.
Snapshots are small CSVs in data/snapshots/ and are committed by the daily run,
so the engine has a memory without a database server."""
from datetime import date
from pathlib import Path

import pandas as pd

SNAP_COLS = {
    "product": ["product_ndc_642", "product_ndc", "generic_name", "labeler_name", "appl_key", "application_holder", "evidence_url"],
    "shortage_fda": ["package_ndc_642", "generic_name", "company_name", "status", "update_date", "source_url"],
}


def save_snapshot(joined: dict, snap_dir: Path, today: str = None) -> None:
    today = today or date.today().isoformat()
    snap_dir.mkdir(parents=True, exist_ok=True)
    for name, cols in SNAP_COLS.items():
        df = joined.get(name)
        if df is None or df.empty:
            continue
        df[[c for c in cols if c in df.columns]].to_csv(snap_dir / f"{name}_{today}.csv.gz", index=False)


def previous_snapshot(snap_dir: Path, name: str, today: str):
    files = sorted(f for f in snap_dir.glob(f"{name}_*.csv.gz") if f.name < f"{name}_{today}")
    return (pd.read_csv(files[-1], dtype=str).fillna(""), files[-1].name) if files else (None, None)


def detect(joined: dict, snap_dir: Path, cfg: dict, today: str = None) -> pd.DataFrame:
    today = today or date.today().isoformat()
    rows = []
    prod = joined["product"].fillna("")
    prev, prev_name = previous_snapshot(snap_dir, "product", today)
    if prev is not None:
        new = prod[~prod.product_ndc_642.isin(prev.product_ndc_642)]
        gone = prev[~prev.product_ndc_642.isin(prod.product_ndc_642)]
        for _, r in new.iterrows():
            rows.append(_row(today, "NEW_PRODUCT", r.product_ndc_642, r.generic_name, r.labeler_name,
                             f"Not in {prev_name}", r.get("evidence_url", "")))
        for _, r in gone.iterrows():
            rows.append(_row(today, "PRODUCT_LEFT_LISTING", r.product_ndc_642, r.generic_name, r.labeler_name,
                             f"In {prev_name}, not today. Check NDC excluded file / end-marketing date.", r.get("evidence_url", "")))

    sh = joined.get("shortage_fda", pd.DataFrame()).fillna("")
    statuses = {s.upper() for s in cfg["rules"]["signals"].get("shortage_statuses", ["Current"])}
    prev_s, prev_s_name = previous_snapshot(snap_dir, "shortage_fda", today)
    if not sh.empty:
        cur = sh[sh.status.str.upper().isin(statuses)]
        if prev_s is not None:
            prev_cur = prev_s[prev_s.status.str.upper().isin(statuses)]
            key = lambda d: d.generic_name + "|" + d.package_ndc_642
            for _, r in cur[~key(cur).isin(key(prev_cur))].iterrows():
                rows.append(_row(today, "SHORTAGE_STARTED_OR_ADDED", r.package_ndc_642, r.generic_name, r.company_name,
                                 f"Status {r.status}, FDA update {r.update_date}", r.source_url))
            for _, r in prev_cur[~key(prev_cur).isin(key(cur))].iterrows():
                rows.append(_row(today, "SHORTAGE_RESOLVED_OR_REMOVED", r.package_ndc_642, r.generic_name, r.company_name,
                                 f"Was {r.status} in {prev_s_name}", r.source_url))

    ms = joined.get("molecule_summary", pd.DataFrame())
    if not ms.empty:
        for _, r in ms[ms.thin_competition].iterrows():
            rows.append(_row(today, "THIN_COMPETITION", r.molecule + " | " + r.dosage_form, r.molecule, r.holders,
                             f"{r.n_holders} holder(s) <= threshold {cfg['rules']['signals']['thin_competition_max_holders']}",
                             "computed from product table"))
    return pd.DataFrame(rows, columns=["signal_date", "signal_type", "entity_key", "molecule", "company",
                                       "evidence", "source_url", "reviewed_by", "decision"])


def _row(d, t, key, mol, company, evidence, url):
    return {"signal_date": d, "signal_type": t, "entity_key": key, "molecule": mol, "company": company,
            "evidence": evidence, "source_url": url, "reviewed_by": "", "decision": ""}
