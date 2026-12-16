"""Volume check -> dashboard/data/volume.json (not in the daily run; run by hand).
1. CMS ASP NDC-HCPCS crosswalk (Oct 2026): billing units in one container, for the line's own NDCs.
2. CMS Part B spending by drug (2024): billing units per claim for the line's HCPCS code.
3. CMS Medicare Physician and Other Practitioners by Provider and Service (2024, API): which provider types bill
   the code. Only totals by provider type are kept, no provider names.
Raw files stay in data/context/ (not in git). Run: python -m engine.volume_export"""
import csv
import json
import re
import statistics
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from engine import decision as E

ROOT = Path(__file__).resolve().parent.parent
CTX = ROOT / "data" / "context"
XW = CTX / "asp_ndc_hcpcs_crosswalk_2026q4.csv"
PROV_API = "https://data.cms.gov/data-api/v1/dataset/92396110-2aed-4d63-a6a2-5d6207d46a29/data"


def crosswalk():
    rows = list(csv.reader(open(XW, encoding="latin-1")))
    i = next(n for n, r in enumerate(rows) if r and r[0].strip().startswith("_20"))
    h = [x.strip() for x in rows[i]]
    out = []
    for r in rows[i + 1:]:
        if len(r) < len(h) or not r[0].strip():
            continue
        d = dict(zip(h, r))
        p = d["NDC"].strip().split("-")
        if len(p) != 3:
            continue
        out.append((d[h[0]].strip(), f"{p[0].zfill(6)}-{p[1].zfill(4)}-{p[2].zfill(2)}", d.get("BILLUNITS", ""), d.get("HCPCS dosage", "")))
    return out


def per_claim():
    u, c = defaultdict(float), defaultdict(float)
    for r in E.partb_rows(CTX / "medicare_part_b_spending_by_drug.csv"):
        u[r["HCPCS_Cd"]] += E._num(r.get("Tot_Dsg_Unts_2024")) or 0
        c[r["HCPCS_Cd"]] += E._num(r.get("Tot_Clms_2024")) or 0
    return {k: u[k] / c[k] for k in u if c[k]}


def specialties(code):
    by, off = defaultdict(float), 0
    while True:
        q = urllib.parse.urlencode({"filter[HCPCS_Cd]": code, "size": 5000, "offset": off})
        rows = json.load(urllib.request.urlopen(f"{PROV_API}?{q}", timeout=120))
        for r in rows:
            by[r.get("Rndrng_Prvdr_Type", "")] += float(r.get("Tot_Srvcs") or 0)
        if len(rows) < 5000:
            break
        off += 5000
    t = sum(by.values()) or 1
    return [[k, round(v / t * 100, 1)] for k, v in sorted(by.items(), key=lambda x: -x[1])[:5]]


def main():
    dec = json.load(open(ROOT / "dashboard" / "data" / "decision.json"))
    code = {l["line_id"]: m.group(1) for l in dec["lines"] if (m := re.search(r"HCPCS (\w+)", l.get("price_signal_source") or ""))}
    pkg = pd.read_csv(ROOT / "data" / "joined" / "package.csv", dtype=str, keep_default_na=False)
    if "ingredient_key" not in pkg:
        pkg["ingredient_key"] = ""
    p = E.product_lines(pkg)
    p["line_id"] = p["molecule"].map(lambda m: E.key(m)) + "|" + p["format"] + "|" + p["strength"]
    ndc_line = dict(zip(p["package_ndc_642"], p["line_id"]))
    xw = crosswalk()
    bu = defaultdict(list)
    for hc, ndc, units, _ in xw:
        lid = ndc_line.get(ndc)
        if lid and code.get(lid) == hc and E._num(units):
            bu[lid].append(E._num(units))
    upc = per_claim()
    with ThreadPoolExecutor(6) as ex:
        sp = dict(zip(sorted(set(code.values())), ex.map(specialties, sorted(set(code.values())))))
    out = {}
    for lid, hc in code.items():
        b = statistics.median(bu[lid]) if bu[lid] else None
        u = upc.get(hc)
        out[lid] = {"hcpcs": hc, "units_per_claim": round(u, 2) if u else None, "bill_units_container": b, "ndc_matched": len(bu[lid]),
                    "containers_per_claim": round(u / b, 2) if u and b else None, "specialties": sp.get(hc, [])}
    meta = {"crosswalk": "CMS ASP NDC-HCPCS crosswalk, Oct 2026", "partb": "CMS Part B spending by drug, 2024",
            "providers": "CMS Medicare Physician and Other Practitioners by Provider and Service, 2024 (provider-billed services; hospital facility billing and inpatient use are not in it)"}
    (ROOT / "dashboard" / "data" / "volume.json").write_text(json.dumps({"meta": meta, "lines": out}, separators=(",", ":")))
    print(len(out), "lines;", sum(1 for x in out.values() if x["bill_units_container"]), "with crosswalk units;", sum(1 for x in out.values() if x["specialties"]), "with specialties")


if __name__ == "__main__":
    main()
