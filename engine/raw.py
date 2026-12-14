"""RAW layer: download sources exactly as published and never change them.
Efficiency rules:
  * openFDA: filtered query + 1000 records per call (about 6 calls for all generic injectables)
  * zip files: one download; skipped downstream if the file hash did not change
  * DailyMed: only for products inside the active therapeutic areas, capped per run
"""
import hashlib
import html
import json
import re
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


# fda.gov can refuse cloud servers (GitHub runners got "Not found" on 2026-12-09) while it serves
# the same URL to a laptop. Second try: the headers a normal browser sends.
BROWSER = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/126.0 Safari/537.36",
           "Accept": "application/zip,application/octet-stream,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}


class NotAZip(Exception):
    pass


def is_zip(data: bytes) -> bool:
    return data[:4] == b"PK\x03\x04"


def fetch_zip(src: dict, out_dir: Path) -> list:
    """Download a zip. Never saves an error page as source.zip: raises NotAZip instead."""
    out_dir.mkdir(parents=True, exist_ok=True)
    seen = []
    for headers in (UA, BROWSER):
        try:
            r = requests.get(src["url"], headers=headers, timeout=120)
        except requests.RequestException as e:
            seen.append(f"{type(e).__name__}")
            continue
        if r.status_code == 200 and is_zip(r.content):
            f = out_dir / "source.zip"
            f.write_bytes(r.content)
            return [f]
        seen.append(f"HTTP {r.status_code} {r.content[:30]!r}")
        time.sleep(3)
    raise NotAZip("fda.gov did not send a zip: " + "; ".join(seen))


def probe(src: dict) -> str:
    """A cheap 'has the source changed?' check (owner decision Dec 14: download only what changed).
    openFDA: meta.last_updated and the record count of the same filtered query (one record asked).
    zip files: Last-Modified, ETag and size from a HEAD request.
    Returns '' when the check is not possible: then the source is downloaded as before."""
    try:
        if src["kind"] == "openfda_api":
            params = {"limit": 1}
            search = build_search(src)
            if search:
                params["search"] = search
            key = os.environ.get("OPENFDA_API_KEY")
            if key:
                params["api_key"] = key
            meta = _get(src["url"], params).json().get("meta", {})
            last, total = meta.get("last_updated", ""), meta.get("results", {}).get("total", "")
            return f"openfda {last} {total}" if last else ""
        if src["kind"] == "zip_file":
            for headers in (UA, BROWSER):
                r = requests.head(src["url"], headers=headers, timeout=30, allow_redirects=True)
                if r.status_code == 200:
                    parts = [r.headers.get(h, "") for h in ("Last-Modified", "ETag", "Content-Length")]
                    if parts[0] or parts[1]:
                        return "http " + " ".join(parts)
    except (requests.RequestException, ValueError):
        return ""
    return ""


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


def _spl_title(url: str) -> str:
    """Read the label XML only up to its <title> (the title is near the top)."""
    with requests.get(url, headers=UA, timeout=60, stream=True) as r:
        if r.status_code == 404:
            return ""
        r.raise_for_status()
        buf = b""
        for chunk in r.iter_content(16384):
            buf += chunk
            if b"</title>" in buf or len(buf) > 2_000_000:
                break
    m = re.search(r"<title[^>]*>(.*?)</title>", buf.decode("utf-8", "replace"), re.S)
    if not m:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()


def fetch_label_titles(src: dict, out_dir: Path, set_ids, cache_file: Path, today: str) -> dict:
    """Titles for the given set IDs. Uses the cache; fetches missing or old entries.
    Writes the titles used today to out_dir/titles.json (raw evidence for a rebuild)."""
    from datetime import date
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    max_age = src.get("refresh_after_days", 90)
    need = [s for s in sorted(set(set_ids)) if s and (
        s not in cache or (date.fromisoformat(today) - date.fromisoformat(cache[s]["fetched_on"])).days > max_age)]
    for sid in need[: src.get("max_calls_per_run", 2000)]:
        try:
            cache[sid] = {"title": _spl_title(src["url_template"].format(spl_set_id=sid)), "fetched_on": today}
        except requests.RequestException:
            continue                       # no title: the record goes to group "unspecified" (WARN)
        time.sleep(0.1)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(cache, indent=0, sort_keys=True))
    used = {s: cache[s]["title"] for s in set(set_ids) if s in cache}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "titles.json").write_text(json.dumps(used, indent=0, sort_keys=True))
    return used


def folder_hash(files: list) -> str:
    h = hashlib.sha256()
    for f in sorted(files):
        h.update(Path(f).read_bytes())
    return h.hexdigest()
