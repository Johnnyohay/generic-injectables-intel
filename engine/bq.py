"""Write the engine output to BigQuery (the database). The Google Sheet stays the team view.

On only when the environment variable BQ_DATASET is set (the daily workflow sets it). Tests and
local dry runs do not need BigQuery.

Tables in the dataset:
- current tables, one per Sheet machine tab (molecule_summary, package, ...): replaced each run.
- the hand-entered tabs (ashp_manual, company_map, verification_log): a copy, replaced each run.
  People still type in the Sheet. BigQuery never writes back to the Sheet.
- history_<name> (molecule_summary, package, shortage_fda, product): one block of rows per snapshot_date,
  appended, all text. From the engine: the full table. From the backfill: the narrow columns that
  data/snapshots kept. A day already in the table is not added again.
- signal_log: append only, the same rule as the Sheet (a signal is never logged twice).

Only load jobs and SELECT queries are used (no DML), so the free BigQuery sandbox works. In the sandbox
every table expires 60 days after it was last given an expiry date: each write renews it.

Backfill (from the Mac, once):  python -m engine.bq backfill
"""
import datetime as dt
import io
import json
import os
import sys
from pathlib import Path

import pandas as pd

from . import sheets

HISTORY = ["molecule_summary", "package", "shortage_fda", "product", "ai_insights"]
SIGNAL_KEY = ["signal_date", "signal_type", "entity_key"]
RENEW_DAYS = 59


def enabled() -> bool:
    return bool(os.environ.get("BQ_DATASET"))


def client():
    from google.cloud import bigquery
    from google.oauth2 import service_account

    info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/bigquery"])
    return bigquery.Client(project=os.environ.get("BQ_PROJECT") or info["project_id"], credentials=creds)


def _ds(c) -> str:
    return f"{c.project}.{os.environ['BQ_DATASET']}"


def bq_type(s: pd.Series) -> str:
    """Typed columns only where pandas already holds a type. Text stays text (codes keep leading zeros)."""
    if pd.api.types.is_bool_dtype(s):
        return "BOOL"
    if pd.api.types.is_integer_dtype(s):
        return "INT64"
    if pd.api.types.is_float_dtype(s):
        return "FLOAT64"
    return "STRING"


def clean_names(df: pd.DataFrame) -> pd.DataFrame:
    """BigQuery column names: letters, digits, underscore; not starting with a digit."""
    import re
    names = []
    for c in map(str, df.columns):
        n = re.sub(r"[^0-9a-zA-Z_]", "_", c).strip("_") or "col"
        names.append("c_" + n if n[0].isdigit() else n)
    out = df.copy()
    out.columns = names
    return out


def as_text(df: pd.DataFrame) -> pd.DataFrame:
    return df.astype(object).where(df.notna(), "").astype(str)


def _load(c, table: str, df: pd.DataFrame, mode: str, all_text: bool = False):
    from google.cloud import bigquery

    df = clean_names(as_text(df) if all_text else df)
    schema = [bigquery.SchemaField(col, "STRING" if all_text else bq_type(df[col])) for col in df.columns]
    cfg = bigquery.LoadJobConfig(
        schema=schema, source_format=bigquery.SourceFormat.CSV, skip_leading_rows=1,
        allow_quoted_newlines=True, write_disposition=mode,
        schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION] if mode == "WRITE_APPEND" else None)
    buf = io.BytesIO(df.to_csv(index=False).encode("utf-8"))
    c.load_table_from_file(buf, table, job_config=cfg).result()
    _renew(c, table)


def _renew(c, table: str):
    t = c.get_table(table)
    try:
        t.expires = None                       # with billing on: keep forever
        c.update_table(t, ["expires"])
    except Exception:                          # sandbox: under 60 days, renewed on every write
        # Dec 14: the sandbox refused 59 days and took 58 (its limit is not exactly now + 60 days),
        # so step down until it is accepted.
        last = None
        for days in (RENEW_DAYS, 55, 50, 45):
            try:
                t.expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)
                c.update_table(t, ["expires"])
                return
            except Exception as e:             # noqa: BLE001
                last = e
        raise last


def _exists(c, table: str) -> bool:
    from google.api_core.exceptions import NotFound
    try:
        c.get_table(table)
        return True
    except NotFound:
        return False


def _days_in(c, table: str) -> set:
    if not _exists(c, table):
        return set()
    return {r[0] for r in c.query(f"SELECT DISTINCT snapshot_date FROM `{table}`").result()}


def write_current(c, tables: dict):
    for name, df in tables.items():
        if df is not None and df.shape[1] > 0:
            _load(c, f"{_ds(c)}.{name}", df, "WRITE_TRUNCATE")


def append_history(c, day: str, snaps: dict):
    for name, df in snaps.items():
        if name not in HISTORY or df is None or df.empty:
            continue
        table = f"{_ds(c)}.history_{name}"
        if day in _days_in(c, table):
            continue
        _load(c, table, df.assign(snapshot_date=day), "WRITE_APPEND", all_text=True)


def append_signals(c, sig: pd.DataFrame):
    if sig is None or sig.empty:
        return
    table = f"{_ds(c)}.signal_log"
    seen = set()
    if _exists(c, table):
        cols = ", ".join(SIGNAL_KEY)
        seen = {tuple(r) for r in c.query(f"SELECT DISTINCT {cols} FROM `{table}`").result()}
    t = as_text(sig)
    new = t[[tuple(k) not in seen for k in t[SIGNAL_KEY].itertuples(index=False, name=None)]]
    if not new.empty:
        _load(c, table, new, "WRITE_APPEND", all_text=True)
    else:
        _renew(c, table)


def write_run(today: str, joined: dict, report, recon, run_info, metrics, sig, human: dict):
    """Called by engine.run after the Sheet write, only when there is no BLOCK."""
    c = client()
    tables = dict(joined, dq_report=report, reconciliation=recon, run_info=run_info, run_metrics=metrics)
    write_current(c, {n: tables.get(n) for n in sheets.MACHINE_TABS})
    write_current(c, {n: df for n, df in human.items() if df is not None and not df.empty})
    # full tables from today on (past days only have the narrow snapshot columns)
    append_history(c, today, {n: joined.get(n) for n in HISTORY})
    append_signals(c, sig)


# ---- backfill from the Mac: past snapshots + the current Sheet ----

def backfill(snap_dir: Path):
    c = client()
    days = sorted({f.name.rsplit("_", 1)[-1][:10] for f in snap_dir.glob("*_20??-??-??.csv.gz")})
    for day in days:
        snaps = {n: pd.read_csv(snap_dir / f"{n}_{day}.csv.gz", dtype=str).fillna("")
                 for n in HISTORY if (snap_dir / f"{n}_{day}.csv.gz").exists()}
        append_history(c, day, snaps)
        print("history", day, {n: len(d) for n, d in snaps.items()})
    sh = sheets.open_sheet()
    names = sheets.MACHINE_TABS + list(sheets.HUMAN_TABS)
    for name in names:
        recs = sh.worksheet(name).get_all_values()
        if not recs:
            continue
        df = pd.DataFrame(recs[1:], columns=recs[0])
        df = df.loc[:, [h != "" for h in recs[0]]]
        if df.shape[1] == 0:                   # tab with no header (for example recall, off by default)
            print("skip", name, "(no columns)")
            continue
        _load(c, f"{_ds(c)}.{name}", df, "WRITE_TRUNCATE", all_text=True)
        print("current", name, len(df))
    recs = sh.worksheet(sheets.SIGNAL_TAB).get_all_values()
    if len(recs) > 1:
        append_signals(c, pd.DataFrame(recs[1:], columns=recs[0]))
    print("signal_log", max(len(recs) - 1, 0))


if __name__ == "__main__":
    if sys.argv[1:] == ["backfill"]:
        backfill(Path(__file__).resolve().parent.parent / "data" / "snapshots")
    else:
        raise SystemExit("usage: python -m engine.bq backfill")
