"""Context sources (owner decision Dec 14): claims, ethics and environment. NOT on the case's approved source list.
They add columns to read next to a drug group; they never change scope, joins, points or signals.

- CMS Medicare Part B, Medicare Part D, Medicaid Spending by Drug (data.cms.gov, latest year file): claims,
  beneficiaries, dosage units, total spending per year. Per-unit price columns are not kept (pricing is out of scope).
- WHO AWaRe classification 2025 (Access, Watch, Reserve) of antibiotics: stewardship (ethics, resistance).
- WHO Model List of Essential Medicines 2025: access to medicines (ethics). Name found in the list text.
- EPA hazardous waste P and U lists, 40 CFR 261.33 (eCFR): disposal of the unused drug (environment).

Matching is by ingredient name (salt words removed), so it is marked 'name match'. Each source is cached for
cache_days; when a download fails, the last good copy in data/context is used.
"""
import csv
import io
import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

COLUMNS = ["molecule", "dosage_form_group", "match_key",
           "partb_claims_2024", "partb_benes_2024", "partb_spending_2024", "partb_claims_2020", "partb_claims_cagr_20_24",
           "partd_claims_2024", "medicaid_claims_2024", "medicaid_spending_2024", "claims_years",
           "paid_per_claim_2024", "paid_per_claim_2020", "aware_category", "aware_class", "eml_2025", "epa_waste_code", "epa_substance",
           "license_level", "license_barriers", "license_until",
           "context_sources", "context_note"]
BLOCKING_EXCL = {"NCE", "ODE", "ODE*", "PC", "CGT", "GAIN", "PED"}   # block or delay a generic; others are labeling
RADIO = re.compile(r"TECHNETIUM|FLUDEOXYGLUCOSE|GALLIUM|INDIUM|THALLOUS|RUBIDIUM|LUTETIUM|XENON|SAMARIUM|STRONTIUM CHLORIDE SR|"
                   r"RADIUM|IOBENGUANE I|SODIUM IODIDE I|FLORBETA|FLUTEMETAMOL|PIFLUFOLASTAT|FLUCICLOVINE|AMMONIA N|CHOLINE C|"
                   r"\bF[ -]?18\b|\bTC[ -]?99M\b|\bGA[ -]?68\b|\bCU[ -]?64\b|\bZR[ -]?89\b")
SALTS = {"HYDROCHLORIDE", "HCL", "DIHYDROCHLORIDE", "SODIUM", "SOD", "POTASSIUM", "SULFATE", "MESYLATE", "CITRATE",
         "TARTRATE", "BITARTRATE", "PHOSPHATE", "ACETATE", "SUCCINATE", "MALEATE", "FUMARATE", "BROMIDE", "LACTATE",
         "DISODIUM", "MONOHYDRATE", "DIHYDRATE", "TRIHYDRATE", "ANHYDROUS", "HYCLATE", "TROMETHAMINE", "MEGLUMINE",
         "BESYLATE", "TOSYLATE", "PENTAHYDRATE", "HYDROBROMIDE", "SALT", "INJ", "INJECTION", "PF", "IN", "DEXTROSE",
         "NACL", "D5W", "PREMIX", "LIPOSOMAL"}
CATIONS = {"SODIUM", "POTASSIUM", "CALCIUM", "MAGNESIUM", "ZINC", "AMMONIUM", "LITHIUM", "FERRIC", "FERROUS"}
YEARS = range(2020, 2025)


def base(name: str) -> str:
    """'CEFAZOLIN SODIUM' -> 'CEFAZOLIN'; 'CALCIUM GLUCONATE' stays; 'Vancomycin HCl' -> 'VANCOMYCIN'."""
    w = re.sub(r"[^A-Z0-9 \-]", " ", str(name).upper()).split()
    if not w:
        return ""
    if w[0] in CATIONS:
        return " ".join(x for x in w if x not in SALTS - CATIONS)
    return " ".join([w[0]] + [x for x in w[1:] if x not in SALTS])


def key(name: str, sep=r"[;/]| AND |,") -> str:
    """Ingredient set key, order free: 'Piperacillin Sodium/Tazobactam Sod' -> 'PIPERACILLIN|TAZOBACTAM'."""
    parts = {base(p) for p in re.split(sep, str(name).upper()) if base(p)}
    return "|".join(sorted(parts))


# ---------------------------------------------------------------- download with cache

def _get(url: str, dest: Path, days: float, log: list, magic: bytes = b"") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and time.time() - dest.stat().st_mtime < days * 86400:
        return dest
    try:
        r = requests.get(url, timeout=180, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip, deflate"})
        r.raise_for_status()
        if magic and not r.content.startswith(magic):          # a web page in place of the file
            raise ValueError("not the expected file type")
        dest.write_bytes(r.content)
        log.append((dest.name, "downloaded"))
    except Exception as e:  # noqa: BLE001  the last good copy stays
        log.append((dest.name, f"download failed ({type(e).__name__}); last good copy used" if dest.exists()
                    else f"download failed ({type(e).__name__}); no copy"))
    return dest


def _cms_csv(title: str, cfg: dict, folder: Path, log: list) -> Path:
    """Latest CSV of a data.cms.gov dataset, found by its title in the catalog."""
    dest = folder / (re.sub(r"\W+", "_", title.lower()) + ".csv")
    if dest.exists() and time.time() - dest.stat().st_mtime < cfg.get("cache_days", 7) * 86400:
        return dest
    cat = _get(cfg["cms_catalog"], folder / "cms_catalog.json", cfg.get("cache_days", 7), log)
    try:
        for d in json.loads(cat.read_text())["dataset"]:
            if d["title"].startswith(title + " :") or d["title"] == title:
                url = next(x.get("downloadURL") for x in d["distribution"] if x.get("format") == "CSV" or str(x.get("downloadURL", "")).endswith(".csv"))
                return _get(url, dest, 0, log)
    except Exception as e:  # noqa: BLE001
        log.append((title, f"catalog lookup failed ({type(e).__name__})"))
    return dest


# ---------------------------------------------------------------- parse

def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return 0.0


def claims(path: Path, prefix: str, overall_only: bool) -> dict:
    """match key -> {claims_YYYY, benes_YYYY, spending_YYYY}, summed over brands (and HCPCS codes for Part B)."""
    out = {}
    if not path.exists():
        return out
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if overall_only and row.get("Mftr_Name", "Overall") != "Overall":
                continue
            k = key(row.get("Gnrc_Name", ""))
            if not k:
                continue
            d = out.setdefault(k, {})
            for y in YEARS:
                for col, name in (("Tot_Clms", "claims"), ("Tot_Benes", "benes"), ("Tot_Spndng", "spending")):
                    d[f"{prefix}{name}_{y}"] = d.get(f"{prefix}{name}_{y}", 0.0) + _num(row.get(f"{col}_{y}", 0))
    return out


def aware(path: Path) -> dict:
    out = {}
    if not path.exists():
        return out
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = next(w for w in wb.worksheets if w.title.lower().startswith("aware classification"))
    head = None
    for r in ws.iter_rows(values_only=True):
        if r and r[0] == "Antibiotic":
            head = r
            continue
        if head and r and r[0] and isinstance(r[0], str):
            out[key(r[0], sep=r"[/+]| AND ")] = {"aware_category": r[3] or "", "aware_class": r[1] or ""}
    return out


def eml_text(path: Path) -> str:
    if not path.exists():
        return ""
    import pypdf
    return " ".join((p.extract_text() or "") for p in pypdf.PdfReader(str(path)).pages).lower()


def epa(path: Path) -> dict:
    out = {}
    if not path.exists():
        return out
    s = path.read_text(errors="ignore")
    for r in re.findall(r"<TR>(.*?)</TR>", s, re.S):
        c = [re.sub(r"<[^>]+>", "", x).replace("&amp;", "&").strip() for x in re.findall(r"<T[DH][^>]*>(.*?)</T[DH]>", r, re.S)]
        if len(c) >= 3 and re.fullmatch(r"[PU]\d{3}", c[0]):
            name = re.split(r",", c[2])[0].strip()
            k = base(name)
            if k and k == name.upper() and k not in CATIONS and k not in out:   # whole name only (no 'Zinc, ...')
                out[k] = {"epa_waste_code": c[0], "epa_substance": c[2][:120]}
    return out


# ---------------------------------------------------------------- build

def fetch(cfg: dict, folder: Path, log: list) -> dict:
    c = cfg["rules"].get("context") or {}
    days = c.get("cache_days", 7)
    return {
        "partb": _cms_csv(c["cms_partb_title"], c, folder, log),
        "partd": _cms_csv(c["cms_partd_title"], c, folder, log),
        "medicaid": _cms_csv(c["cms_medicaid_title"], c, folder, log),
        "aware": _get(c["who_aware_xlsx"], folder / "who_aware.xlsx", days * 4, log, b"PK"),
        "eml": _get(c["who_eml_pdf"], folder / "who_eml.pdf", days * 4, log, b"%PDF"),
        "epa": _get(c["epa_261_33_xml"], folder / "epa_261_33.xml", days * 4, log),
    }


def _date(t):
    try:
        return pd.to_datetime(t, format="%b %d, %Y").date().isoformat()
    except (ValueError, TypeError):
        return ""


def orange_book_ip(ob_zip, today: str) -> dict:
    """match key -> {'patents': [(no, date, substance)], 'excl': [(code, date)]}, unexpired, injectable products only."""
    import zipfile
    out = {}
    if not ob_zip or not Path(ob_zip).exists():
        return out
    z = zipfile.ZipFile(ob_zip)
    rd = lambda n: pd.read_csv(io.BytesIO(z.read(next(x for x in z.namelist() if x.lower().endswith(n)))), sep="~", dtype=str).fillna("")
    prod, pat, exc = rd("products.txt"), rd("patent.txt"), rd("exclusivity.txt")
    prod = prod[prod["DF;Route"].str.upper().str.contains("INJECT")]
    keymap = {}
    for r in prod.itertuples():
        keymap.setdefault((r.Appl_Type, r.Appl_No, r.Product_No), key(r.Ingredient, sep=r";"))
    for r in pat.itertuples():
        k, d = keymap.get((r.Appl_Type, r.Appl_No, r.Product_No)), _date(r.Patent_Expire_Date_Text)
        if k and d > today and r.Delist_Flag != "Y":
            out.setdefault(k, {"patents": set(), "excl": set()})["patents"].add((r.Patent_No, d, r.Drug_Substance_Flag == "Y"))
    for r in exc.itertuples():
        k, d = keymap.get((r.Appl_Type, r.Appl_No, r.Product_No)), _date(r.Exclusivity_Date)
        if k and d > today:
            out.setdefault(k, {"patents": set(), "excl": set()})["excl"].add((r.Exclusivity_Code, d))
    return out


def licenses(r, k: str, ip: dict, today: str) -> dict:
    """How hard the licenses and permits are to work with this drug: high, medium or low, with the reasons.
    From Orange Book patents and exclusivities, the DEA schedule, radioactive ingredients and cancer-drug handling."""
    bars, level, until = [], 0, ""
    six = (pd.Timestamp(today) + pd.Timedelta(days=183)).date().isoformat()
    dea = str(getattr(r, "dea_schedule", "") or "").upper()
    if "CII" in dea.split("; ") or dea.strip() == "CII":
        bars.append("DEA Schedule II: DEA registration and a yearly DEA production quota"); level = 2
    elif dea:
        bars.append(f"DEA {dea}: DEA registration and security rules"); level = max(level, 1)
    if RADIO.search(str(r.molecule).upper()):
        bars.append("Radioactive: NRC or state radioactive materials license"); level = 2
    x = ip.get(k, {})
    subs = sorted(p for p in x.get("patents", ()) if p[2])
    other = sorted(p for p in x.get("patents", ()) if not p[2])
    if subs:
        bars.append(f"Drug substance patent {subs[-1][0]} until {subs[-1][1]}: needs a license or a patent challenge"); level = 2
        until = max(until, subs[-1][1])
    if other:
        bars.append(f"{len(other)} product or use patent(s), last until {other[-1][1]}: design around, carve out or license")
        level = max(level, 1); until = max(until, other[-1][1])
    block = sorted(e for e in x.get("excl", ()) if e[0].split("-")[0] in BLOCKING_EXCL)
    if block:
        last = block[-1]
        bars.append(f"Exclusivity {last[0]} until {last[1]}: no generic approval before then")
        level = max(level, 2 if last[1] > six else 1); until = max(until, last[1])
    elif x.get("excl"):
        bars.append("Labeling exclusivity only: a label carve-out may be needed"); level = max(level, 1)
    if "Oncology" in str(getattr(r, "therapeutic_classes", "")):
        bars.append("Cancer drug: hazardous-drug handling and containment (USP 800)"); level = max(level, 1)
    return {"license_level": ["low", "medium", "high"][level], "license_barriers": "; ".join(bars), "license_until": until}


def build(ms: pd.DataFrame, files: dict) -> pd.DataFrame:
    pb = claims(files["partb"], "pb_", False)
    pd_ = claims(files["partd"], "pd_", True)
    mc = claims(files["medicaid"], "mc_", True)
    aw, ep, eml = aware(files["aware"]), epa(files["epa"]), eml_text(files["eml"])
    today = files.get("today") or pd.Timestamp.utcnow().date().isoformat()
    ip = orange_book_ip(files.get("ob_zip"), today)
    rows = []
    for r in ms.itertuples():
        k = key(r.molecule)
        ings = k.split("|") if k else []
        b, d, m, a = pb.get(k, {}), pd_.get(k, {}), mc.get(k, {}), aw.get(k, {})
        e = next((ep[i] for i in ings if i in ep), {})
        in_eml = bool(ings) and all(re.search(r"\b" + re.escape(i.lower()) + r"\b", eml) for i in ings) if eml else None
        c20, c24 = b.get("pb_claims_2020", 0), b.get("pb_claims_2024", 0)
        cagr = round((c24 / c20) ** 0.25 - 1, 4) if c20 > 0 and c24 > 0 else ""
        srcs = [n for n, x in (("CMS Part B", b), ("CMS Part D", d), ("Medicaid", m), ("WHO AWaRe", a), ("EPA P/U list", e)) if x]
        if in_eml:
            srcs.append("WHO EML 2025")
        rows.append({
            "molecule": r.molecule, "dosage_form_group": r.dosage_form_group, "match_key": k,
            "partb_claims_2024": int(c24) if b else "", "partb_benes_2024": int(b.get("pb_benes_2024", 0)) if b else "",
            "partb_spending_2024": round(b.get("pb_spending_2024", 0)) if b else "",
            "partb_claims_2020": int(c20) if b else "", "partb_claims_cagr_20_24": cagr,
            "partd_claims_2024": int(d.get("pd_claims_2024", 0)) if d else "",
            "medicaid_claims_2024": int(m.get("mc_claims_2024", 0)) if m else "",
            "medicaid_spending_2024": round(m.get("mc_spending_2024", 0)) if m else "",
            "claims_years": json.dumps({y: int(b.get(f"pb_claims_{y}", 0) + d.get(f"pd_claims_{y}", 0) + m.get(f"mc_claims_{y}", 0))
                                        for y in YEARS}) if (b or d or m) else "",
            "paid_per_claim_2024": _ppc(b, d, m, 2024), "paid_per_claim_2020": _ppc(b, d, m, 2020),
            "aware_category": a.get("aware_category", ""), "aware_class": a.get("aware_class", ""),
            "eml_2025": "" if in_eml is None else ("TRUE" if in_eml else "FALSE"),
            "epa_waste_code": e.get("epa_waste_code", ""), "epa_substance": e.get("epa_substance", ""),
            **licenses(r, k, ip, today),
            "context_sources": "; ".join(srcs),
            "context_note": "context sources, not on the case's approved list; matched by ingredient name",
        })
    return pd.DataFrame(rows, columns=COLUMNS)


def _ppc(b, d, m, y):
    """Public programs paid per claim (total spending / claims): a public price proxy, not a selling price."""
    sp = sum(x.get(f"{p}spending_{y}", 0) for x, p in ((b, "pb_"), (d, "pd_"), (m, "mc_")))
    cl = sum(x.get(f"{p}claims_{y}", 0) for x, p in ((b, "pb_"), (d, "pd_"), (m, "mc_")))
    return round(sp / cl, 2) if cl > 0 and sp > 0 else ""


def signature(files: dict) -> str:
    import hashlib
    h = hashlib.sha256()
    for k in sorted(files):
        p = files[k]
        if k == "today":
            continue
        if p and Path(p).exists():
            h.update(k.encode() + Path(p).read_bytes()[:2_000_000])
    return h.hexdigest()[:12]
