"""Company names (decision D, Dec 4).
Step 1: fixed cleaning rules (normalize.company_clean), applied in the adapted layer.
Step 2: the company_map table. A person approves each row. Only rows with status
"approved" change a name. AI suggestions are made ONCE, on request, not in the daily run:

  python -m engine.companies suggest            # local: data/joined/product.csv -> data/company_map.csv
  python -m engine.companies suggest --sheet    # writes suggestions to the company_map tab

Every suggestion starts with status = pending. A person sets approved or rejected."""
import argparse
import json
import os

import pandas as pd
import requests

from pathlib import Path

COLUMNS = ["clean_name", "canonical_name", "suggested_by", "status", "approved_by", "approved_on", "note"]
STATUSES = ("pending", "approved", "rejected")


def approved_map(company_map: pd.DataFrame) -> dict:
    if company_map is None or company_map.empty or "status" not in company_map:
        return {}
    m = company_map[company_map["status"].astype(str).str.strip().str.lower() == "approved"]
    return {str(a).strip(): str(b).strip() for a, b in zip(m.clean_name, m.canonical_name) if str(b).strip()}


def apply(df: pd.DataFrame, company_map: pd.DataFrame, src_col="company_clean", out_col="company") -> pd.DataFrame:
    mp = approved_map(company_map)
    return df.assign(**{out_col: df[src_col].fillna("").map(lambda x: mp.get(x, x))})


def candidate_groups(names) -> list:
    """Cheap blocking: cleaned names that share their first word. These are the only
    groups sent to the AI step, so the AI never sees the full list."""
    by_first = {}
    for n in sorted(set(x for x in names if x)):
        by_first.setdefault(n.split(" ")[0], []).append(n)
    return [g for g in by_first.values() if len(g) > 1]


PROMPT = (
    "These are cleaned company names from the FDA NDC Directory. Which of them are the same "
    "company (same legal group selling in the US)? Use only general knowledge you are confident "
    "about. Return JSON: {\"matches\": [{\"clean_name\": ..., \"canonical_name\": ..., \"reason\": ...}]}. "
    "Only include names that should change. If unsure, leave the name out. Names: "
)


def suggest(groups, cfg, known: set) -> pd.DataFrame:
    """AI suggestions. Returns rows with status = pending. Needs ANTHROPIC_API_KEY."""
    ai = cfg["rules"].get("ai", {})
    key = os.environ.get(ai.get("api_key_env", "ANTHROPIC_API_KEY"))
    rows = []
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY is not set.")
    for g in groups:
        if all(n in known for n in g):
            continue
        try:
            r = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": ai["model"], "max_tokens": 800,
                      "messages": [{"role": "user", "content": PROMPT + json.dumps(g)}]},
                timeout=60,
            )
            body = r.json()
            if body.get("stop_reason") == "refusal":
                continue
            # the reply can start with a thinking block: take the first text block
            text = next(b["text"] for b in body.get("content", []) if b.get("type") == "text")
            data = json.loads(text[text.find("{"): text.rfind("}") + 1])
            for m in data.get("matches", []):
                if m.get("clean_name") in g and m.get("clean_name") not in known and m.get("canonical_name"):
                    rows.append({"clean_name": m["clean_name"], "canonical_name": m["canonical_name"],
                                 "suggested_by": "ai:" + ai["model"], "status": "pending", "approved_by": "",
                                 "approved_on": "", "note": m.get("reason", "")})
        except Exception:
            continue  # no suggestion; a person can still add the row by hand
    return pd.DataFrame(rows, columns=COLUMNS)


def main(argv=None):
    from . import config
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["suggest", "estimate"])
    ap.add_argument("--sheet", action="store_true", help="read and write the company_map tab of the Google Sheet")
    ap.add_argument("--data-dir", type=Path, default=config.DATA_DIR)
    a = ap.parse_args(argv)
    cfg = config.load()
    names = pd.read_csv(a.data_dir / "joined" / "product.csv", dtype=str).fillna("").company_clean
    groups = candidate_groups(names)
    if a.action == "estimate":
        print(f"{names.nunique()} cleaned names, {len(groups)} groups, {sum(len(g) for g in groups)} names in groups")
        return groups
    if a.sheet:
        from . import sheets
        sh = sheets.open_sheet()
        sheets.ensure_human_tabs(sh)
        current = sheets.read_company_map(sh)
    else:
        f = a.data_dir / "company_map.csv"
        current = pd.read_csv(f, dtype=str).fillna("") if f.exists() else pd.DataFrame(columns=COLUMNS)
    rows = suggest(groups, cfg, set(current.clean_name))
    if a.sheet:
        sheets.append_company_suggestions(sh, rows)
    else:
        pd.concat([current, rows]).to_csv(a.data_dir / "company_map.csv", index=False)
    print(f"{len(rows)} suggestions written with status = pending")
    return rows


if __name__ == "__main__":
    main()
