"""Real shortage end dates (decision Dec 9, item 1c).

FDA gives no end date. Its update_date can change long after a shortage ends, so (update_date -
initial_posting_date) is only an UPPER BOUND. From Dec 9 the engine compares each day's shortage
snapshot with the one before and stores the FIRST day a record is seen with status resolved
(status_change_date). The file data/snapshots/shortage_status_changes.csv is append-only: a row is
never changed or removed. The old upper-bound method stays in its own column.

Record key: package_ndc_642 | company_name | generic_name. A key is resolved only when every one of
its rows is resolved (same rule as the HHS/ASPE data brief, Jan 8, 2025, p. 4).
"""
from pathlib import Path

import pandas as pd

FILE = "shortage_status_changes.csv"
COLUMNS = ["record_key", "package_ndc_642", "company_name", "generic_name", "status_change_date",
           "previous_snapshot_date", "status_before", "status_after", "detected_by_run"]


def _key(df: pd.DataFrame) -> pd.Series:
    return df.package_ndc_642.fillna("") + "|" + df.company_name.fillna("") + "|" + df.generic_name.fillna("")


def _resolved_keys(df: pd.DataFrame) -> dict:
    """{key: (is_resolved, statuses)} where is_resolved = every row of the key is resolved."""
    if df is None or df.empty:
        return {}
    st = df["status_std"] if "status_std" in df else df["status"].fillna("").str.lower().map(
        lambda s: "resolved" if "resolved" in s else s)
    d = pd.DataFrame({"k": _key(df), "s": st.fillna("")})
    return {k: (set(g.s) == {"resolved"}, "; ".join(sorted(set(g.s)))) for k, g in d.groupby("k")}


def detect(prev: pd.DataFrame, prev_day: str, today_df: pd.DataFrame, today: str, run_day: str = None) -> pd.DataFrame:
    """Keys resolved today that were in the previous snapshot and not resolved there.
    A key that is new today and already resolved is not a change (its end date is unknown)."""
    a, b = _resolved_keys(prev), _resolved_keys(today_df)
    rows = []
    for k, (res, sts) in b.items():
        if res and k in a and not a[k][0]:
            p, c, g = k.split("|", 2)
            rows.append({"record_key": k, "package_ndc_642": p, "company_name": c, "generic_name": g,
                         "status_change_date": today, "previous_snapshot_date": prev_day,
                         "status_before": a[k][1], "status_after": sts, "detected_by_run": run_day or today})
    return pd.DataFrame(rows, columns=COLUMNS)


def append(snap_dir: Path, new: pd.DataFrame) -> pd.DataFrame:
    """Append-only store: keeps the first status_change_date of each key."""
    f = Path(snap_dir) / FILE
    old = pd.read_csv(f, dtype=str).fillna("") if f.exists() else pd.DataFrame(columns=COLUMNS)
    add = new[~new.record_key.isin(set(old.record_key))] if not new.empty else new
    out = pd.concat([old, add], ignore_index=True)[COLUMNS] if not add.empty else old
    out.to_csv(f, index=False)
    return out


def attach(shortage: pd.DataFrame, store: pd.DataFrame) -> pd.DataFrame:
    """shortage_fda gets status_change_date (observed first resolved day, blank if not observed) and
    end_date_last_update (the old upper-bound method: update_date of a resolved record). Both kept."""
    s = shortage.copy()
    if s.empty:
        return s
    s["record_key"] = _key(s)
    first = dict(zip(store.record_key, store.status_change_date)) if store is not None and not store.empty else {}
    s["status_change_date"] = s.record_key.map(lambda k: first.get(k, ""))
    s["end_date_last_update"] = s.update_date.where(s.status_std == "resolved", "")
    return s.drop(columns="record_key")


def backfill(snap_dir: Path) -> pd.DataFrame:
    """Walk the stored daily snapshots in order and record every change found."""
    files = sorted(Path(snap_dir).glob("shortage_fda_*.csv.gz"))
    found = []
    for a, b in zip(files, files[1:]):
        da, db = a.name[13:23], b.name[13:23]
        found.append(detect(pd.read_csv(a, dtype=str).fillna(""), da, pd.read_csv(b, dtype=str).fillna(""), db, "backfill"))
    return pd.concat(found, ignore_index=True) if found else pd.DataFrame(columns=COLUMNS)
