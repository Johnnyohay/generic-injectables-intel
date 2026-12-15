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

from . import analyst, bq, decision, radar
from .config import DATA_DIR, enabled_sources, load

READ = ["molecule_summary", "shortage_fda", "radar_mentions"]
AI_TABLE = "ai_lookup"                 # Dec 15: the AI's checked name matches and shortage-text readings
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


def lookup_step(cfg, joined: dict, old: pd.DataFrame, today: str) -> pd.DataFrame:
    """Decision engine steps 2 and 3: the AI does only what the rules could not. Answers stay until the input changes;
    an answer the code check rejects is stored as checked = FALSE (not used) so it is not asked again every day."""
    old = old if old is not None and len(old) else pd.DataFrame(columns=decision.AI_COLUMNS)
    done = set(zip(old["kind"], old["source_text"]))
    mols = sorted(set(joined["molecule_summary"]["molecule"]))
    names, texts = decision.ai_jobs(mols, joined.get("shortage_fda"), cfg)
    names = [n for n in names if ("name", n) not in done]
    texts = [t for t in texts if ("presentation", t) not in done]
    model = analyst._settings(cfg).get("model", "")
    rows = []
    got = dict(analyst.match_names(cfg, names, mols)) if names else {}
    rows += [{"kind": "name", "source_text": n, "result": got.get(n, ""), "checked": str(n in got).upper(), "model": model, "run_date": today}
             for n in names]
    red = dict(analyst.extract_presentation(cfg, texts)) if texts else {}
    rows += [{"kind": "presentation", "source_text": t, "result": json.dumps(red[t]) if t in red else "", "checked": str(t in red).upper(),
              "model": model, "run_date": today} for t in texts]
    print(f"AI lookups: {sum(r['checked'] == 'TRUE' for r in rows)} kept of {len(rows)} new ({len(names)} names, {len(texts)} texts)")
    return pd.concat([old, pd.DataFrame(rows, columns=decision.AI_COLUMNS)], ignore_index=True)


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
    try:
        old = pd.DataFrame([{k: "" if v is None else str(v) for k, v in r.items()} for r in c.query(f"SELECT * FROM `{bq._ds(c)}.{AI_TABLE}`").result()])
    except Exception:  # noqa: BLE001  first run: no table yet
        old = None
    try:
        out[AI_TABLE] = lookup_step(cfg, joined, old, today)
    except Exception as e:  # noqa: BLE001  the lookups never stop the AI run
        print(f"AI lookups skipped: {type(e).__name__}: {e}")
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
