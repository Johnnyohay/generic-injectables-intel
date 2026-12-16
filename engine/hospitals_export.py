"""CMS Hospital General Information (public, free) -> dashboard/data/hospitals.json.
Raw file stays local in data/context/ (not in git). Run: python -m engine.hospitals_export"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "context" / "cms_hospital_general_info.csv"
KEEP = {"Acute Care Hospitals", "Critical Access Hospitals", "Acute Care - Veterans Administration", "Childrens",
        "Acute Care - Department of Defense", "Dedicated Cancer Care"}


def main():
    rows = [r for r in csv.DictReader(open(SRC, encoding="utf-8-sig")) if r["Hospital Type"] in KEEP]
    out = {"source": "CMS Hospital General Information", "url": "https://data.cms.gov/provider-data/dataset/xubh-q36u",
           "modified": "2026-10-26", "cols": ["name", "city", "state", "type", "er"],
           "rows": [[r["Facility Name"].title(), r["City/Town"].title(), r["State"], r["Hospital Type"], r["Emergency Services"]] for r in rows]}
    (ROOT / "dashboard" / "data" / "hospitals.json").write_text(json.dumps(out, separators=(",", ":")))
    print(len(rows), "hospitals")


if __name__ == "__main__":
    main()
