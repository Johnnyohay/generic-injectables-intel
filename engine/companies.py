"""Company names (decision D, Dec 4).
Step 1: fixed cleaning rules (normalize.company_clean), applied in the adapted layer.
Step 2: the company_map table. A person approves each row. Only approved rows change a name.
AI may suggest rows (off by default); suggestions always start with approved = FALSE."""
import json
import os

import pandas as pd
import requests

COLUMNS = ["clean_name", "canonical_name", "suggested_by", "approved", "approved_by", "approved_on", "note"]


def _is_true(v) -> bool:
    return str(v).strip().upper() in ("TRUE", "YES", "Y", "1")


def approved_map(company_map: pd.DataFrame) -> dict:
    if company_map is None or company_map.empty:
        return {}
    m = company_map[company_map["approved"].map(_is_true)]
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
    """AI suggestions (cfg rules.ai.company_suggestions). Returns rows with approved = FALSE."""
    ai = cfg["rules"].get("ai", {})
    key = os.environ.get(ai.get("api_key_env", "ANTHROPIC_API_KEY"))
    rows = []
    if not ai.get("company_suggestions") or not key:
        return pd.DataFrame(columns=COLUMNS)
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
            text = r.json()["content"][0]["text"]
            data = json.loads(text[text.find("{"): text.rfind("}") + 1])
            for m in data.get("matches", []):
                if m.get("clean_name") in g and m.get("clean_name") not in known and m.get("canonical_name"):
                    rows.append({"clean_name": m["clean_name"], "canonical_name": m["canonical_name"],
                                 "suggested_by": "ai:" + ai["model"], "approved": "FALSE", "approved_by": "",
                                 "approved_on": "", "note": m.get("reason", "")})
        except Exception:
            continue  # no suggestion; a person can still add the row by hand
    return pd.DataFrame(rows, columns=COLUMNS)
