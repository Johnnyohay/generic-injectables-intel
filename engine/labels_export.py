"""FDA label date per line -> dashboard/data/labels.json (run by hand; openFDA drug label API, no key).
For each line: the newest label effective date among the labels that list a package of the same drug and form
(package codes from dashboard/data/packages.json). Run: python -m engine.labels_export"""
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.fda.gov/drug/label.json"


def get(q):
    url = f"{API}?search={urllib.parse.quote(q)}&limit=100"
    for t in range(3):
        try:
            time.sleep(0.3)
            return json.load(urllib.request.urlopen(url, timeout=60)).get("results", [])
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            time.sleep(3 * (t + 1))
        except Exception:  # noqa: BLE001
            time.sleep(3 * (t + 1))
    return []


def main():
    pk = json.load(open(ROOT / "dashboard/data/packages.json"))
    rows = [dict(zip(pk["cols"], r)) for r in pk["rows"]]
    dec = json.load(open(ROOT / "dashboard/data/decision.json"))
    out = {}
    for mol in sorted({l["molecule"] for l in dec["lines"]}):
        labs = get(f'openfda.generic_name:"{mol.lower()}"')
        idx = {}
        for r in labs:
            for p in r.get("openfda", {}).get("package_ndc", []):
                idx.setdefault(p, []).append(r)
        for l in [x for x in dec["lines"] if x["molecule"] == mol]:
            ndcs = {r["package_ndc"] for r in rows if r["ingredient_key"] == mol and r["dosage_form_group"] == l["dosage_form_group"]}
            hits = [r for n in ndcs for r in idx.get(n, [])]
            if hits:
                b = max(hits, key=lambda r: r.get("effective_time", ""))
                d = b.get("effective_time", "")
                out[l["line_id"]] = {"date": f"{d[:4]}-{d[4:6]}-{d[6:8]}", "firm": (b["openfda"].get("manufacturer_name") or [""])[0], "set_id": b.get("set_id", "")}
        print(mol, sum(1 for k in out if k.startswith(mol + "|")))
    (ROOT / "dashboard/data/labels.json").write_text(json.dumps({"meta": {"source": "openFDA drug label API (FDA SPL labels), newest effective date among labels listing a package of the same drug and form", "date": time.strftime("%Y-%m-%d")}, "lines": out}, separators=(",", ":")))
    print(len(out), "of", len(dec["lines"]), "lines")


if __name__ == "__main__":
    main()
