"""Load the YAML config files. All behaviour that may change lives in config/, not in code."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"


def load(config_dir: Path = CONFIG_DIR) -> dict:
    cfg = {}
    for name in ("sources", "mappings", "schema", "rules", "dosage_form_groups", "therapeutic_classes", "decision"):
        with open(config_dir / f"{name}.yaml", encoding="utf-8") as f:
            cfg[name] = yaml.safe_load(f)
    return cfg


def enabled_sources(cfg: dict) -> dict:
    return {k: v for k, v in cfg["sources"]["sources"].items() if v.get("enabled")}


def active_areas(cfg: dict) -> list:
    return [a for a in cfg["rules"].get("therapeutic_areas", []) if a.get("active")]


def scope_hash(cfg: dict) -> str:
    """Hash of everything that decides which rows exist and how they link (guardrail G1):
    sources, mappings, dosage form groups and rules, except the ai and analyst sections."""
    import hashlib
    import json
    skip = set(cfg["rules"].get("scope_exclude_sources") or [])
    # Scores and labels read the rows; they do not decide which rows exist or how they link (Dec 9).
    rules = {k: v for k, v in cfg["rules"].items()
             if k not in ("ai", "analyst", "context", "approvals", "scope_exclude_sources", "launch_potential", "precedents", "supply",
                          "duration_benchmark")}
    if isinstance(rules.get("signals"), dict):   # the owner hold decides what is logged, not which rows exist
        rules["signals"] = {k: v for k, v in rules["signals"].items() if k != "hold"}
    sources = dict(cfg["sources"], sources={k: v for k, v in cfg["sources"]["sources"].items() if k not in skip})
    maps = {k: v for k, v in cfg["mappings"].items() if k not in skip}
    blob = json.dumps({"sources": sources, "mappings": maps, "rules": rules,
                       "dosage_form_groups": cfg.get("dosage_form_groups", {})},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def config_files_hash(config_dir: Path = CONFIG_DIR) -> str:
    """Hash of the bytes of every config/*.yaml file (guardrail G4: CHANGELOG must name it)."""
    import hashlib
    h = hashlib.sha256()
    for f in sorted(config_dir.glob("*.yaml")):
        h.update(f.name.encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:12]
