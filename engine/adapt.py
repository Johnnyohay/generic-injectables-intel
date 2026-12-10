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


def in_scope(rec: dict, src: dict, title: str = "") -> tuple:
    """Scope rule F2 + decisions M and Dec 4. Returns (keep, reason); reason is '' when kept.
    title = DailyMed label title, used only when the dosage form does not contain INJECT."""
    form = str(rec.get("dosage_form") or "").upper()
    routes = {str(r).upper() for r in (rec.get("route") or [])}
    by_route = bool(routes & {r.upper() for r in src.get("routes_any") or []})
    by_form = any(w.upper() in form for w in src.get("dosage_form_any") or [])
    if not (by_route or by_form) and (src.get("routes_any") or src.get("dosage_form_any")):
        return False, "out_of_scope_route_and_form"
    only = {r.upper() for r in src.get("drop_if_only_routes") or []}
    if routes and routes <= only:
        return False, "only_route_irrigation_or_extracorporeal"
    never = src.get("drop_dosage_form_containing") or []
    if N.has_word(form, never):
        return False, "never_injected_dosage_form"
    check = src.get("label_title_check_when_form_lacks")
    if check and check.upper() not in form and N.has_word(title, never):
        return False, "never_injected_label_title"
    return True, ""


def needs_title(rec: dict, src: dict, groups_cfg: dict) -> bool:
    """True when the label title is needed: bare dosage forms to resolve, or a dosage
    form that does not contain INJECT (never-injected check)."""
    form = N.clean_name(rec.get("dosage_form") or "")
    check = src.get("label_title_check_when_form_lacks")
    return form in (groups_cfg.get("resolve_from_label_title") or {}) or bool(check and check.upper() not in form)


def label_set_id(rec: dict) -> str:
    ids = (rec.get("openfda") or {}).get("spl_set_id") or []
    return str(ids[0]).strip() if ids else ""


def adapt_ndc(files, mapping, src, pulled_at=None, rules=None, groups=None, titles=None):
    """Every in-scope FDA record is kept (decision Dec 4). Product table: one row per
    record (product_id). Package table: one row per package code, the primary key.
    Returns also an audit dict with the count of every row removed, by reason (G5)."""
    pulled_at = pulled_at or _now()
    company_rules = (rules or {}).get("company_names", {})
    groups, titles = groups or {}, titles or {}
    prows, krows = [], []
    audit = {"raw_records": 0, "raw_packages": 0, "excluded_records": {}, "excluded_packages": {},
             "excluded_list": [], "exact_repeats_removed": 0}
    for rec in _openfda_records(files):
        pk_list = rec.get("packaging", []) or []
        audit["raw_records"] += 1
        audit["raw_packages"] += len(pk_list)
        title = titles.get(label_set_id(rec), "")
        keep, reason = in_scope(rec, src, title)
        if not keep:
            audit["excluded_records"][reason] = audit["excluded_records"].get(reason, 0) + 1
            audit["excluded_packages"][reason] = audit["excluded_packages"].get(reason, 0) + len(pk_list)
            if reason != "out_of_scope_route_and_form":
                audit["excluded_list"].append({
                    "reason": reason, "product_ndc": rec.get("product_ndc", ""), "generic_name": rec.get("generic_name", ""),
                    "dosage_form": rec.get("dosage_form", ""), "route": "; ".join(rec.get("route") or []),
                    "labeler_name": rec.get("labeler_name", ""), "application_number": rec.get("application_number", ""),
                    "label_title": title})
            continue
        p = {col: get_path(rec, path) for col, path in mapping["product"].items()}
        p["product_ndc_642"] = N.ndc_642(p["product_ndc"])
        p["appl_key"] = N.appl_key(p["application_number"])
        p["generic_name"] = N.clean_name(p["generic_name"])
        p["labeler_name_raw"] = p["labeler_name"]
        p["labeler_name"] = N.clean_name(p["labeler_name"])
        p["company_clean"] = N.company_clean(p["labeler_name_raw"], company_rules)
        p["dosage_form"] = N.clean_name(p["dosage_form"])
        p["dosage_form_group"], p["dosage_form_group_how"] = N.form_group(p["dosage_form"], title, groups)
        p["label_title"] = title
        p["substance_names"] = SEP.join(N.split_multi(p["substance_names"]))
        first_set_id = str(p.get("spl_set_id", "")).split(";")[0].strip()
        p["evidence_url"] = src.get("evidence_url_template", "").format(spl_set_id=first_set_id)
        prows.append(p)
        for pk in pk_list:
            k = {col: get_path(pk, path) for col, path in mapping["package"].items()}
            k["package_ndc_642"] = N.ndc_642(k["package_ndc"])
            k["product_ndc_642"] = p["product_ndc_642"]
            k["product_id"] = p.get("product_id", "")
            krows.append(k)
    product = _stamp(pd.DataFrame(prows), "FDA NDC Directory (openFDA)", src["url"], pulled_at)
    package = _stamp(pd.DataFrame(krows), "FDA NDC Directory (openFDA)", src["url"], pulled_at)
    # Only exact repeats of one package inside ONE record are removed (seen in the source:
    # Northstar furosemide lists the same package twice in one record).
    before = len(package)
    if not package.empty:
        package = package.drop_duplicates(["product_id", "package_ndc_642"])
    audit["exact_repeats_removed"] = before - len(package)
    return {"product": product, "package": package, "_ndc_audit": audit}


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
    df["availability_std"] = df["status"].map(lambda v: N.category(v, cats.get("availability", {})))   # blank -> unknown
    return {"shortage_ashp": _stamp(df, "ASHP Drug Shortages (manual entry)", "https://www.ashp.org/drug-shortages", pulled_at)}


def dailymed_text(pk: dict) -> str:
    """DailyMed gives package text as a list, one item per level. Store it as one text,
    outer level first, joined with ' / ' like the NDC description (decision O)."""
    v = pk.get("package_descriptions")
    if isinstance(v, list):
        return " / ".join(str(x).strip() for x in v if str(x).strip())
    return str(v or pk.get("description") or "")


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
                    "dailymed_description": dailymed_text(pk),
                })
    return {"dailymed": _stamp(pd.DataFrame(rows), "DailyMed (NLM)", "https://dailymed.nlm.nih.gov", pulled_at)}


def _zip_table(files, member, sep):
    zf = zipfile.ZipFile(files[0])
    name = next(n for n in zf.namelist() if n.lower().endswith(member.lower()))
    return pd.read_csv(io.BytesIO(zf.read(name)), sep=sep, dtype=str, encoding="latin-1").fillna("")


def adapt_drugs_at_fda(files, mapping, src, pulled_at=None):
    """One row per application: original approval date (ORIG submission, status AP) and sponsor."""
    pulled_at = pulled_at or _now()
    sep = src.get("delimiter", "\t").encode().decode("unicode_escape")
    sub = _zip_table(files, "Submissions.txt", sep)
    app = _zip_table(files, "Applications.txt", sep)
    ms, ma = mapping["submission"], mapping["application"]
    missing = [c for c in ms.values() if c not in sub.columns] + [c for c in ma.values() if c not in app.columns]
    if missing:
        raise ValueError(f"Drugs@FDA columns not found: {missing}. Update config/mappings.yaml.")
    sub = pd.DataFrame({t: sub[c] for t, c in ms.items()})
    app = pd.DataFrame({t: app[c] for t, c in ma.items()})
    orig = sub[(sub.submission_type == "ORIG") & (sub.submission_status == "AP")].copy()
    orig["approval_date"] = orig.status_date.str[:10]
    orig = orig.sort_values("approval_date").drop_duplicates("appl_no")
    df = app.merge(orig[["appl_no", "approval_date"]], on="appl_no", how="left").fillna({"approval_date": ""})
    letter = {"ANDA": "A", "NDA": "N", "BLA": "B"}
    df["appl_key"] = [letter.get(t, "") + n.zfill(6) if letter.get(t) else "" for t, n in zip(df.appl_type, df.appl_no)]
    df["evidence_url"] = [src.get("evidence_url_template", "").format(appl_no=n) for n in df.appl_no]
    out = _stamp(df, "Drugs@FDA", src["url"], pulled_at)
    out.attrs["raw_rows"] = len(app)
    return {"approval": out}


def adapt_recalls(files, mapping, src, pulled_at=None):
    """openFDA recall reports, one row per recall. Linked later by ANDA number or product code."""
    pulled_at = pulled_at or _now()
    rows = []
    for rec in _openfda_records(files):
        r = {col: get_path(rec, path) for col, path in mapping["recall"].items()}
        r["appl_keys"] = SEP.join(k for k in (N.appl_key(a) for a in str(r["application_number"]).split(SEP)) if k)
        r["product_ndc_642s"] = SEP.join(k for k in (N.ndc_642(a) for a in str(r["product_ndc"]).split(SEP)) if k)
        rows.append(r)
    return {"recall": _stamp(pd.DataFrame(rows), "FDA recalls (openFDA enforcement)", src.get("evidence_url_template", src["url"]), pulled_at)}
