"""RAW layer: download sources exactly as published and never change them.
Efficiency rules:
  * openFDA: filtered query + 1000 records per call (about 6 calls for all generic injectables)
  * zip files: one download; skipped downstream if the file hash did not change
  * DailyMed: only for products inside the active therapeutic areas, capped per run
"""
import hashlib
import json
import os
import time
from pathlib import Path

import requests

UA = {"User-Agent": "generic-injectables-intel/1.0"}


def _get(url, params=None, retries=3, timeout=60):
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            if r.status_code == 404:
                return r  # openFDA returns 404 for "no matches"
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)


def build_search(src: dict) -> str:
    """openFDA search text: the configured search AND (any route in routes_any OR any
    dosage form word in dosage_form_any). The same rule is applied again locally."""
    parts = [f"({src['search']})"] if src.get("search") else []
    terms = [f'route:"{r}"' for r in src.get("routes_any") or []]
    terms += [f'dosage_form:"{f}"' for f in src.get("dosage_form_any") or []]
    if terms:
        parts.append("(" + " OR ".join(terms) + ")")
    return " AND ".join(parts)


def fetch_openfda(src: dict, out_dir: Path) -> list:
    out_dir.mkdir(parents=True, exist_ok=True)
    params = {"limit": src.get("page_size", 1000)}
    search = build_search(src)
    if search:
        params["search"] = search
    key = os.environ.get("OPENFDA_API_KEY")
    if key:
        params["api_key"] = key
    files, skip, total = [], 0, None
    while total is None or skip < min(total, src.get("max_records", 25000)):
        params["skip"] = skip
        r = _get(src["url"], params)
        if r.status_code == 404:
            break
        body = r.json()
        total = body.get("meta", {}).get("results", {}).get("total", 0)
        f = out_dir / f"page_{skip // params['limit']:03d}.json"
        f.write_text(json.dumps(body), encoding="utf-8")
        files.append(f)
        skip += params["limit"]
        time.sleep(0.3)  # stay well under openFDA rate limits
    return files


def fetch_zip(src: dict, out_dir: Path) -> list:
    out_dir.mkdir(parents=True, exist_ok=True)
    r = _get(src["url"], timeout=120)
    f = out_dir / "source.zip"
    f.write_bytes(r.content)
    return [f]


def fetch_dailymed(src: dict, out_dir: Path, set_ids: list) -> list:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for sid in sorted(set(s for s in set_ids if s))[: src.get("max_calls_per_run", 200)]:
        r = _get(src["url_template"].format(spl_set_id=sid))
        if r.status_code == 404:
            continue
        f = out_dir / f"{sid}.json"
        f.write_text(r.text, encoding="utf-8")
        files.append(f)
        time.sleep(0.2)
    return files


def folder_hash(files: list) -> str:
    h = hashlib.sha256()
    for f in sorted(files):
        h.update(Path(f).read_bytes())
    return h.hexdigest()
