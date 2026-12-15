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
BANNED = re.compile(__import__("base64").b64decode("YWRpdHVzfFxiYmlwXGJ8aHVsdA==").decode(), re.I)   # names that must not reach the public page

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



def agents_registry() -> dict:
    """agents/registry.yaml for the dashboard's "Send to agent" buttons (groundwork for the agent swarm, Dec 14)."""
    import yaml
    r = yaml.safe_load((Path(__file__).resolve().parent.parent / "agents" / "registry.yaml").read_text())
    return {"provider": r["provider"]["name"], "orchestrator": r["orchestrator"], "agents": r["agents"], "task_types": r["task_types"]}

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


CHG_COLS = ["molecule", "dosage_form_group", "launch_potential", "n_holders_rx", "on_fda_list", "trend", "supply_detail", "snapshot_date"]


def changes(bq):
    """Rule (owner, Dec 14): every export carries 'since the last run': the latest day against the day before,
    from history_molecule_summary. Only days with points are compared."""
    tab = bq.get_table(f"{bq.project}.{DATASET}.history_molecule_summary")
    fields = [f for f in tab.schema if f.name in CHG_COLS]
    by_day = {}
    for r in bq.list_rows(tab, selected_fields=fields):
        d = {k: _text(v) for k, v in r.items()}
        if d.get("launch_potential") != "":
            by_day.setdefault(d["snapshot_date"], {})[(d["molecule"], d["dosage_form_group"])] = d
    days = sorted(by_day)
    if len(days) < 2:
        return {"day": days[-1] if days else "", "prev": "", "items": []}
    a, b = by_day[days[-1]], by_day[days[-2]]
    n = lambda v: int(float(v)) if re.fullmatch(r"-?\d+(\.\d+)?", str(v or "")) else 0
    yes = lambda v: str(v).upper() == "TRUE"
    items = []
    add = lambda kind, k, text: items.append({"kind": kind, "molecule": k[0], "form": k[1], "text": text})
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        if x and not y:
            add("new group", k, "new drug group"); continue
        if y and not x:
            add("group gone", k, "no longer in the data"); continue
        if yes(x["on_fda_list"]) and not yes(y["on_fda_list"]):
            add("new shortage", k, "added to the FDA shortage list")
        if yes(y["on_fda_list"]) and not yes(x["on_fda_list"]):
            add("shortage ended", k, "off the FDA shortage list")
        if n(x["n_holders_rx"]) > n(y["n_holders_rx"]):
            add("new rival", k, f"RX holders {n(y['n_holders_rx'])} to {n(x['n_holders_rx'])}")
        if n(x["n_holders_rx"]) < n(y["n_holders_rx"]):
            add("rival left", k, f"RX holders {n(y['n_holders_rx'])} to {n(x['n_holders_rx'])}")
        if "discontinuing:" in x.get("supply_detail", "") and "discontinuing:" not in y.get("supply_detail", ""):
            add("company leaving", k, "a company started to discontinue")
        if n(x["launch_potential"]) != n(y["launch_potential"]):
            add("points up" if n(x["launch_potential"]) > n(y["launch_potential"]) else "points down", k,
                f"{n(y['launch_potential'])} to {n(x['launch_potential'])} points")
    return {"day": days[-1], "prev": days[-2], "items": items}


def pack(recs, cols):
    cols = [c for c in cols if recs and c in recs[0]] if recs else cols
    return {"cols": cols, "rows": [[r.get(c, "") for c in cols] for r in recs]}


def main():
    # in GitHub (analyst.yml) the key comes from the secret; on the Mac from the file outside the repo
    info = json.loads(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON") or KEY.read_text())
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/bigquery.readonly"])
    sh = bigquery.Client(project=info["project_id"], credentials=creds)
    groups, pkgs, short = rows(sh, "molecule_summary"), rows(sh, "package"), rows(sh, "shortage_fda")
    prec, sig = rows(sh, "precedents"), rows(sh, "signal_log")
    dq, info_rows, metrics = rows(sh, "dq_report"), rows(sh, "run_info"), rows(sh, "run_metrics")
    ins, geo, mentions = rows_or_empty(sh, "ai_insights"), rows_or_empty(sh, "radar_geo"), rows_or_empty(sh, "radar_mentions")
    ins.sort(key=lambda r: float(r.get("rank") or 0))
    ctx = rows_or_empty(sh, "context_drug")         # claims, ethics, environment (context sources)
    linked = {}
    for m in mentions:
        linked.setdefault(m.get("story_id"), set()).add(m.get("molecule", ""))
    for g in geo:
        g["drug_groups"] = "; ".join(sorted(x for x in linked.get(g["story_id"], ()) if x))
    # the AI text goes on a public page: drop a row with a banned name instead of stopping the export
    ins = [r for r in ins if not BANNED.search(json.dumps(r))]
    # owner rule (Dec 14): drug names in plain case on the dashboard
    vocab = {w for g in groups for w in re.findall(r"[A-Z][A-Z\-]{3,}", g.get("molecule", "").upper())}
    fix = lambda t: re.sub(r"\b[A-Z][A-Z\-]{3,}\b", lambda m: m.group(0).capitalize() if m.group(0) in vocab else m.group(0), t or "")
    for r in ins:
        for k in ("headline", "detail", "so_what"):
            r[k] = fix(r.get(k))
    # owner rules (Dec 14), also checked here so an older AI table follows them: an insight must not repeat a
    # total the dashboard shows (unless its headline names a drug), and so_what must not be general advice
    T = lambda g: str(g.get("on_fda_list")).upper() == "TRUE"
    num = lambda v: int(float(v)) if re.fullmatch(r"-?\d+(\.\d+)?", str(v or "")) else 0
    real = [g for g in groups if T(g) and g.get("trend") == "opening" and 1 <= num(g.get("n_holders_rx")) <= 3]
    shown = {str(len(real)), str(sum(T(g) for g in groups)), str(sum(num(g.get("launch_potential")) >= 7 for g in groups))}
    generic = re.compile(r"\b(monitor|keep an eye|stay alert|check quality history|watch the market)\b", re.I)
    named = lambda t: any(w in (t or "").upper() for w in vocab)
    keep = []
    for r in ins:
        nums = set(re.findall(r"\d+", r.get("headline", "")))
        if (nums & shown and not named(r.get("headline"))) or generic.search(r.get("so_what", "")):
            print("export: insight left out by the owner rules:", r.get("headline"))
            continue
        keep.append(r)
    ins = keep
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
        "changes.json": changes(sh),
        "agents.json": agents_registry(),
        "context.json": pack(ctx, ["molecule", "dosage_form_group", "partb_claims_2024", "partb_benes_2024", "partb_spending_2024",
                                   "partb_claims_cagr_20_24", "partd_claims_2024", "medicaid_claims_2024", "claims_years", "paid_per_claim_2024", "paid_per_claim_2020",
                                   "aware_category", "aware_class", "eml_2025", "epa_waste_code", "epa_substance", "license_level", "license_barriers", "license_until", "context_sources"]),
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
