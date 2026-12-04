"""ADAPTED layer: map raw fields to stable column names (mappings.yaml) and apply
the fixed normalization rules. Output: one pandas DataFrame per adapted table."""
import io
import json
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from . import normalize as N

SEP = "; "


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_path(rec: dict, path: str):
    """Read 'a.b', 'a[].b' or 'a' from a JSON record. Lists become '; '-joined text."""
    if "[]." in path:
        head, tail = path.split("[].", 1)
        items = rec.get(head) or []
        vals = [get_path(i, tail) for i in items if isinstance(i, dict)]
        return SEP.join(str(v) for v in vals if v not in (None, ""))
    cur = rec
    for part in path.split("."):
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    if isinstance(cur, list):
        return SEP.join(str(v) for v in cur)
    return "" if cur is None else cur


def _openfda_records(files):
    for f in files:
        body = json.loads(Path(f).read_text(encoding="utf-8"))
        yield from body.get("results", [])


def _stamp(df, source, url, pulled_at):
    df["source"] = source
    df["source_url"] = url
    df["pulled_at"] = pulled_at
    return df


def adapt_ndc(files, mapping, src, pulled_at=None, rules=None):
    """Every FDA record is kept (decision Dec 4). Product table: one row per record
    (product_id). Package table: one row per package code, the primary key."""
    pulled_at = pulled_at or _now()
    company_rules = (rules or {}).get("company_names", {})
    prows, krows = [], []
    for rec in _openfda_records(files):
        p = {col: get_path(rec, path) for col, path in mapping["product"].items()}
        p["product_ndc_642"] = N.ndc_642(p["product_ndc"])
        p["appl_key"] = N.appl_key(p["application_number"])
        p["generic_name"] = N.clean_name(p["generic_name"])
        p["labeler_name_raw"] = p["labeler_name"]
        p["labeler_name"] = N.clean_name(p["labeler_name"])
        p["company_clean"] = N.company_clean(p["labeler_name_raw"], company_rules)
        p["dosage_form"] = N.clean_name(p["dosage_form"])
        p["substance_names"] = SEP.join(N.split_multi(p["substance_names"]))
        first_set_id = str(p.get("spl_set_id", "")).split(";")[0].strip()
        p["evidence_url"] = src.get("evidence_url_template", "").format(spl_set_id=first_set_id)
        prows.append(p)
        for pk in rec.get("packaging", []) or []:
            k = {col: get_path(pk, path) for col, path in mapping["package"].items()}
            k["package_ndc_642"] = N.ndc_642(k["package_ndc"])
            k["product_ndc_642"] = p["product_ndc_642"]
            k["product_id"] = p.get("product_id", "")
            krows.append(k)
    product = _stamp(pd.DataFrame(prows), "FDA NDC Directory (openFDA)", src["url"], pulled_at)
    package = _stamp(pd.DataFrame(krows), "FDA NDC Directory (openFDA)", src["url"], pulled_at)
    # Every record is kept. Only exact repeats of one package inside ONE record are
    # removed (seen in the source: the same package listed twice in a record's
    # packaging list). The count is shown in run_metrics.
    before = len(package)
    if not package.empty:
        package = package.drop_duplicates(["product_id", "package_ndc_642"])
    package.attrs["exact_repeats_removed"] = before - len(package)
    return {"product": product, "package": package}


def adapt_shortages_fda(files, mapping, src, pulled_at=None, rules=None):
    pulled_at = pulled_at or _now()
    cats = (rules or {}).get("shortage_categories", {})
    rows = []
    for rec in _openfda_records(files):
        s = {col: get_path(rec, path) for col, path in mapping["shortage"].items()}
        s["package_ndc_642"] = N.ndc_642(s["package_ndc"])
        first_app = str(s["application_number"]).split(";")[0]
        s["appl_key"] = N.appl_key(first_app)
        s["generic_name"] = N.clean_name(s["generic_name"])
        s["substance_names"] = SEP.join(N.split_multi(s["substance_names"]))
        # fixed categories next to the raw text (decision B)
        s["status_std"] = N.category(s.get("status"), cats.get("status", {}))
        s["availability_std"] = N.category(s.get("availability"), cats.get("availability", {}))
        rows.append(s)
    df = _stamp(pd.DataFrame(rows), "FDA Drug Shortages (openFDA)", src.get("evidence_url_template", src["url"]), pulled_at)
    return {"shortage": df}


def adapt_orange_book(files, mapping, src, pulled_at=None):
    pulled_at = pulled_at or _now()
    zf = zipfile.ZipFile(files[0])
    member = next(n for n in zf.namelist() if n.lower().endswith(src["member"].lower()))
    text = zf.read(member).decode("latin-1")
    raw = pd.read_csv(io.StringIO(text), sep=src.get("delimiter", "~"), dtype=str).fillna("")
    cols = {target: source for target, source in mapping["application"].items()}
    missing = [s for s in cols.values() if s not in raw.columns]
    if missing:
        raise ValueError(f"Orange Book columns not found: {missing}. Update config/mappings.yaml.")
    df = pd.DataFrame({t: raw[s] for t, s in cols.items()})
    df["appl_key"] = [N.appl_key(appl_type=t, appl_no=n) for t, n in zip(df["appl_type"], df["appl_no"])]
    df["ingredient"] = df["ingredient"].map(N.clean_name)
    df["evidence_url"] = [
        src.get("evidence_url_template", "").format(appl_type=t, appl_no=n) for t, n in zip(df["appl_type"], df["appl_no"])
    ]
    return {"application": _stamp(df, "FDA Orange Book", src["url"], pulled_at)}


def adapt_ashp_manual(df_manual, mapping, pulled_at=None, rules=None):
    pulled_at = pulled_at or _now()
    cats = (rules or {}).get("shortage_categories", {})
    if df_manual is None or df_manual.empty:
        return {"shortage_ashp": pd.DataFrame(columns=list(mapping["shortage"]) + ["package_ndc_642", "source"])}
    df = pd.DataFrame({t: df_manual.get(s, "") for t, s in mapping["shortage"].items()})
    df["generic_name"] = df["generic_name"].map(N.clean_name)
    df["package_ndc_642"] = df["package_ndc"].map(N.ndc_642)
    df["status_std"] = df["status"].map(lambda v: N.category(v, cats.get("status", {})))
    return {"shortage_ashp": _stamp(df, "ASHP Drug Shortages (manual entry)", "https://www.ashp.org/drug-shortages", pulled_at)}


def adapt_dailymed(files, pulled_at=None):
    """Keep DailyMed packaging text next to the set ID as verification evidence."""
    pulled_at = pulled_at or _now()
    rows = []
    for f in files:
        body = json.loads(Path(f).read_text(encoding="utf-8"))
        data = body.get("data", {})
        set_id = Path(f).stem
        for prod in data.get("products", []) or []:
            for pk in prod.get("packaging", []) or []:
                rows.append({
                    "spl_set_id": set_id,
                    "package_ndc_642": N.ndc_642(pk.get("ndc", "")),
                    "dailymed_description": pk.get("package_descriptions") or pk.get("description", ""),
                })
    return {"dailymed": _stamp(pd.DataFrame(rows), "DailyMed (NLM)", "https://dailymed.nlm.nih.gov", pulled_at)}
