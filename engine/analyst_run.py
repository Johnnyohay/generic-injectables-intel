"""The AI analyst as its own run (owner decision Dec 14): it starts after the daily data run and
never delays or stops it. It reads the data run's tables from BigQuery, reads today's radar stories,
then writes radar_geo and ai_insights to BigQuery.

  python -m engine.analyst_run              # needs BQ_DATASET + GOOGLE_SERVICE_ACCOUNT_JSON, and the model
"""
import json
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

from . import analyst, bq, radar
from .config import DATA_DIR, enabled_sources, load

READ = ["molecule_summary", "shortage_fda", "radar_mentions"]
OPTIONAL = ["context_drug"]          # license levels (Dec 14); missing on the first run


def read_tables(c) -> dict:
    """Current tables of the data run, as text (rows only, so no extra BigQuery packages are needed)."""
    out = {}
    for t in READ:
        rows = c.query(f"SELECT * FROM `{bq._ds(c)}.{t}`").result()
        out[t] = pd.DataFrame([{k: "" if v is None else str(v) for k, v in r.items()} for r in rows])
    for t in OPTIONAL:
        try:
            rows = c.query(f"SELECT molecule, dosage_form_group, license_level, license_barriers FROM `{bq._ds(c)}.{t}`").result()
            out[t] = pd.DataFrame([{k: "" if v is None else str(v) for k, v in r.items()} for r in rows])
        except Exception as e:  # noqa: BLE001
            print(f"{t} not read: {type(e).__name__}")
    return out


def stories(cfg) -> list:
    src = next((v for v in enabled_sources(cfg).values() if v["kind"] == "radar_json"), None)
    if not src:
        return []
    with tempfile.TemporaryDirectory() as d:
        return radar.load(radar.fetch(src, Path(d)))


def main(today: str = None):
    cfg = load()
    today = today or date.today().isoformat()
    if not analyst.enabled(cfg):
        print("AI analyst: not enabled or the model is not ready; nothing to do")
        return 0
    c = bq.client()
    joined = read_tables(c)
    m = analyst.run_step(cfg, joined, stories(cfg), DATA_DIR / "snapshots", today)
    print(json.dumps(m))
    # an empty result (the model failed) keeps the last good table instead of blanking it
    out = {k: joined[k] for k in ("radar_geo", "ai_insights") if k in joined and not joined[k].empty}
    # step 7 of the decision engine: the AI writes the reason for the rule's choice (checked: no new numbers)
    try:
        dr = pd.DataFrame([{k: "" if v is None else str(v) for k, v in r.items()} for r in c.query(f"SELECT * FROM `{bq._ds(c)}.decision_result`").result()])
        dl = c.query(f"SELECT * FROM `{bq._ds(c)}.decision_lines` WHERE rank = 1").result()
        top = next(({k: "" if v is None else str(v) for k, v in r.items()} for r in dl), None)
        if len(dr) and top and dr.iloc[0].get("top_line"):
            dr.loc[0, "reason_ai"] = analyst.write_reason(cfg, dr.iloc[0].to_dict(), top)
            out["decision_result"] = dr
    except Exception as e:  # noqa: BLE001  no decision table yet
        print(f"decision reason skipped: {type(e).__name__}")
    bq.write_current(c, out)
    bq.append_history(c, today, {"ai_insights": out.get("ai_insights")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
