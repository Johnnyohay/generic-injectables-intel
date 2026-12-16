"""Decision engine (team proposal "How the engine chooses one product", Dec 15).

Steps (config/decision.yaml): 1 scope, 2 product line (molecule x format x strength), 3 evidence (one field per
criterion, with source and date), 4 check (units, dates, conflicts: flags for a person), 5 cutoffs (three yes/no
tests), 6 score (100 points, coverage, range), 7 recommend (a rule decides; the AI only writes the reason),
8 approve (people, config/inputs/decision_log.csv).

The six signal rules (launch_potential) stay as signals. They are not a gate here: every in-scope line is scored.
"""
import csv
import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from .context import base, key

ROOT = Path(__file__).resolve().parent.parent
CRIT = ["demand_stability", "scale", "price_signal", "entry_gap", "shortage_signal", "licensing", "channel_fit"]
NAMES = {"demand_stability": "Demand stability", "scale": "Scale", "price_signal": "Price signal", "entry_gap": "Entry gap",
         "shortage_signal": "Shortage signal", "licensing": "Licensing", "channel_fit": "Channel fit"}
TO_MG = {"mg": 1.0, "g": 1000.0, "mcg": 0.001, "kg": 1e6}



def channel_rating(answers) -> float | None:
    """Channel fit rubric (team file, p. 3; Role 4): the average of the answered questions (1, 3 or 5 each).
    A blank answer (None or "") is left out. At least two answers are needed, else None (no score)."""
    qs = [float(a) for a in answers if a is not None and str(a).strip() != ""]
    return sum(qs) / len(qs) if len(qs) >= 2 else None


def channel_points(answers, weight: float = 15) -> float | None:
    """Points for channel fit: weight x rating / 5 (15 points in the demo weighting)."""
    r = channel_rating(answers)
    return None if r is None else weight * r / 5

def rules_hash(dcfg: dict) -> str:
    return hashlib.sha256(json.dumps(dcfg, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _csv(path: str) -> pd.DataFrame:
    p = ROOT / path
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p, dtype=str, comment="#").fillna("")


# ---------------------------------------------------------------- step 2: product line

def container(desc: str) -> tuple:
    """Innermost container and its volume: '25 VIAL in 1 CARTON (x) / 2 mL in 1 VIAL' -> ('VIAL', 2.0)."""
    last = str(desc).split("/")[-1]
    m = re.search(r"IN 1 ([A-Z][A-Z ,\-]*?)(?:\s*\(|$)", last.upper())
    v = re.search(r"([\d.]+)\s*ML\s+IN 1", last.upper())
    return (m.group(1).strip() if m else ""), (float(v.group(1)) if v else None)


def fmt(cont: str, dosage_form: str, strengths: str = "", desc: str = "") -> str:
    c, d = cont.upper(), str(dosage_form).upper()
    st, de = str(strengths), str(desc).upper()
    if "BULK" in de or "BULK" in d or "PHARMACY BULK" in c:
        return "pharmacy bulk"
    big = re.match(r"\s*([\d.]+)\s*g\s*/\s*1\b", st)
    if big and float(big.group(1)) >= 10:              # 10 g or more in one container: a pharmacy bulk package
        return "pharmacy bulk"
    if "BAG" in c:
        return "IV bag"
    if "VIAL" in c:
        per_container = bool(re.match(r"\s*[\d.]+\s*\S+\s*/\s*1\s*(;|$)", st))   # '1 g/1': amount per vial = powder
        return "powder vial" if "POWDER" in d or per_container else "vial"
    for w, f in (("SYRINGE", "syringe"), ("AMPUL", "ampule"), ("CARTRIDGE", "cartridge"), ("BOTTLE", "bottle")):
        if w in c:
            return f
    return "other"


def amount(strengths: str, vol) -> tuple:
    """First ingredient's amount in one container: ('1 g/1', None) -> (1000.0, 'mg'); ('500 mg/2 mL', 4) -> (1000, 'mg')."""
    m = re.match(r"\s*([\d.]+)\s*([a-zA-Z\[\]]+)\s*/\s*([\d.]*)\s*([a-zA-Z]*)", str(strengths).split(";")[0])
    if not m:
        return None, ""
    n, u, dn, du = float(m.group(1)), m.group(2).lower(), m.group(3), m.group(4).lower()
    if u.startswith("[") or u in ("unit", "units", "[iu]", "[usp'u]"):
        u = "unit"
    per = float(dn) if dn else 1.0
    if du in ("ml",):
        if vol is None:
            return None, u
        n = n * vol / per
    elif du not in ("", "1", "g", "mg"):          # '1 g/1.5g': amount per container (powder weight)
        return None, u
    if u in TO_MG:
        return n * TO_MG[u], "mg"
    return n, u


def label_strength(strengths: str, vol, fmt_: str) -> str:
    s = re.sub(r"\s+", " ", str(strengths)).strip()
    s = re.sub(r"\b([\d.]+) g/", lambda m: f"{float(m.group(1)) * 1000:g} mg/", s)     # '1.2 g/30mL' = '1200 mg/30mL'
    s = re.sub(r"/\s*([\d.]+)\s*mL", r"/\1 mL", s)
    if vol and "mL" in s and fmt_ != "IV bag":
        return f"{s}, {vol:g} mL"
    return s


def product_lines(pkg: pd.DataFrame) -> pd.DataFrame:
    p = pkg.copy()
    cv = p["description"].map(container)
    p["container"], p["vol"] = cv.str[0], cv.str[1]
    p["format"] = [fmt(c, d, s_, de) for c, d, s_, de in zip(p["container"], p["dosage_form"], p["strengths"], p["description"])]
    p["molecule"] = p["ingredient_key"].where(p["ingredient_key"].fillna("") != "", p["substance_names"])
    p["strength"] = [label_strength(s, v, f) for s, v, f in zip(p["strengths"], p["vol"], p["format"])]
    am = [amount(s, v) for s, v in zip(p["strengths"], p["vol"])]
    p["amt"], p["amt_unit"] = [a for a, _ in am], [u for _, u in am]
    p["holder"] = p["holder_company"].where(p["holder_company"].fillna("") != "", p["company"])
    p["is_anda"] = p["marketing_category"].fillna("").str.upper().str.contains("ANDA")
    # Dec 15: one line per total amount in one container. '1 g/20 mL, 20 mL' and '1 g/1' are the same 1000 mg vial.
    p["strength"] = [amount_label(a, u, v, f) or s_ for a, u, v, f, s_ in zip(p["amt"], p["amt_unit"], p["vol"], p["format"], p["strength"])]
    # The same amount listed as 'vial' by some labels and 'powder vial' by others: use the format most packages show.
    vials = p["format"].isin(["vial", "powder vial"])
    maj = p[vials].groupby(["molecule", "strength"])["format"].agg(lambda x: x.mode().iat[0])
    p.loc[vials, "format"] = [maj.get((m, st), f) for m, st, f in zip(p.loc[vials, "molecule"], p.loc[vials, "strength"], p.loc[vials, "format"])]
    return p


def amount_label(a, u, vol, f) -> str:
    """Total amount in one container: (1000.0, 'mg', 20, 'vial') -> '1000 mg'; IV bags add the volume."""
    if a is None or pd.isna(a) or not u:
        return ""
    lab = f"{a:g} {'units' if u == 'unit' else u}"
    return f"{lab} in {vol:g} mL" if f == "IV bag" and vol else lab


# ---------------------------------------------------------------- step 3: shortage text (rule first, then the AI)

FORMATS = ["vial", "powder vial", "IV bag", "pharmacy bulk", "syringe", "ampule", "other"]


def parse_presentation(text: str) -> dict:
    """FDA shortage presentation text -> format and total amount in one container, by fixed rules.
    format 'vial?' = a vial with no word for liquid or powder (matches both). Empty when the rules are not sure:
    those texts go to the AI (engine/analyst.py extract_presentation), and the AI answer is checked."""
    t = str(text).upper().replace(",", "")
    f = ("IV bag" if re.search(r"\bBAG|PLASTIC CONTAINER|PREMIX|FLEXIBLE CONTAINER", t) else "pharmacy bulk" if "BULK" in t
         else "syringe" if "SYRINGE" in t else "ampule" if "AMPUL" in t
         else "powder vial" if re.search(r"POWDER|LYOPHIL|FOR INJECTION|PER VIAL", t)
         else "vial?" if "VIAL" in t or "INJECTION" in t else "")
    m = re.search(r"([\d.]+)\s*(MG|G|MCG|UNITS?)\b\s*(/\s*([\d.]*)\s*ML)?", t)
    if not m or not f:
        return {}
    n, u = float(m.group(1)), m.group(2)
    if m.group(3):                                  # '/ X mL' or '/mL'
        per = float(m.group(4)) if m.group(4) else 1.0
        vol = re.search(r"([\d.]+)\s*ML\b(?!\s*\))", t[m.end():])   # a container volume after the strength
        if per == 1.0 and vol:
            n = n * float(vol.group(1))
        elif per == 1.0:
            return {}                               # per mL, container volume unknown: not sure, ask the AI
    u = "unit" if u.startswith("UNIT") else u.lower()
    return {"format": f, "amount": n * TO_MG.get(u, 1.0), "unit": "mg" if u in TO_MG else u}


# ---------------------------------------------------------------- step 3: evidence from CMS Part B

def partb_rows(path) -> list:
    out = []
    if not path or not Path(path).exists():
        return out
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            out.append(r)
    return out


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def hcpcs_unit(desc: str) -> tuple:
    """'Injection, cefazolin sodium, 500 mg' -> (500.0, 'mg'); 'per 10 units' -> (10, 'unit')."""
    ms = re.findall(r"([\d.]+)\s*(mg|g|mcg|units?|ml)\b", str(desc).lower())
    if not ms:
        return None, ""
    n, u = ms[-1]
    n = float(n)
    u = "unit" if u.startswith("unit") else u
    if u in TO_MG:
        return n * TO_MG[u], "mg"
    return n, u


def te_rating(obm) -> str:
    """Most common FDA therapeutic equivalence code among active generic (ANDA, RX) approvals, e.g. 'AP'. Empty if none."""
    if obm is None or not len(obm) or "te" not in obm:
        return ""
    t = obm[(obm["appl_key"].astype(str).str.startswith("A")) & (obm["ob_type"] == "RX") & (obm["te"].astype(str).str.strip() != "")]["te"]
    return t.mode().iat[0] if len(t) else ""


def cms_name(n: str) -> str:
    """CMS generic names carry marks and diluents: 'Ceftriaxone In Is-Osm Dextrose*' -> 'Ceftriaxone',
    'Clindamycin Phosphate/D5W*' -> 'Clindamycin Phosphate'. Dec 16 fix: these did not match, so the price fell back to per claim."""
    n = re.sub(r"\*", "", str(n)).strip()
    n = re.sub(r"\s+in\s+(is-osm|iso-osm|iso-osmotic|dextrose|d5w|nacl|sodium chloride|0\.9|5 ?%|water|lactated).*$", "", n, flags=re.I)
    n = re.sub(r"\s*/\s*(d5w|ns|nacl|pf|sodium chloride|dextrose)\s*$", "", n, flags=re.I)
    return n.strip()


def cms_evidence(rows: list, years=(2024, 2022)) -> dict:
    """match key -> units (latest, two years before), patients latest, main HCPCS per-unit payment and unit size."""
    out = {}
    for r in rows:
        k = key(cms_name(r.get("Gnrc_Name", "")), sep=r"[;/]| AND |,")
        if not k:
            continue
        d = out.setdefault(k, {"u_new": 0.0, "u_old": 0.0, "benes": 0.0, "main": None, "outlier": False})
        d["u_new"] += _num(r.get(f"Tot_Dsg_Unts_{years[0]}")) or 0
        d["u_old"] += _num(r.get(f"Tot_Dsg_Unts_{years[1]}")) or 0
        d["benes"] += _num(r.get(f"Tot_Benes_{years[0]}")) or 0
        cl = _num(r.get(f"Tot_Clms_{years[0]}")) or 0
        if cl and (d["main"] is None or cl > d["main"][0]):
            d["main"] = (cl, _num(r.get(f"Avg_Spndng_Per_Dsg_Unt_{years[0]}")), r.get("HCPCS_Desc", ""), r.get("HCPCS_Cd", ""))
        d["outlier"] |= str(r.get(f"Outlier_Flag_{years[0]}", "0")) == "1"
    return out


# ---------------------------------------------------------------- step 6: scoring

def band(v, five_min, three_min):
    if v is None:
        return None
    return 5 if v >= five_min else 3 if v >= three_min else 1


def score_row(sc: dict, w: dict) -> tuple:
    known = {c: s for c, s in sc.items() if s is not None}
    pts = sum(w[c] * s / 5 for c, s in known.items())
    miss = sum(w[c] for c in w if c not in known)
    cov = sum(w[c] for c in known) / sum(w.values())
    lo, hi = pts + miss * 1 / 5, pts + miss
    return round(lo, 1), round(cov, 2), round(lo, 1), round(hi, 1)   # score = low end: a missing field counts as 1


# ---------------------------------------------------------------- run all steps

PARENTERAL = r"INJECT|INTRAVENOUS|INTRAMUSCULAR|SUBCUTANEOUS|INTRATHECAL"


def orange_book_injectables(ob_zip) -> pd.DataFrame:
    """Every injectable approval in the full Orange Book file (RX and discontinued), with appl_key and match key."""
    import io
    import zipfile
    if not ob_zip or not Path(ob_zip).exists():
        return pd.DataFrame(columns=["k", "appl_key", "applicant_full_name", "ob_type", "rld", "te"])
    z = zipfile.ZipFile(ob_zip)
    t = pd.read_csv(io.BytesIO(z.read(next(x for x in z.namelist() if x.lower().endswith("products.txt")))), sep="~", dtype=str).fillna("")
    # Dec 15 fix: the Orange Book names many injectables by route only ("POWDER;INTRAVENOUS", "SOLUTION;INTRAMUSCULAR").
    # Reading only "INJECT" dropped 2,149 rows (334 ingredients), so dalbavancin and moxifloxacin had no reference.
    t = t[t["DF;Route"].str.upper().str.contains(PARENTERAL)]
    return pd.DataFrame({"k": t["Ingredient"].map(lambda x: key(x, sep=r";")), "appl_key": t["Appl_Type"] + t["Appl_No"].str.zfill(6),
                         "applicant_full_name": t["Applicant_Full_Name"], "ob_type": t["Type"], "rld": t["RLD"],
                         "te": t["TE_Code"] if "TE_Code" in t else ""})


def cms_units(path, years=(2024, 2022)) -> dict:
    """Part D or Medicaid by drug: match key -> units latest and two years before, spending per claim latest."""
    out = {}
    for r in partb_rows(path):
        if r.get("Mftr_Name", "Overall") != "Overall":
            continue
        k = key(r.get("Gnrc_Name", ""))
        if not k:
            continue
        d = out.setdefault(k, {"u_new": 0.0, "u_old": 0.0, "sp": 0.0, "cl": 0.0})
        d["u_new"] += _num(r.get(f"Tot_Dsg_Unts_{years[0]}")) or 0
        d["u_old"] += _num(r.get(f"Tot_Dsg_Unts_{years[1]}")) or 0
        d["sp"] += _num(r.get(f"Tot_Spndng_{years[0]}")) or 0
        d["cl"] += _num(r.get(f"Tot_Clms_{years[0]}")) or 0
    return out


LEGAL = {"INC", "LLC", "LTD", "LIMITED", "CORP", "CORPORATION", "CO", "COMPANY", "SA", "APS", "PLC", "GMBH", "AG", "SPA",
         "BV", "PVT", "PRIVATE", "LP", "AS", "AB", "SRL", "SL"}


def _norm(name) -> str:
    """'Hospira, Inc.' and 'HOSPIRA INC' and 'HOSPIRA' -> 'HOSPIRA'."""
    return "".join(w for w in re.sub(r"[^A-Z0-9 ]", " ", str(name).upper()).split() if w not in LEGAL)


def _iso(v) -> str:
    """'10/21/2026' -> '2026-10-21'; empty stays empty."""
    try:
        return pd.Timestamp(str(v)).date().isoformat() if str(v).strip() else ""
    except (ValueError, TypeError):
        return ""


def _days(a: str, b: str):
    try:
        return (pd.Timestamp(b) - pd.Timestamp(a)).days
    except (ValueError, TypeError):
        return None


def build(joined: dict, ctx: pd.DataFrame, cfg: dict, partb_csv, today: str, ob_zip=None, cms_files=None, ai_lookup=None) -> tuple:
    d = cfg["decision"]
    w = d["weights"]
    assert sum(w.values()) == 100, "decision weights must add up to 100"
    B = d["bands"]
    pkg, ms = joined["package"], joined["molecule_summary"]
    p = product_lines(pkg)
    ins = {k: _csv(v) for k, v in d["inputs"].items()}

    # step 1: scope
    cls_ok = p["therapeutic_classes"].fillna("").map(lambda s: any(c in s for c in d["scope"]["classes"]))
    p = p[cls_ok & p["format"].isin(d["scope"]["formats"])]

    cms = cms_evidence(partb_rows(partb_csv))
    cms_files = cms_files or {}
    fb = {"Medicaid": cms_units(cms_files.get("medicaid")), "Part D": cms_units(cms_files.get("partd"))}
    syn = d.get("synthetic") or {}
    fresh = d.get("freshness_days") or {}
    # AI results from the last AI run (name matches, shortage text): only checked answers are used
    ai = ai_lookup if ai_lookup is not None and len(ai_lookup) else pd.DataFrame(columns=["kind", "source_text", "result"])
    ai_names = {key(r.source_text): r.result for r in ai[ai.kind == "name"].itertuples()}
    ai_text = {r.source_text: json.loads(r.result) for r in ai[ai.kind == "presentation"].itertuples() if str(r.result).startswith("{")}
    all_keys = {key(x) for x in p["molecule"].dropna().unique()}

    def mk(name):                                   # input name -> engine match key (rule, then the checked AI match)
        k0 = key(name)
        return k0 if k0 in all_keys else key(ai_names.get(k0, "")) or k0

    # FDA shortage rows that are not linked by package code: format and amount from the text (rule, then AI)
    sf = joined.get("shortage_fda", pd.DataFrame())
    fda_text, fda_pk_date = {}, {}
    if len(sf):
        fda_pk_date = {r.package_ndc_642: _iso(r.update_date) for r in sf[sf.get("status_std", "") == "current"].itertuples() if r.package_ndc_642}
        cur = sf[(sf.get("status_std", "") == "current")]
        for r in cur.itertuples():
            pr = parse_presentation(r.presentation) or ai_text.get(r.presentation, {})
            if pr:
                fda_text.setdefault(key(getattr(r, "substance_names", "") or r.generic_name), []).append(
                    {**pr, "date": str(getattr(r, "update_date", "")), "via": "rule" if parse_presentation(r.presentation) else "AI"})
    ctx_by = {(r.molecule, r.dosage_form_group): r for r in ctx.itertuples()} if ctx is not None and len(ctx) else {}
    ms_by = {(r.molecule, r.dosage_form_group): r for r in ms.itertuples()}
    ob_k = orange_book_injectables(ob_zip)
    active_appls = set(pkg["appl_key"].fillna(""))
    ashp = {mk(r["drug"]): r for _, r in ins["ashp"].iterrows()} if len(ins["ashp"]) else {}
    viz = {mk(r["molecule"]): r["level"].strip().lower() for _, r in ins["vizient"].iterrows()} if len(ins["vizient"]) else {}
    contacts = {mk(r["molecule"]): r for _, r in ins["licensing_contacts"].iterrows()} if len(ins["licensing_contacts"]) else {}
    chan = ins["channel_fit"]
    cost = ins["unit_cost"]

    rows = []
    ob_date = pd.Timestamp(Path(ob_zip).stat().st_mtime, unit="s").date().isoformat() if ob_zip and Path(ob_zip).exists() else today
    ded = syn.get("deductions") or {}
    keep = 1 - sum(float(v) for k_, v in ded.items() if k_ != "medicaid_rebate" and k_ != "medicaid_share") \
        - float(ded.get("medicaid_rebate", 0)) * float(ded.get("medicaid_share", 0))
    for (mol, f, strength), g in p.groupby(["molecule", "format", "strength"]):
        k = key(mol)
        dfg = g["dosage_form_group"].mode().iat[0]
        m = ms_by.get((mol, dfg))
        c = ctx_by.get((mol, dfg))
        bars = str(getattr(c, "license_barriers", "") or "")
        lic_level = str(getattr(c, "license_level", "") or "")
        fam = p[(p.molecule == mol) & (p.format == f)]
        holders = sorted(set(fam.loc[fam.is_anda, "holder"].dropna()) - {""})
        obm = ob_k[ob_k.k == k] if len(ob_k) else ob_k
        has_ref = len(obm) > 0
        blocked = "Drug substance patent" in bars or "no generic approval before" in bars
        if d["scope"].get("generic_path") and (not has_ref or blocked):
            continue
        ev, sc, flags = {}, {}, []

        # demand stability and scale: CMS Part B first, then Medicaid, then Part D (all outpatient proxies)
        e = cms.get(k)
        alt = next(((nm, fb[nm][k]) for nm in ("Medicaid", "Part D") if k in fb[nm] and fb[nm][k]["u_old"] > 0), None)
        if e and e["u_old"] > 0:
            ratio = e["u_new"] / e["u_old"]
            ev["demand_stability"] = (round(ratio, 2), "CMS Medicare Part B by Drug, units 2024 vs 2022 (outpatient proxy)", "2024")
        elif alt:
            ratio = alt[1]["u_new"] / alt[1]["u_old"]
            ev["demand_stability"] = (round(ratio, 2), f"CMS {alt[0]} by Drug, units 2024 vs 2022 (fallback, outpatient proxy)", "2024")
        else:
            ratio = None
            ev["demand_stability"] = (None, "no CMS Part B, Medicaid or Part D units", "")
        sc["demand_stability"] = band(ratio, B["demand_stability"]["five_min"], B["demand_stability"]["three_min"])
        if k in viz and viz[k] in B["vizient_levels"]:
            ev["scale"] = (viz[k], "Vizient Essential Medications List, Jan 2026 (public PDF; volume group from IQVIA)", "2026-01")
            sc["scale"] = B["vizient_levels"][viz[k]]
        elif e and e["benes"] > 0:
            ev["scale"] = (int(e["benes"]), "CMS Medicare Part B patients, 2024 (outpatient proxy)", "2024")
            sc["scale"] = band(e["benes"], B["scale"]["five_min"], B["scale"]["three_min"])
        else:
            ev["scale"], sc["scale"] = (None, "no Vizient level, no CMS patients", ""), None

        # price signal: Part B payment per HCPCS unit x amount in one vial or bag; fallback Medicaid paid per claim
        a = g["amt"].dropna().median() if g["amt"].notna().any() else None
        au = g["amt_unit"].mode().iat[0] if len(g) else ""
        price, psrc = None, ""
        if e and e["main"] and e["main"][1]:
            hn, hu = hcpcs_unit(e["main"][2])
            if a and hn and au == hu:
                price = round(e["main"][1] * a / hn, 2)
                psrc = f"Medicare Part B paid per unit, HCPCS {e['main'][3]}, 2024, times the amount in one container (proxy)"
            elif a and hn:
                flags.append(f"units differ: strength in {au}, HCPCS {e['main'][3]} in {hu}")
            if e["outlier"]:
                flags.append("CMS marks a price outlier for this drug")
        if price is None:
            mc = next(((nm, fb[nm][k]) for nm in ("Medicaid", "Part D") if k in fb[nm] and fb[nm][k]["cl"] > 0 and fb[nm][k]["sp"] > 0), None)
            if mc:
                price = round(mc[1]["sp"] / mc[1]["cl"], 2)
                psrc = f"CMS {mc[0]} paid per claim, 2024 (fallback; a claim can hold more than one vial or bag)"
                flags.append("price is per claim, not per container")
        uc = cost[(cost.get("molecule", pd.Series(dtype=str)).map(key) == k) & (cost.get("format", pd.Series(dtype=str)) == f)] if len(cost) else cost
        real_cost = float(uc.iloc[0]["unit_cost_usd"]) if len(uc) and str(uc.iloc[0]["unit_cost_usd"]).strip() else None
        unit_cost = real_cost if real_cost is not None else (syn.get("unit_cost_usd") or {}).get(f)
        if real_cost is not None and price and B["margin"]["five_min"] is not None:
            marg = (price * keep - real_cost) / (price * keep)
            ev["price_signal"] = (round(marg, 2), "contribution margin from the team's unit cost", today)
            sc["price_signal"] = band(marg, B["margin"]["five_min"], B["margin"]["three_min"])
        elif price is not None:
            ev["price_signal"] = (price, psrc, "2024")
            sc["price_signal"] = band(price, B["price_signal"]["five_min"], B["price_signal"]["three_min"])
        else:
            ev["price_signal"], sc["price_signal"] = (None, "no price per vial or bag", ""), None
        # margin check (Role 4, Stage A): net revenue after channel fees; pass at the floor, else fail; pending with no price
        if price and unit_cost is not None:
            net = price * keep
            margin = round((net - float(unit_cost)) / net, 2)
            margin_result = "pass" if margin >= float(syn.get("margin_floor", 0.20)) else "fail"
        else:
            margin, margin_result = None, "pending"
        margin_basis = "" if unit_cost is None else ("team unit cost" if real_cost is not None else "SYNTHETIC unit cost")

        # entry gap: active generic holders, same format
        n = len(holders)
        ev["entry_gap"] = (n, "NDC packages (ANDA) by Orange Book holder, same molecule and format", today)
        sc["entry_gap"] = B["entry_gap"]["zero_holders_score"] if n == 0 else 5 if n <= B["entry_gap"]["five_max"] else 3 if n <= B["entry_gap"]["three_max"] else 1

        # shortage signal: FDA (this line's packages, or the shortage text for this format and amount) and ASHP
        fda_pk = (g["fda_status_std"].fillna("") == "current").any() if "fda_status_std" in g else False
        fda_tx = [x for x in fda_text.get(k, []) if (x["format"] == f or (x["format"] == "vial?" and f in ("vial", "powder vial"))) and (a is None or abs(x["amount"] - a) < 1e-6)]
        fda = bool(fda_pk or fda_tx)
        fda_mol = str(getattr(m, "on_fda_list", "")).upper() == "TRUE"
        if fda_mol and not fda:
            flags.append("FDA shortage for this drug, but not for this format and amount")
        ar = ashp.get(k)
        on_ashp = ar is not None
        fda_date = max([_iso(x["date"]) for x in fda_tx] + [fda_pk_date[x] for x in g["package_ndc_642"] if x in fda_pk_date], default="")
        sh_date = str(ar["ashp_update_date"]) if on_ashp else fda_date
        ev["shortage_signal"] = ("FDA" * fda + (" and " if fda and on_ashp else "") + "ASHP" * on_ashp or "neither",
                                 "FDA shortage list (package code, or the shortage text" + (", read by the AI" if any(x["via"] == "AI" for x in fda_tx) else "")
                                 + "); ASHP current shortages list, read in a browser", sh_date)
        sc["shortage_signal"] = 5 if fda and n <= B["shortage_signal"]["fda_max_holders"] else 3 if (fda or on_ashp) else 1
        if on_ashp and (_days(str(ar["ashp_update_date"]), today) or 0) > fresh.get("ashp", 90):
            flags.append(f"ASHP entry not revised for more than {fresh.get('ashp', 90)} days")

        # licensing: an Orange Book generic holder with NO active listing for this drug at all (stricter, Dec 15)
        mp = p[p.molecule == mol]
        active_holders = {_norm(h) for col in ("holder", "application_holder", "company", "labeler_name") if col in mp for h in mp[col].dropna()} - {""}
        dormant = sorted({h for h, ap in zip(obm.get("applicant_full_name", []), obm.get("appl_key", []))
                          if str(ap).startswith("A") and ap not in active_appls and _norm(h) not in active_holders} - {""}) if len(obm) else []
        ct = contacts.get(k)
        said = str(ct.get("open_to_partner", "")).lower() if ct is not None else ""
        if said in ("yes", "true", "1"):
            ev["licensing"], sc["licensing"] = (ct.get("holder", ""), "holder not marketing, open to a partner (team contact)", str(ct.get("contacted_on", ""))), 5
        elif dormant:
            nd = len(dormant)
            sc["licensing"] = 5 if nd >= syn.get("licensing_many_holders", 8) else 3 if nd >= syn.get("licensing_some_holders", 2) else 1
            ev["licensing"] = ("; ".join(dormant[:3]) + (f" (+{nd - 3})" if nd > 3 else ""),
                               f"{nd} ANDA holder(s) with no active listing for this drug (Orange Book vs NDC). "
                               "Openness to license: SYNTHETIC, more holders = more likely one says yes; not contacted", ob_date)
        else:
            ev["licensing"], sc["licensing"] = ("", "no ANDA holder found that has left this drug", ob_date), 1
        if said in ("no", "false", "0") and sc["licensing"] > 1:
            sc["licensing"] = 3 if len(dormant) > 1 else 1
        if lic_level == "medium" and sc["licensing"] > 3:
            sc["licensing"] = 3
            flags.append("licensing capped at 3: a medium license barrier (" + bars.split(";")[0] + ")")

        # channel fit: Role 4 agent answers (team input) first; else SYNTHETIC answers from public signals
        ch = chan[(chan.get("molecule", pd.Series(dtype=str)).map(mk) == k) & (chan.get("format", pd.Series(dtype=str)) == f)] if len(chan) else chan
        if len(ch):
            qs = [float(ch.iloc[0][q]) for q in ("q1", "q2", "q3", "q4") if str(ch.iloc[0].get(q, "")).strip()]
            r = channel_rating(qs)
            cf = None if r is None else round(r, 2)
            ev["channel_fit"] = (cf, f"Role 4 agent, Stage A ({len(qs)} of 4 answered): {ch.iloc[0].get('source_note', '')}", str(ch.iloc[0].get("checked_date", "")))
        else:
            q1 = 5 if (fda or on_ashp) else 3      # a current shortage: hospitals look for a backup supplier
            q2 = 3                                  # team base assumption: some volume is already committed
            q3 = 5 if k in viz else 3               # on the Vizient hospital list: used in hospitals
            cf = round((q1 + q2 + q3) / 3, 2)
            ev["channel_fit"] = (cf, f"SYNTHETIC (3 of 4): first route {q1} (shortage), committed volume {q2} (team assumption), "
                                     f"care setting {q3} (Vizient hospital list); format trend not answered", today)
        sc["channel_fit"] = cf

        # step 4: checks (units, dates, conflicts)
        if str(getattr(m, "holder_conflict", "") or ""):
            flags.append("sources disagree on a holder")
        if fda and not on_ashp and len(ins["ashp"]):
            flags.append("on the FDA list but not on the ASHP list")
        for cr, (_, _, dt) in ev.items():
            if dt and len(dt) >= 4 and dt[:4].isdigit() and int(dt[:4]) < int(today[:4]) - fresh.get("max_years", 3):
                flags.append(f"{NAMES[cr]}: evidence from {dt[:4]}, older than {fresh.get('max_years', 3)} years")
            if dt and len(dt) == 10 and dt > today:
                flags.append(f"{NAMES[cr]}: date {dt} is in the future")
        pts, cov, lo, hi = score_row(sc, w)

        # step 5: cutoffs
        hard = "DEA Schedule II" in bars or "Radioactive" in bars
        cut = {"generic_path_open": not blocked, "no_hard_permit": not hard,
               "coverage_min": cov >= next(x.get("min", 0) for x in d["cutoffs"] if x["id"] == "coverage_min"),
               "margin_floor": margin_result != "fail"}
        row = {"line_id": f"{mol}|{f}|{strength}", "molecule": mol, "format": f, "strength": strength, "dosage_form_group": dfg,
               "n_packages": len(g), "generic_holders": "; ".join(holders), "te_rating": te_rating(obm), "score": pts, "coverage": cov, "score_low": lo, "score_high": hi,
               "passes_cutoffs": all(cut.values()), "cutoffs_failed": "; ".join(x for x, ok in cut.items() if not ok),
               "margin": "" if margin is None else margin, "margin_result": margin_result, "margin_basis": margin_basis,
               "check_flags": "; ".join(dict.fromkeys(flags)), "run_date": today}
        for cr in CRIT:
            v, src, dt = ev[cr]
            row[f"{cr}_value"] = "" if v is None else v
            row[f"{cr}_score"] = "" if sc[cr] is None else sc[cr]
            row[f"{cr}_source"] = src
            row[f"{cr}_date"] = dt
        rows.append(row)

    lines = pd.DataFrame(rows)
    if lines.empty:
        return lines, pd.DataFrame([{"run_date": today, "decision": "No product line in scope"}])
    lines = lines.sort_values(["passes_cutoffs", "score", "coverage", "molecule"], ascending=[False, False, False, True]).reset_index(drop=True)
    lines["rank"] = range(1, len(lines) + 1)
    return lines, recommend(lines, d, today, ins["approvals"])


def recommend(lines: pd.DataFrame, d: dict, today: str, log: pd.DataFrame) -> pd.DataFrame:
    ok = lines[lines.passes_cutoffs]
    rh = rules_hash(d)
    base_row = {"run_date": today, "rules_hash": rh, "lines_in_scope": len(lines), "lines_passing_cutoffs": len(ok),
                "market_size": d["labels"]["market_size"], "cms_label": d["labels"]["cms"]}
    if ok.empty:
        return pd.DataFrame([{**base_row, "decision": "No product line passes the cutoffs", "reason_rule": ""}])
    t = ok.iloc[0]
    other = ok[(ok.molecule != t.molecule) | (ok.format != t.format)]      # the next different product, not another size
    s = other.iloc[0] if len(other) else None
    if t.coverage < d["decision"]["min_coverage"]:
        dec = "Not enough data"
    elif s is not None and d["decision"].get("clear_lead") and t.score_low <= s.score_high:
        dec = "Recommend with caution"
    else:
        dec = "Recommend"
    best = sorted(((float(t[f"{c}_score"]), c) for c in CRIT if t[f"{c}_score"] != ""), reverse=True)
    missing = [NAMES[c] for c in CRIT if t[f"{c}_score"] == ""]
    reason = (f"{base(t.molecule).title()} {t.format}, {t.strength}: {t.score} of 100 points (range {t.score_low} to {t.score_high}), "
              f"data coverage {round(t.coverage * 100)}%. Strongest: {', '.join(NAMES[c] for _, c in best[:2])}. "
              + (f"Missing: {', '.join(missing)}. " if missing else "")
              + (f"Next: {base(s.molecule).title()} {s.format} at {s.score} ({s.score_low} to {s.score_high})." if s is not None else ""))
    appr = log[log.get("line_id", pd.Series(dtype=str)) == t.line_id].tail(1) if len(log) else log
    return pd.DataFrame([{**base_row, "decision": dec, "top_line": t.line_id, "top_score": t.score, "top_coverage": t.coverage,
                          "second_line": "" if s is None else s.line_id, "reason_rule": reason, "reason_ai": "",
                          "approval": "" if not len(appr) else f"{appr.iloc[0].get('decision', '')} by {appr.iloc[0].get('by', '')} on "
                                                                 f"{appr.iloc[0].get('date', '')}: {appr.iloc[0].get('why', '')}"}])


# ---------------------------------------------------------------- jobs for the AI run (engine/analyst_run.py)

AI_COLUMNS = ["kind", "source_text", "result", "checked", "model", "run_date"]


def ai_jobs(molecules, shortage_fda: pd.DataFrame, cfg: dict) -> tuple:
    """What the rules could not do: input names with no rule match, and current anti-infective shortage texts that are
    not linked by package code and that the rules cannot read."""
    d = cfg["decision"]
    keys = {key(m) for m in molecules}
    names = []
    for nm, col in (("ashp", "drug"), ("vizient", "molecule"), ("licensing_contacts", "molecule"), ("channel_fit", "molecule")):
        t = _csv(d["inputs"][nm])
        names += [x for x in t.get(col, []) if x and key(x) not in keys]
    texts = []
    if shortage_fda is not None and len(shortage_fda):
        s = shortage_fda.fillna("")
        s = s[(s.get("status_std", "") == "current") & (s.get("match_method", "") != "package_code")
              & s.get("therapeutic_classes", pd.Series("", index=s.index)).str.contains("|".join(d["scope"]["classes"]))]
        s = s[s["presentation"].str.contains("Inject", case=False)]
        texts = [t for t in s["presentation"].unique() if t and not parse_presentation(t)]
    return sorted(set(names)), sorted(set(texts))


def ai_lookup_hash(t: pd.DataFrame) -> str:
    if t is None or not len(t):
        return ""
    return hashlib.sha256(t.sort_values(["kind", "source_text"])[["kind", "source_text", "result"]].to_csv(index=False).encode()).hexdigest()[:12]
