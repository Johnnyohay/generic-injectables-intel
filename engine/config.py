"""Load the YAML config files. All behaviour that may change lives in config/, not in code."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"


def load(config_dir: Path = CONFIG_DIR) -> dict:
    cfg = {}
    for name in ("sources", "mappings", "schema", "rules"):
        with open(config_dir / f"{name}.yaml", encoding="utf-8") as f:
            cfg[name] = yaml.safe_load(f)
    return cfg


def enabled_sources(cfg: dict) -> dict:
    return {k: v for k, v in cfg["sources"]["sources"].items() if v.get("enabled")}


def active_areas(cfg: dict) -> list:
    return [a for a in cfg["rules"].get("therapeutic_areas", []) if a.get("active")]
