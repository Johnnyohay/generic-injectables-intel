"""One-time rebuild of the THIN_COMPETITION baseline in the signal_log tab (decision L, Dec 4).

The first baseline (2026-12-04) was keyed by the raw dosage form spelling. This script:
  1. stops if any THIN_COMPETITION row has reviewed_by or decision filled in (human work is never deleted),
  2. removes the old THIN_COMPETITION rows from signal_log (all other rows stay),
  3. appends one row per drug group that is thin today, from data/joined/molecule_summary.csv.

  python scripts/rebuild_thin_baseline.py --date 2026-12-04 [--dry-run]
Needs GOOGLE_SERVICE_ACCOUNT_JSON and SHEET_ID.
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import config, sheets, signals  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="signal_date for the baseline rows")
    ap.add_argument("--data-dir", type=Path, default=config.DATA_DIR)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    cfg = config.load()
    ms = pd.read_csv(a.data_dir / "joined" / "molecule_summary.csv", dtype=str).fillna("")
    thin = ms[ms.thin_competition.str.upper() == "TRUE"]
    thr = cfg["rules"]["signals"]["thin_competition_max_holders"]
    note = f"baseline rebuilt with dosage form groups (scope hash {config.scope_hash(cfg)})"
    new = pd.DataFrame([{"signal_date": a.date, "signal_type": "THIN_COMPETITION",
                         "entity_key": r.molecule + " | " + r.dosage_form_group, "molecule": r.molecule,
                         "company": r.holders, "evidence": f"{r.n_holders} holder(s) <= threshold {thr}; {note}",
                         "source_url": "computed from package table", "reviewed_by": "", "decision": ""}
                        for r in thin.itertuples()], columns=signals.COLUMNS)

    sh = sheets.open_sheet()
    ws = sh.worksheet(sheets.SIGNAL_TAB)
    vals = ws.get_all_values()
    header, rows = vals[0], vals[1:]
    i_type, i_rev, i_dec = header.index("signal_type"), header.index("reviewed_by"), header.index("decision")
    old = [r for r in rows if r[i_type] == "THIN_COMPETITION"]
    if any(r[i_rev].strip() or r[i_dec].strip() for r in old):
        raise SystemExit("STOP: some THIN_COMPETITION rows were reviewed by a person. Nothing changed.")
    keep = [r for r in rows if r[i_type] != "THIN_COMPETITION"]
    print(f"signal_log: {len(rows)} rows; THIN_COMPETITION before {len(old)}, after {len(new)}; other rows kept {len(keep)}")
    if a.dry_run:
        return
    ws.clear()
    ws.update([header] + keep + new.astype(str).values.tolist(), "A1", value_input_option="RAW")


if __name__ == "__main__":
    main()
