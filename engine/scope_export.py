"""Write the dashboard's config files to dashboard/data/:
- scope.json from config/scope.json and the class names in config/therapeutic_classes.yaml (G7);
- notes.json from config/assumption_notes.json (rationale and source links, A2 and A5);
- competitors.json from config/competitors.json, matched to the FDA company names in dashboard/data (D4).

Not part of the daily run yet (no pipeline change before the demo). Run: python -m engine.scope_export
"""
import json
from pathlib import Path

import yaml

from engine.normalize import company_clean

ROOT = Path(__file__).resolve().parent.parent

CLASSES = ("exact product overlap", "channel overlap", "business model or manufacturing role")


def build(root: Path = ROOT) -> dict:
    sc = json.loads((root / "config" / "scope.json").read_text(encoding="utf-8"))
    names = [c["name"] for c in yaml.safe_load((root / "config" / "therapeutic_classes.yaml").read_text(encoding="utf-8"))["classes"]]
    loaded = set(sc.get("loaded_classes", []))
    return {"default": sc["default"], "routes": sc["routes"],
            "classes": [{"name": n, "loaded": n in loaded} for n in names]}


def build_notes(root: Path = ROOT) -> dict:
    return json.loads((root / "config" / "assumption_notes.json").read_text(encoding="utf-8"))


def name_matches(clean: str, stems) -> bool:
    """A cleaned FDA company name matches a stem when it equals it or starts with it and a space."""
    return any(clean == s or clean.startswith(s + " ") for s in stems)


def _unpack(t: dict) -> list:
    return [dict(zip(t["cols"], r)) for r in t["rows"]]


def build_competitors(root: Path = ROOT) -> dict:
    """Match the client peers and the research names to labelers and Orange Book holders, and classify each.
    Exact product overlap: an active generic holder of a scored line (same molecule, format and strength).
    Channel overlap: has generic injectable packages in the FDA data, but no scored line. labels_scored_drugs lists the
    scored molecules it sells as a labeler (any format or strength), for example under another company's approval.
    Business model or manufacturing role: no package in the data; the role text from the team file only."""
    cfg = json.loads((root / "config" / "competitors.json").read_text(encoding="utf-8"))
    rules = yaml.safe_load((root / "config" / "rules.yaml").read_text(encoding="utf-8"))["company_names"]
    data = root / "dashboard" / "data"
    pk = _unpack(json.loads((data / "packages.json").read_text(encoding="utf-8")))
    lines = json.loads((data / "decision.json").read_text(encoding="utf-8"))["lines"]
    mols = {l["molecule"] for l in lines}
    cl = {}
    def c(n):
        if n not in cl:
            cl[n] = company_clean(n, rules)
        return cl[n]
    out = []
    for lst in ("client_peer_list", "research_extension"):
        for x in cfg[lst]:
            st = [s.upper() for s in x["aliases"]]
            names, gen, brand, lab = set(), 0, 0, set()
            for p in pk:
                for col in ("labeler_name", "holder_company"):
                    n = p.get(col) or ""
                    if n and name_matches(c(n), st):
                        names.add(n)
                        if col == "labeler_name":
                            gen += p.get("market") == "generic"
                            brand += p.get("market") == "brand"
                            if p.get("ingredient_key") in mols:
                                lab.add(p["ingredient_key"])
            ln = [l["line_id"] for l in lines
                  if any(name_matches(c(h.strip()), st) for h in str(l.get("generic_holders") or "").split(";") if h.strip())]
            cls = CLASSES[0] if ln else CLASSES[1] if gen else CLASSES[2]
            out.append({"name": x["name"], "list": "client peer list" if lst == "client_peer_list" else "research extension",
                        "role": x.get("role", ""), "model": x.get("model", ""), "aliases": st, "class": cls, "in_data": bool(names),
                        "matched_names": sorted(names), "generic_packages": gen, "brand_packages": brand, "lines": ln,
                        "labels_scored_drugs": sorted(lab)})
    return {"note": "Name match only (company-name cleaning plus name stems): a person confirms each match. "
                    "Class order: exact product overlap, then channel overlap, then business model or manufacturing role.",
            "open": cfg.get("research_extension_open", ""), "companies": out}


def write(root: Path = ROOT) -> list:
    data = root / "dashboard" / "data"
    files = {"scope.json": build(root), "notes.json": build_notes(root), "competitors.json": build_competitors(root)}
    for n, v in files.items():
        (data / n).write_text(json.dumps(v, indent=1), encoding="utf-8")
    return [str(data / n) for n in files]


if __name__ == "__main__":
    for f in write():
        print("wrote", f)
