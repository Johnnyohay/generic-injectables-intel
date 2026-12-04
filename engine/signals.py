"""Signal detection by comparing today's joined data with the previous snapshot.
Snapshots are small CSVs in data/snapshots/ and are committed by the daily run,
so the engine has a memory without a database server.

Rules (decisions Dec 4):
* A signal is logged only on the day it first appears (compare with the previous snapshot).
* EARLY_EXIT: a shortage record whose status becomes "To Be Discontinued" (or that first
  appears with that status).
* A package that leaves the list is an EXIT only if the same drug, strength and company
  has no other active package today. Otherwise it is a POSSIBLE_RELABEL for a person to check.
"""
from datetime import date
from pathlib import Path

import pandas as pd

SNAP_COLS = {
    "package": ["package_ndc_642", "product_ndc_642", "product_id", "generic_name", "substance_names", "strengths",
                "dosage_form", "company", "labeler_name", "appl_key", "evidence_url"],
    "shortage_fda": ["package_ndc_642", "generic_name", "company_name", "status", "status_std", "availability",
                     "availability_std", "update_date", "source_url"],
    "molecule_summary": ["molecule", "dosage_form", "n_holders", "holders", "thin_competition"],
}
COLUMNS = ["signal_date", "signal_type", "entity_key", "molecule", "company", "evidence", "source_url",
           "reviewed_by", "decision"]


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


def _drug_company_key(df: pd.DataFrame) -> pd.Series:
    drug = df.substance_names.where(df.substance_names != "", df.generic_name)
    return drug + "|" + df.strengths + "|" + df.dosage_form + "|" + df.company


def detect(joined: dict, snap_dir: Path, cfg: dict, today: str = None) -> pd.DataFrame:
    today = today or date.today().isoformat()
    rows = []
    statuses = {s.lower() for s in cfg["rules"]["signals"].get("shortage_statuses", ["current"])}

    # ---- packages: new, exit, possible relabel
    pkg = joined["package"].fillna("").astype(str)
    prev, prev_name = previous_snapshot(snap_dir, "package", today)
    if prev is not None:
        for c in SNAP_COLS["package"]:
            if c not in prev:
                prev[c] = ""
        new = pkg[~pkg.package_ndc_642.isin(prev.package_ndc_642)]
        gone = prev[~prev.package_ndc_642.isin(pkg.package_ndc_642)].copy()
        for _, r in new.iterrows():
            rows.append(_row(today, "NEW_PACKAGE", r.package_ndc_642, r.generic_name, r.company,
                             f"Not in {prev_name}", r.evidence_url))
        if not gone.empty:
            active = pkg.assign(_k=_drug_company_key(pkg)).groupby("_k").package_ndc_642.apply(list).to_dict()
            gone["_k"] = _drug_company_key(gone)
            for _, r in gone.iterrows():
                others = active.get(r._k, [])
                if others:
                    rows.append(_row(today, "POSSIBLE_RELABEL", r.package_ndc_642, r.generic_name, r.company,
                                     f"Left the list after {prev_name}. Same drug, strength and company still has "
                                     f"{len(others)} active package(s): {', '.join(others[:3])}. A person must check.",
                                     r.evidence_url))
                else:
                    rows.append(_row(today, "EXIT", r.package_ndc_642, r.generic_name, r.company,
                                     f"Left the list after {prev_name}. No other active package of the same drug, "
                                     f"strength and company. Check the NDC excluded file / end-marketing date.",
                                     r.evidence_url))

    # ---- shortages: started / resolved (fixed status categories)
    sh = joined.get("shortage_fda", pd.DataFrame()).fillna("")
    prev_s, prev_s_name = previous_snapshot(snap_dir, "shortage_fda", today)
    if not sh.empty and prev_s is not None and "status_std" in prev_s:
        cur = sh[sh.status_std.str.lower().isin(statuses)]
        prev_cur = prev_s[prev_s.status_std.str.lower().isin(statuses)]
        key = lambda d: d.generic_name + "|" + d.package_ndc_642
        for _, r in cur[~key(cur).isin(key(prev_cur))].iterrows():
            rows.append(_row(today, "SHORTAGE_STARTED_OR_ADDED", r.package_ndc_642, r.generic_name, r.company_name,
                             f"Status {r.status} ({r.status_std}), availability {r.availability or 'blank'} "
                             f"({r.availability_std}), FDA update {r.update_date}", r.source_url))
        for _, r in prev_cur[~key(prev_cur).isin(key(cur))].iterrows():
            rows.append(_row(today, "SHORTAGE_RESOLVED_OR_REMOVED", r.package_ndc_642, r.generic_name, r.company_name,
                             f"Was {r.status} in {prev_s_name}", r.source_url))
        # early exit: status is now "To Be Discontinued" (discontinuing) and was not in the previous snapshot
        disc = sh[sh.status_std == "discontinuing"]
        prev_disc = prev_s[prev_s.status_std == "discontinuing"]
        prev_status = dict(zip(key(prev_s), prev_s.status))
        for _, r in disc[~key(disc).isin(key(prev_disc))].iterrows():
            before = prev_status.get(r.generic_name + "|" + r.package_ndc_642)
            rows.append(_row(today, "EARLY_EXIT", r.package_ndc_642, r.generic_name, r.company_name,
                             f"Status now {r.status}; " + (f"was {before or 'blank'} in {prev_s_name}" if before is not None
                                                           else f"record not in {prev_s_name}") +
                             f". FDA update {r.update_date}", r.source_url))

    # ---- thin competition: only on the day a drug first becomes thin
    ms = joined.get("molecule_summary", pd.DataFrame())
    if not ms.empty:
        thin_now = ms[ms.thin_competition]
        prev_m, prev_m_name = previous_snapshot(snap_dir, "molecule_summary", today)
        if prev_m is not None:
            was_thin = set((prev_m[prev_m.thin_competition.str.upper() == "TRUE"].molecule + "|" +
                            prev_m[prev_m.thin_competition.str.upper() == "TRUE"].dosage_form))
            thin_now = thin_now[~(thin_now.molecule + "|" + thin_now.dosage_form).isin(was_thin)]
        thr = cfg["rules"]["signals"]["thin_competition_max_holders"]
        for _, r in thin_now.iterrows():
            rows.append(_row(today, "THIN_COMPETITION", r.molecule + " | " + r.dosage_form, r.molecule, r.holders,
                             f"{r.n_holders} holder(s) <= threshold {thr}", "computed from package table"))
    return pd.DataFrame(rows, columns=COLUMNS)


def _row(d, t, key, mol, company, evidence, url):
    return {"signal_date": d, "signal_type": t, "entity_key": key, "molecule": mol, "company": company,
            "evidence": evidence, "source_url": url, "reviewed_by": "", "decision": ""}
