"""Audit: pick N random packages from the joined layer and compare every field with the
LIVE FDA sources (openFDA NDC API, a fresh Orange Book download, DailyMed packaging API).
The comparison uses its own simple normalization (upper case, single spaces), not the
engine's code, so it checks the engine instead of repeating it.

  python scripts/audit_sample.py --data-dir data --n 10 --seed 8
Writes data/audit/audit_<date>.csv (one row per field) and prints a summary.
"""
import argparse
import io
import re
import sys
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd
import requests

UA = {"User-Agent": "generic-injectables-intel/1.0"}
OB_URL = "https://www.fda.gov/media/76860/download"


def norm(v) -> str:
    if isinstance(v, list):
        v = "; ".join(str(x) for x in v)
    return re.sub(r"\s+", " ", str(v or "")).strip().upper()


def pad642(code: str) -> str:
    parts = code.split("-")
    return "-".join(p.zfill(w) for p, w in zip(parts, (6, 4, 2)))


def outer(desc: str):
    """(count, container) of the outer pack: '25 VIAL in 1 TRAY (..)' -> ('25', 'TRAY')."""
    first = (desc or "").split(" / ")[0]           # outer level only
    m = re.match(r"\s*([\d.]+)\s*(?:[A-Z ,\-]*?)\s*in\s+1\s+([A-Z][A-Z ,\-]*?)\s*(?:\(|$)", first, re.I)
    return (m.group(1), m.group(2).strip().upper()) if m else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, default=Path("data"))
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--seed", type=int, default=8)
    a = ap.parse_args(argv)
    pv = pd.read_csv(a.data_dir / "joined" / "package.csv", dtype=str).fillna("")
    sample = pv.sample(a.n, random_state=a.seed)

    z = zipfile.ZipFile(io.BytesIO(requests.get(OB_URL, headers=UA, timeout=120).content))
    ob = pd.read_csv(io.StringIO(z.read("products.txt").decode("latin-1")), sep="~", dtype=str).fillna("")
    ob["key"] = ob.Appl_Type + ob.Appl_No.str.zfill(6)

    rows = []
    for _, r in sample.iterrows():
        def add(source, field, ours, live):
            rows.append({"package_ndc": r.package_ndc, "generic_name": r.generic_name, "source": source, "field": field,
                         "ours": ours, "live": live, "match": norm(ours) == norm(live)})

        res = requests.get("https://api.fda.gov/drug/ndc.json", headers=UA, timeout=60,
                           params={"search": f'packaging.package_ndc:"{r.package_ndc}"', "limit": 5}).json().get("results", [])
        rec = next((x for x in res if x.get("product_id") == r.product_id), res[0] if res else None)
        if rec is None:
            add("NDC (openFDA)", "record found", "yes", "no")
            continue
        pk = next((p for p in rec.get("packaging", []) if p.get("package_ndc") == r.package_ndc), {})
        add("NDC (openFDA)", "product_id", r.product_id, rec.get("product_id"))
        add("NDC (openFDA)", "package_ndc", r.package_ndc, pk.get("package_ndc"))
        add("NDC (openFDA)", "package_ndc_642 (padded)", r.package_ndc_642, pad642(pk.get("package_ndc", "")))
        add("NDC (openFDA)", "package description", r.description, pk.get("description"))
        add("NDC (openFDA)", "package marketing_start_date", r.marketing_start_date, pk.get("marketing_start_date"))
        add("NDC (openFDA)", "product_ndc", r.product_ndc, rec.get("product_ndc"))
        add("NDC (openFDA)", "generic_name", r.generic_name, rec.get("generic_name"))
        add("NDC (openFDA)", "brand_name", r.brand_name, rec.get("brand_name"))
        add("NDC (openFDA)", "labeler_name", r.labeler_name, rec.get("labeler_name"))
        add("NDC (openFDA)", "dosage_form", r.dosage_form, rec.get("dosage_form"))
        add("NDC (openFDA)", "route", r.route, rec.get("route"))
        add("NDC (openFDA)", "marketing_category", r.marketing_category, rec.get("marketing_category"))
        add("NDC (openFDA)", "application_number", r.appl_key, re.sub(r"^ANDA", "A", rec.get("application_number", "")))
        add("NDC (openFDA)", "substance_names", r.substance_names, [i.get("name") for i in rec.get("active_ingredients", [])])
        add("NDC (openFDA)", "strengths", r.strengths, [i.get("strength") for i in rec.get("active_ingredients", [])])
        add("NDC (openFDA)", "spl_set_id", r.spl_set_id, rec.get("openfda", {}).get("spl_set_id", []))

        hold = ob[ob.key == r.appl_key].Applicant_Full_Name
        add("Orange Book (fresh download)", "application holder", r.application_holder, hold.iloc[0] if len(hold) else "(not in Orange Book)")

        set_id = r.spl_set_id.split(";")[0].strip()
        dm = requests.get(f"https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/{set_id}/packaging.json",
                          headers=UA, timeout=60)
        dm_pk = {}
        if dm.status_code == 200:
            for prod in dm.json().get("data", {}).get("products", []):
                for p in prod.get("packaging", []):
                    dm_pk[p.get("ndc")] = " / ".join(p.get("package_descriptions", []))
        add("DailyMed (packaging API)", "package code on label", "yes", "yes" if r.package_ndc in dm_pk else "no")
        ours_o = outer(r.description)
        live_o = outer(dm_pk.get(r.package_ndc, ""))
        add("DailyMed (packaging API)", "outer pack (count, container)", str(ours_o), str(live_o))

    out = pd.DataFrame(rows)
    d = a.data_dir / "audit"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"audit_{date.today().isoformat()}.csv"
    out.to_csv(f, index=False)
    summ = out.groupby(["package_ndc", "generic_name"]).agg(
        fields=("match", "size"), matched=("match", "sum"),
        mismatched=("field", lambda s: ", ".join(s[~out.loc[s.index, "match"]]))).reset_index()
    print(summ.to_string(index=False))
    print(f"\nTOTAL {int(out.match.sum())} of {len(out)} fields match. Detail: {f}")
    return out


if __name__ == "__main__":
    sys.exit(0 if main() is not None else 1)
