"""Data quality checks (guardrail G2) and row reconciliation (guardrail G5).

Every check returns one row for the dq_report table:
  run_date, check, level (BLOCK | WARN), status (PASS | WARN | BLOCK), value, threshold, detail
A BLOCK stops the run before the Google Sheet is written."""
import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd

COLUMNS = ["run_date", "check", "level", "status", "value", "threshold", "detail"]
RECON_COLUMNS = ["run_date", "source", "step", "rows_before", "rows_after", "reason", "rows_removed", "unexplained"]


def _row(day, check, level, failed, value="", threshold="", detail=""):
    return {"run_date": day, "check": check, "level": level, "status": level if failed else "PASS",
            "value": value, "threshold": threshold, "detail": detail}


def has_block(report: pd.DataFrame) -> bool:
    return not report.empty and (report.status == "BLOCK").any()


# ------------------------------------------------------------------ raw readers

def _json_records(files):
    for f in files:
        yield from json.loads(Path(f).read_text(encoding="utf-8")).get("results", [])


def _has_path(rec, path: str) -> bool:
    if "[]." in path:
        head, tail = path.split("[].", 1)
        return any(isinstance(i, dict) and _has_path(i, tail) for i in rec.get(head) or [])
    cur = rec
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


def orange_book_frame(files, src) -> pd.DataFrame:
    zf = zipfile.ZipFile(files[0])
    member = next(n for n in zf.namelist() if n.lower().endswith(src["member"].lower()))
    text = zf.read(member).decode("latin-1")
    return pd.read_csv(io.StringIO(text), sep=src.get("delimiter", "~"), dtype=str).fillna("")


def zip_member_date(files, src) -> str:
    """Date of the data file inside a zip (its own timestamp), YYYY-MM-DD, or ''."""
    if not files:
        return ""
    try:
        zf = zipfile.ZipFile(files[0])
        info = next(i for i in zf.infolist() if i.filename.lower().endswith(src["member"].lower()))
        y, m, d = info.date_time[:3]
        return date(y, m, d).isoformat()
    except Exception:
        return ""


# ------------------------------------------------------------------ BLOCK: columns

def check_columns(day, files: dict, srcs: dict, mappings: dict) -> list:
    """BLOCK if a mapped field is found in NO record of a source (the source renamed or
    dropped it). Compared with config/mappings.yaml."""
    rows = []
    for sid in ("ndc", "shortages_fda"):
        if not files.get(sid):
            continue
        recs = list(_json_records(files[sid]))
        if not recs:
            rows.append(_row(day, f"columns:{sid}", "WARN", True, 0, "", "no records to check"))
            continue
        optional = set(mappings[sid].get("_optional") or [])
        for table, fields in mappings[sid].items():
            if table.startswith("_"):
                continue
            for col, path in fields.items():
                if table == "package":
                    found = any(_has_path(p, path) for r in recs for p in r.get("packaging", []) or [])
                else:
                    found = any(_has_path(r, path) for r in recs)
                if not found and col in optional:
                    rows.append(_row(day, f"columns:{sid} (optional)", "WARN", True, col, "present in >= 1 record",
                                     f"optional field '{path}' is in none of {len(recs)} records"))
                    continue
                if not found:
                    rows.append(_row(day, f"columns:{sid}", "BLOCK", True, col, "present in >= 1 record",
                                     f"field '{path}' ({table}.{col}) is in none of {len(recs)} records"))
        if not any(r["check"] == f"columns:{sid}" for r in rows):
            rows.append(_row(day, f"columns:{sid}", "BLOCK", False, "all mapped fields found"))
    if files.get("drugs_at_fda"):
        try:
            from .adapt import _zip_table
            missing = []
            for member, key in (("Submissions.txt", "submission"), ("Applications.txt", "application")):
                cols = set(_zip_table(files["drugs_at_fda"], member, "\t").columns)
                missing += [c for c in mappings["drugs_at_fda"][key].values() if c not in cols]
            rows.append(_row(day, "columns:drugs_at_fda", "BLOCK", bool(missing), ", ".join(missing) or "all mapped fields found",
                             "", "missing: " + ", ".join(missing) if missing else ""))
        except Exception as e:
            rows.append(_row(day, "columns:drugs_at_fda", "BLOCK", True, "", "", f"cannot read: {e}"))
    if files.get("orange_book"):
        try:
            cols = set(orange_book_frame(files["orange_book"], srcs["orange_book"]).columns)
            missing = [c for c in mappings["orange_book"]["application"].values() if c not in cols]
            rows.append(_row(day, "columns:orange_book", "BLOCK", bool(missing), ", ".join(missing) or "all mapped fields found",
                             "", "missing: " + ", ".join(missing) if missing else ""))
        except Exception as e:  # unreadable file is a column failure too
            rows.append(_row(day, "columns:orange_book", "BLOCK", True, "", "", f"cannot read: {e}"))
    return rows


# ------------------------------------------------------------------ G5 reconciliation

def reconcile(day, files: dict, srcs: dict, adapted: dict, joined: dict, areas_active: bool) -> pd.DataFrame:
    """Count rows raw -> adapted -> joined for each source. Every difference needs a named
    reason; the rest is 'unexplained' and makes the run BLOCK."""
    rows = []

    def step(source, name, before, after, reasons: dict):
        removed = sum(reasons.values())
        unexplained = before - after - removed
        if not reasons:
            rows.append({"run_date": day, "source": source, "step": name, "rows_before": before, "rows_after": after,
                         "reason": "(none)", "rows_removed": 0, "unexplained": unexplained})
        for i, (reason, n) in enumerate(reasons.items()):
            rows.append({"run_date": day, "source": source, "step": name, "rows_before": before, "rows_after": after,
                         "reason": reason, "rows_removed": n, "unexplained": unexplained if i == 0 else 0})

    a = adapted.get("_ndc_audit", {})
    if files.get("ndc"):
        raw_recs = list(_json_records(files["ndc"]))   # counted again from raw, independent of the adapter
        raw_pkgs = sum(len(r.get("packaging", []) or []) for r in raw_recs)
        prod_a, prod_j = adapted["product"], joined["product"]
        step("ndc", "product records: raw -> adapted", len(raw_recs), len(prod_a), dict(a.get("excluded_records", {})))
        area_removed = int((~prod_a.product_id.isin(prod_j.product_id)).sum())
        step("ndc", "product records: adapted -> joined", len(prod_a), len(prod_j),
             {"therapeutic area filter": area_removed} if areas_active and area_removed else {})
        pkg_a, pkg_j = adapted["package"], joined["package"]
        reasons = dict(a.get("excluded_packages", {}))
        if a.get("exact_repeats_removed"):
            reasons["exact repeat of a package inside one record"] = a["exact_repeats_removed"]
        step("ndc", "packages: raw -> adapted", raw_pkgs, len(pkg_a), reasons)
        pkg_area = int((~pkg_a.product_id.isin(prod_j.product_id)).sum())
        step("ndc", "packages: adapted -> joined", len(pkg_a), len(pkg_j),
             {"therapeutic area filter": pkg_area} if areas_active and pkg_area else {})
    if files.get("shortages_fda"):
        raw_n = sum(1 for _ in _json_records(files["shortages_fda"]))
        sh_a, sh_j = adapted.get("shortage", pd.DataFrame()), joined.get("shortage_fda", pd.DataFrame())
        step("shortages_fda", "records: raw -> adapted", raw_n, len(sh_a), {})
        removed = len(sh_a) - len(sh_j)
        step("shortages_fda", "records: adapted -> joined", len(sh_a), len(sh_j),
             {"therapeutic area filter": removed} if areas_active and removed else {})
    if files.get("orange_book"):
        raw_n = len(orange_book_frame(files["orange_book"], srcs["orange_book"]))
        ob_a, ob_j = adapted.get("application", pd.DataFrame()), joined.get("application", pd.DataFrame())
        step("orange_book", "rows: raw -> adapted", raw_n, len(ob_a), {})
        not_linked = int((~ob_a.appl_key.isin(joined["product"].appl_key)).sum()) if not ob_a.empty else 0
        step("orange_book", "rows: adapted -> joined", len(ob_a), len(ob_j),
             {"application not linked to an in-scope product": not_linked} if not_linked else {})
    ap = adapted.get("approval")
    if files.get("drugs_at_fda") and ap is not None:
        step("drugs_at_fda", "applications: raw -> adapted", ap.attrs.get("raw_rows", len(ap)), len(ap), {})
    return pd.DataFrame(rows, columns=RECON_COLUMNS)


# ------------------------------------------------------------------ checks on results

def generic_injectable_match(shortage: pd.DataFrame):
    """Shortage records that are injectables under an ANDA, and how many matched our packages."""
    if shortage is None or shortage.empty:
        return 0, 0
    g = shortage[shortage.dosage_form.fillna("").str.upper().str.contains("INJ") & shortage.appl_key.fillna("").str.startswith("A")]
    return len(g), int(g.match_method.isin(["package_code", "name_form"]).sum())


def run_checks(day, cfg, srcs, counts: dict, prev_meta: dict, scope_change: bool, adapted: dict, joined: dict,
               recon: pd.DataFrame, state: dict) -> list:
    dq = cfg["rules"].get("dq", {})
    rows = []
    pv = joined["package"]

    # BLOCK: package code unique in the joined layer
    dups = pv.package_ndc_642[pv.package_ndc_642.duplicated()].unique().tolist()
    rows.append(_row(day, "package code unique (joined)", "BLOCK", bool(dups), len(dups), 0, ", ".join(dups[:10])))

    # BLOCK / WARN: record counts vs previous run
    prev_counts = (prev_meta or {}).get("counts", {})
    for k, now in counts.items():
        before = prev_counts.get(k)
        if before in (None, 0) or max(before, now) < dq.get("min_records_for_change_check", 100):
            rows.append(_row(day, f"records change: {k}", "BLOCK", False, now, "", "no comparable previous run"))
            continue
        pct = abs(now - before) / before * 100
        detail = f"{before} -> {now} ({pct:.1f}%)" + ("; scope change, BLOCK not applied" if scope_change else "")
        block = pct > dq.get("records_change_block_pct", 10) and not scope_change
        rows.append(_row(day, f"records change: {k}", "BLOCK", block, round(pct, 1), f"> {dq.get('records_change_block_pct', 10)}%", detail))
        rows.append(_row(day, f"records change: {k}", "WARN", pct > dq.get("records_change_warn_pct", 2), round(pct, 1),
                         f"> {dq.get('records_change_warn_pct', 2)}%", detail))

    # BLOCK: reconciliation
    bad = recon[recon.unexplained != 0] if not recon.empty else recon
    rows.append(_row(day, "row reconciliation", "BLOCK", not bad.empty, int(bad.unexplained.sum()) if not bad.empty else 0, 0,
                     "; ".join(f"{r.source} {r.step}: {r.unexplained}" for r in bad.itertuples())))

    # WARN: packages with a holder
    pct = pv.holder_found_in_orange_book.fillna(False).astype(bool).mean() * 100 if len(pv) else 100
    thr = dq.get("packages_with_holder_min_pct", 99)
    rows.append(_row(day, "packages with approval holder", "WARN", pct < thr, round(pct, 2), f">= {thr}%",
                     f"{int(pv.holder_found_in_orange_book.fillna(False).astype(bool).sum())} of {len(pv)}"))

    # WARN: shortage match for generic injectables
    n, m = generic_injectable_match(joined.get("shortage_fda"))
    pct = m / n * 100 if n else 100
    thr = dq.get("generic_injectable_shortage_match_min_pct", 90)
    rows.append(_row(day, "shortage match, generic injectables", "WARN", pct < thr, round(pct, 1), f">= {thr}%", f"{m} of {n}"))

    # WARN: never-injected products and route-only drops, excluded and listed
    ex = adapted.get("_ndc_audit", {}).get("excluded_list", [])
    never = [e for e in ex if e["reason"].startswith("never_injected")]
    rows.append(_row(day, "dosage form vs route (never-injected excluded)", "WARN", bool(never), len(never), 0,
                     "; ".join(f"{e['product_ndc']} {e['generic_name']} ({e['dosage_form']}, route {e['route']}, "
                               f"{e['labeler_name']}" + (f", label '{e['label_title'][:80]}'" if e['reason'].endswith('title') else "") + ")"
                               for e in never)))
    only = [e for e in ex if e["reason"] == "only_route_irrigation_or_extracorporeal"]
    rows.append(_row(day, "only route irrigation / extracorporeal (excluded)", "WARN", False, len(only), "",
                     "; ".join(f"{e['product_ndc']} {e['generic_name']} (route {e['route']}, {e['labeler_name']})" for e in only)))

    # WARN: dosage form group not settled (decision L): a person checks
    prod = joined["product"]
    if "dosage_form_group" in prod:
        u = prod[prod.dosage_form_group == "unspecified"]
        rows.append(_row(day, "dosage form group unspecified", "WARN", not u.empty, len(u), 0,
                         "; ".join(f"{r.product_ndc} {r.generic_name} ({r.dosage_form}; {r.dosage_form_group_how}"
                                   + (f"; label '{str(r.label_title)[:60]}'" if r.label_title else "") + ")"
                                   for r in u.itertuples())))

    # WARN: blank status / availability in shortage records
    sh = adapted.get("shortage", pd.DataFrame())
    if not sh.empty:
        for col in ("status", "availability"):
            blank = int((sh[col].fillna("").astype(str).str.strip() == "").sum())
            rows.append(_row(day, f"shortage records with blank {col}", "WARN", blank > 0, blank, 0, f"of {len(sh)} records"))

    # WARN: stale sources. A zip file is dated by the file inside it (decision O); an API
    # source by the day its raw content last changed.
    files = (adapted.get("_files") or {})
    for sid, src in srcs.items():
        if "expected_update_days" not in src:
            continue
        file_day = zip_member_date(files.get(sid), src) if src.get("kind") == "zip_file" else None
        if file_day:
            ref, how = file_day, f"file date inside the zip: {file_day}"
        elif sid in state:
            ref = state[sid].get("changed_on")
            how = f"raw content last changed {ref or 'unknown'} (engine history)"
        else:
            continue
        age = (date.fromisoformat(day) - date.fromisoformat(ref)).days if ref else None
        rows.append(_row(day, f"source freshness: {sid}", "WARN", age is not None and age > src["expected_update_days"],
                         "" if age is None else age, f"<= {src['expected_update_days']} days", how))

    # WARN: raw company spellings went up
    now_names = joined["product"].labeler_name_raw.nunique()
    before = (prev_meta or {}).get("companies_raw_names")
    rows.append(_row(day, "raw company spellings", "WARN", before is not None and now_names > before, now_names,
                     f"<= previous ({before})" if before is not None else "", "new spellings go to company_map review"))
    return rows
