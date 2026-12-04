"""Write the joined layer to Google Sheets (the team layer and the Looker Studio source).
Machine tabs are replaced each run. Human tabs (verification_log, ashp_manual)
are never overwritten. signal_log is append-only."""
import json
import os

import pandas as pd

MACHINE_TABS = ["molecule_summary", "product", "package", "application", "shortage_fda", "label_facts", "run_info"]
HUMAN_TABS = {
    "ashp_manual": ["generic_name", "package_ndc", "company_name", "status", "ashp_url", "checked_on"],
    "verification_log": ["entity_key", "field", "value", "checked_against", "checked_by", "checked_on", "result"],
}
SIGNAL_TAB = "signal_log"


def open_sheet():
    import gspread  # imported here so tests and dry runs do not need it

    info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
    # Sheets scope only: the service account can open only Sheets shared with it, no Drive access.
    gc = gspread.service_account_from_dict(info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gc.open_by_key(os.environ["SHEET_ID"])


def _tab(sh, name, rows=100, cols=26):
    try:
        return sh.worksheet(name)
    except Exception:
        return sh.add_worksheet(title=name, rows=rows, cols=cols)


def _values(df: pd.DataFrame):
    df = df.copy().fillna("")
    return [list(map(str, df.columns))] + df.astype(str).values.tolist()


def ensure_human_tabs(sh):
    for name, header in HUMAN_TABS.items():
        ws = _tab(sh, name)
        if not ws.row_values(1):
            ws.update([header], "A1")


def read_ashp(sh) -> pd.DataFrame:
    ws = _tab(sh, "ashp_manual")
    recs = ws.get_all_records()
    return pd.DataFrame(recs).astype(str) if recs else pd.DataFrame()


def write_tables(sh, joined: dict, run_info: pd.DataFrame):
    tables = dict(joined, run_info=run_info)
    for name in MACHINE_TABS:
        df = tables.get(name)
        if df is None:
            continue
        ws = _tab(sh, name, rows=max(len(df) + 10, 100), cols=max(len(df.columns) + 2, 10))
        ws.clear()
        if not df.empty:
            ws.resize(rows=len(df) + 10, cols=len(df.columns) + 2)
            ws.update(_values(df), "A1", value_input_option="USER_ENTERED")  # numbers stay numbers for Looker Studio


def append_signals(sh, signals: pd.DataFrame):
    ws = _tab(sh, SIGNAL_TAB)
    if not ws.row_values(1):
        ws.update([list(signals.columns)], "A1")
    if not signals.empty:
        ws.append_rows(_values(signals)[1:], value_input_option="RAW")
