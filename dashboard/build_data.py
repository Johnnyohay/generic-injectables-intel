"""Read-only export of the engine's BigQuery tables (dataset intel) into compact JSON for the public dashboard.

Reads BigQuery with the service account key that stays outside the repo, with the read-only BigQuery
scope. Writes nothing to BigQuery or the Sheet.
Run: <repo>/.venv/bin/python build_data.py   (writes ./data/*.json)
"""
import json, os, re, sys
from pathlib import Path

from google.cloud import bigquery
from google.oauth2 import service_account

KEY = Path.home() / ".config/generic-injectables-intel/sa.json"
DATASET = "intel"
OUT = Path(__file__).parent / "data"
BANNED = re.compile(r"aditus|\bbip\b|hult", re.I)

GROUP_COLS = ["molecule", "dosage_form_group", "therapeutic_classes", "market_type", "brand_names", "launch_potential",
              "launch_potential_why", "n_holders_rx", "n_holders_discn", "n_packages_holder_unknown", "n_labelers",
              "n_suppliers_ashp_available", "n_packages", "fda_shortage_records", "on_fda_list", "thin_competition",
              "shortage_first_posted", "shortage_driver", "shortage_causes", "shortage_demand_records", "supply_label",
              "supply_detail", "trend", "trend_detail", "newest_appl_approval", "appls_approved_recent", "holders",
              "holder_conflict", "dea_schedule", "radar_flag", "radar_correlation", "resolution_context",
              "precedent_insight", "evidence_launch_potential", "evidence_trend", "evidence_shortage_driver",
              "evidence_supply_label", "evidence_precedent", "evidence_duration", "ingredient_family",
              "molecule_spellings", "holders_average", "dosage_forms_raw"]
PKG_COLS = ["package_ndc", "package_ndc_642", "generic_name", "strengths", "dosage_form_group", "labeler_name",
            "holder_company", "appl_key", "market", "fda_shortage_records", "description", "ingredient_key"]
SH_COLS = ["generic_name", "company_name", "package_ndc", "package_ndc_642", "status", "status_std", "availability_std",
           "initial_posting_date", "update_date", "shortage_reason", "discontinued_date", "presentation", "match_method"]
PREC_COLS = ["molecule", "dosage_form_group", "rank", "match_points", "match_on", "precedent_molecule",
             "precedent_dosage_form_group", "precedent_first_posted", "precedent_causes", "entrant", "entrant_appl_key",
             "entrant_approval", "years_to_entry", "entrant_package_codes", "entrants_since_shortage", "precedent_status_now"]
INS_COLS = ["run_date", "rank", "category", "headline", "detail", "so_what", "drug_groups", "figures", "check", "provider", "model"]
GEO_COLS = ["story_id", "story_date", "story_title", "story_url", "source_name", "story_type", "country_iso3", "country_name",
            "theme", "relevance", "why_it_matters", "drug_groups"]
SIG_COLS = ["signal_date", "signal_type", "entity_key", "molecule", "company", "evidence", "evidence_level"]


ORDER = {"signal_log": "signal_date, signal_type, entity_key", "precedents": "molecule, dosage_form_group, rank"}


def _text(v):
    """The same text the Sheet showed: TRUE/FALSE, whole numbers without .0, blanks for missing."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else repr(v)
    s = str(v)
    return {"True": "TRUE", "False": "FALSE"}.get(s, s)


def rows(bq, tab):
    """Reads the table rows directly (no query job), so the read-only scope is enough."""
    out = []
    for r in bq.list_rows(f"{bq.project}.{DATASET}.{tab}"):
        d = {k: _text(v) for k, v in r.items()}
        if any(d.values()):
            out.append(d)
    order = ORDER.get(tab)
    if order:
        keys = [k.strip() for k in order.split(",")]
        out.sort(key=lambda d: [(0, float(d[k])) if re.fullmatch(r"-?\d+(\.\d+)?", d.get(k, "")) else (1, d.get(k, "")) for k in keys])
    return out


def rows_or_empty(bq, tab):
    """Tables the AI step writes: missing until its first run with a key."""
    from google.api_core.exceptions import NotFound
    try:
        return rows(bq, tab)
    except NotFound:
        return []


def pack(recs, cols):
    cols = [c for c in cols if recs and c in recs[0]] if recs else cols
    return {"cols": cols, "rows": [[r.get(c, "") for c in cols] for r in recs]}


def main():
    info = json.loads(KEY.read_text())
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/bigquery.readonly"])
    sh = bigquery.Client(project=info["project_id"], credentials=creds)
    groups, pkgs, short = rows(sh, "molecule_summary"), rows(sh, "package"), rows(sh, "shortage_fda")
    prec, sig = rows(sh, "precedents"), rows(sh, "signal_log")
    dq, info_rows, metrics = rows(sh, "dq_report"), rows(sh, "run_info"), rows(sh, "run_metrics")
    ins, geo, mentions = rows_or_empty(sh, "ai_insights"), rows_or_empty(sh, "radar_geo"), rows_or_empty(sh, "radar_mentions")
    ins.sort(key=lambda r: float(r.get("rank") or 0))
    linked = {}
    for m in mentions:
        linked.setdefault(m.get("story_id"), set()).add(m.get("molecule", ""))
    for g in geo:
        g["drug_groups"] = "; ".join(sorted(x for x in linked.get(g["story_id"], ()) if x))
    # the AI text goes on a public page: drop a row with a banned name instead of stopping the export
    ins = [r for r in ins if not BANNED.search(json.dumps(r))]
    geo = [r for r in geo if not BANNED.search(json.dumps(r))]

    key_of = {p["package_ndc_642"]: (p.get("ingredient_key") or p.get("generic_name"), p["dosage_form_group"]) for p in pkgs}
    for s in short:
        k = key_of.get(s.get("package_ndc_642"))
        s["group_molecule"], s["group_form"] = (k if k else ("", ""))
    names = {"ndc": "NDC Directory", "shortages_fda": "FDA shortages", "orange_book": "Orange Book",
             "drugs_at_fda": "Drugs@FDA", "ndc_excluded": "NDC excluded file", "radar_hub": "Radar news"}
    dates = []
    for r in dq:
        if r["check"].startswith("source freshness: "):
            s = r["check"].split(": ", 1)[1]
            m = re.search(r"\d{4}-\d{2}-\d{2}", r.get("detail", ""))
            dates.append({"source": names.get(s, s), "date": m.group(0) if m else ""})
    met = {r["metric"]: r["value"] for r in metrics}
    meta = {
        "run_date": info_rows[0].get("run_date", "") if info_rows else "",
        "data_dates": dates,
        "dq_block": sum(r["status"] == "BLOCK" for r in dq), "dq_warn": sum(r["status"] == "WARN" for r in dq),
        "exits_12m": met.get("excluded_anda_injectable_end_last_12m_product_codes", ""),
        "exits_12m_narrow": met.get("excluded_anda_injectable_end_last_12m_product_codes_narrow_inject_filter", ""),
        "packages": met.get("packages", ""), "product_records": met.get("ndc_records_in_scope", ""),
    }
    out = {
        "groups.json": pack(groups, GROUP_COLS),
        "packages.json": pack(pkgs, PKG_COLS),
        "shortages.json": pack(short, SH_COLS + ["group_molecule", "group_form"]),
        "precedents.json": pack(prec, PREC_COLS),
        "signals.json": pack(sig, SIG_COLS),
        "insights.json": pack(ins, INS_COLS),
        "radar.json": pack(geo, GEO_COLS),
        "meta.json": meta,
    }
    OUT.mkdir(exist_ok=True)
    for name, obj in out.items():
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        if BANNED.search(text):
            sys.exit(f"stop: a banned name appears in {name}")
        if "—" in text:
            text = text.replace("—", ", ")
        (OUT / name).write_text(text)
        print(name, len(text), len(obj["rows"]) if "rows" in obj else "")


if __name__ == "__main__":
    main()
