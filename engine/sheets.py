"""Write the joined layer to Google Sheets (the team layer and the Looker Studio source).
Machine tabs are replaced each run. Human tabs (verification_log, ashp_manual)
are never overwritten. signal_log is append-only."""
import json
import os
import re

import pandas as pd

MACHINE_TABS = ["molecule_summary", "package", "product", "application", "shortage_fda", "label_facts",
                "run_info", "run_metrics", "dq_report", "reconciliation", "recall", "radar_mentions", "precedents", "ingredient_key_review",
                "ai_insights", "radar_geo", "context_drug", "decision_lines", "decision_result"]
HUMAN_TABS = {
    "company_map": ["clean_name", "canonical_name", "suggested_by", "status", "approved_by", "approved_on", "note"],
    # Owner decision Dec 9: ASHP is entered by hand only (no API, no scraping, no copied text).
    "ashp_manual": ["drug", "presentation", "supplier", "availability_status", "ashp_page_url", "ashp_update_date",
                    "date_checked", "notes_own_words", "package_ndc"],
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
    import gspread
    try:
        return sh.worksheet(name)
    except gspread.exceptions.WorksheetNotFound:       # create only a tab that is really missing
        return sh.add_worksheet(title=name, rows=rows, cols=cols)


_NUM = re.compile(r"^[+-]?\d+(\.\d+)?$")


def _safe(v: str) -> str:
    """Text that starts with = + - @ is stored as text (leading apostrophe), never run as a formula.
    Numbers such as -1 stay numbers."""
    return "'" + v if v[:1] in "=+-@" and not _NUM.match(v) else v


def _values(df: pd.DataFrame):
    df = df.copy().fillna("")
    return [list(map(str, df.columns))] + [[_safe(v) for v in row] for row in df.astype(str).values.tolist()]


def ensure_human_tabs(sh):
    for name, header in HUMAN_TABS.items():
        ws = _tab(sh, name)
        current = ws.row_values(1)
        if not current:
            ws.update([header], "A1")
        elif current != header and len(ws.get_all_values()) <= 1:   # header only, no data rows: safe to replace
            ws.clear()
            ws.update([header], "A1")


def read_ashp(sh) -> pd.DataFrame:
    ws = _tab(sh, "ashp_manual")
    recs = ws.get_all_records()
    return pd.DataFrame(recs).astype(str) if recs else pd.DataFrame()


def read_company_map(sh) -> pd.DataFrame:
    ws = _tab(sh, "company_map")
    recs = ws.get_all_records()
    return pd.DataFrame(recs).astype(str) if recs else pd.DataFrame(columns=HUMAN_TABS["company_map"])


def read_tab(sh, name) -> pd.DataFrame:
    recs = _tab(sh, name).get_all_values()
    return pd.DataFrame(recs[1:], columns=recs[0]) if recs else pd.DataFrame()


def append_company_suggestions(sh, rows: pd.DataFrame):
    """AI suggestions are appended with status = pending. Existing rows are never changed."""
    if rows is None or rows.empty:
        return
    ws = _tab(sh, "company_map")
    ws.append_rows(_values(rows[HUMAN_TABS["company_map"]])[1:], value_input_option="RAW")


def write_tables(sh, joined: dict, run_info: pd.DataFrame, run_metrics: pd.DataFrame = None):
    tables = dict(joined, run_info=run_info, run_metrics=run_metrics)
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
    head = ws.row_values(1)
    if not head or (head == list(signals.columns)[:len(head)] and len(head) < len(signals.columns)):
        ws.update([list(signals.columns)], "A1")     # new columns are added at the end only
    if signals.empty:
        return
    # never log the same signal twice (for example when a day is run again)
    existing = ws.get_all_values()[1:]
    seen = {(r[0], r[1], r[2]) for r in existing if len(r) >= 3}
    new = signals[[(a, b, c) not in seen for a, b, c in zip(signals.signal_date, signals.signal_type, signals.entity_key)]]
    if not new.empty:
        ws.append_rows(_values(new)[1:], value_input_option="RAW")
