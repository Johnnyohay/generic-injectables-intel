"""Write dashboard/data/scope.json from config/scope.json and the class names in config/therapeutic_classes.yaml.

Not part of the daily run yet (no pipeline change before the demo). Run: python -m engine.scope_export
"""
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def build(root: Path = ROOT) -> dict:
    sc = json.loads((root / "config" / "scope.json").read_text(encoding="utf-8"))
    names = [c["name"] for c in yaml.safe_load((root / "config" / "therapeutic_classes.yaml").read_text(encoding="utf-8"))["classes"]]
    loaded = set(sc.get("loaded_classes", []))
    return {"default": sc["default"], "routes": sc["routes"],
            "classes": [{"name": n, "loaded": n in loaded} for n in names]}


if __name__ == "__main__":
    out = ROOT / "dashboard" / "data" / "scope.json"
    out.write_text(json.dumps(build(), indent=1), encoding="utf-8")
    print("wrote", out)
