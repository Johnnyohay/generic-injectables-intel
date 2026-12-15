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
    elif du not in ("", "1"):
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
    return p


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


def cms_evidence(rows: list, years=(2024, 2022)) -> dict:
    """match key -> units (latest, two years before), patients latest, main HCPCS per-unit payment and unit size."""
    out = {}
    for r in rows:
        k = key(r.get("Gnrc_Name", ""), sep=r"[;/]| AND |,")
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

def orange_book_injectables(ob_zip) -> pd.DataFrame:
    """Every injectable approval in the full Orange Book file (RX and discontinued), with appl_key and match key."""
    import io
    import zipfile
    if not ob_zip or not Path(ob_zip).exists():
        return pd.DataFrame(columns=["k", "appl_key", "applicant_full_name", "ob_type", "rld"])
    z = zipfile.ZipFile(ob_zip)
    t = pd.read_csv(io.BytesIO(z.read(next(x for x in z.namelist() if x.lower().endswith("products.txt")))), sep="~", dtype=str).fillna("")
    t = t[t["DF;Route"].str.upper().str.contains("INJECT")]
    return pd.DataFrame({"k": t["Ingredient"].map(lambda x: key(x, sep=r";")), "appl_key": t["Appl_Type"] + t["Appl_No"].str.zfill(6),
                         "applicant_full_name": t["Applicant_Full_Name"], "ob_type": t["Type"], "rld": t["RLD"]})


def build(joined: dict, ctx: pd.DataFrame, cfg: dict, partb_csv, today: str, ob_zip=None) -> tuple:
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
    ctx_by = {(r.molecule, r.dosage_form_group): r for r in ctx.itertuples()} if ctx is not None and len(ctx) else {}
    ms_by = {(r.molecule, r.dosage_form_group): r for r in ms.itertuples()}
    ob_k = orange_book_injectables(ob_zip)
    active_appls = set(pkg["appl_key"].fillna(""))
    ashp = {key(x) for x in ins["ashp"].get("drug", [])} if len(ins["ashp"]) else set()
    viz = {key(r["molecule"]): r["level"].strip().lower() for _, r in ins["vizient"].iterrows()} if len(ins["vizient"]) else {}
    contacts = {key(r["molecule"]): r for _, r in ins["licensing_contacts"].iterrows()} if len(ins["licensing_contacts"]) else {}
    chan = ins["channel_fit"]
    cost = ins["unit_cost"]

    rows = []
    for (mol, f, strength), g in p.groupby(["molecule", "format", "strength"]):
        k = key(mol)
        dfg = g["dosage_form_group"].mode().iat[0]
        m = ms_by.get((mol, dfg))
        c = ctx_by.get((mol, dfg))
        bars = str(getattr(c, "license_barriers", "") or "")
        fam = p[(p.molecule == mol) & (p.format == f)]
        holders = sorted(set(fam.loc[fam.is_anda, "holder"].dropna()) - {""})
        obm = ob_k[ob_k.k == k] if len(ob_k) else ob_k
        has_ref = len(obm) > 0
        blocked = "Drug substance patent" in bars or "no generic approval before" in bars
        if d["scope"].get("generic_path") and (not has_ref or blocked):
            continue
        ev, sc, flags = {}, {}, []

        # demand stability and scale (CMS outpatient proxy)
        e = cms.get(k)
        yr = "CMS Medicare Part B by Drug, 2024 vs 2022 (outpatient proxy)"
        if e and e["u_old"] > 0:
            ratio = e["u_new"] / e["u_old"]
            ev["demand_stability"] = (round(ratio, 2), yr)
            sc["demand_stability"] = band(ratio, **{k2: B["demand_stability"][k2] for k2 in ("five_min", "three_min")})
        else:
            ev["demand_stability"], sc["demand_stability"] = (None, "no CMS Part B units"), None
        if k in viz and viz[k] in B["vizient_levels"]:
            ev["scale"] = (viz[k], "Vizient Essential Medications List (team input)")
            sc["scale"] = B["vizient_levels"][viz[k]]
        elif e and e["benes"] > 0:
            ev["scale"] = (int(e["benes"]), "CMS Medicare Part B patients, 2024 (outpatient proxy)")
            sc["scale"] = band(e["benes"], B["scale"]["five_min"], B["scale"]["three_min"])
        else:
            ev["scale"], sc["scale"] = (None, "no Vizient level, no CMS patients"), None

        # price signal: Part B payment per HCPCS unit x units in one vial or bag
        a, au = g["amt"].dropna().median() if g["amt"].notna().any() else None, (g["amt_unit"].mode().iat[0] if len(g) else "")
        price = None
        if e and e["main"] and e["main"][1]:
            hn, hu = hcpcs_unit(e["main"][2])
            if a and hn and au == hu:
                price = round(e["main"][1] * a / hn, 2)
            elif a and hn:
                flags.append(f"units differ: strength in {au}, HCPCS {e['main'][3]} in {hu}")
            if e["outlier"]:
                flags.append("CMS marks a price outlier for this drug")
        uc = cost[(cost.get("molecule", pd.Series(dtype=str)).map(key) == k) & (cost.get("format", pd.Series(dtype=str)) == f)] if len(cost) else cost
        if len(uc) and price and B["margin"]["five_min"] is not None:
            marg = (price - float(uc.iloc[0]["unit_cost_usd"])) / price
            ev["price_signal"] = (round(marg, 2), "margin from Stage A unit cost")
            sc["price_signal"] = band(marg, B["margin"]["five_min"], B["margin"]["three_min"])
        elif price is not None:
            ev["price_signal"] = (price, f"Medicare Part B paid per unit, HCPCS {e['main'][3]}, 2024, times units per container (proxy)")
            sc["price_signal"] = band(price, B["price_signal"]["five_min"], B["price_signal"]["three_min"])
        else:
            ev["price_signal"], sc["price_signal"] = (None, "no price per vial or bag"), None

        # entry gap: active generic holders, same format
        n = len(holders)
        ev["entry_gap"] = (n, "NDC packages (ANDA) by Orange Book holder, same molecule and format")
        sc["entry_gap"] = B["entry_gap"]["zero_holders_score"] if n == 0 else 5 if n <= B["entry_gap"]["five_max"] else 3 if n <= B["entry_gap"]["three_max"] else 1

        # shortage signal: FDA and ASHP
        fda = str(getattr(m, "on_fda_list", "")).upper() == "TRUE"
        on_ashp = k in ashp
        ev["shortage_signal"] = ("FDA" * fda + (" and " if fda and on_ashp else "") + "ASHP" * on_ashp or "neither",
                                 "FDA shortage list; ASHP (team input)" + ("" if len(ins["ashp"]) else ": ASHP file empty"))
        sc["shortage_signal"] = 5 if fda and n <= B["shortage_signal"]["fda_max_holders"] else 3 if (fda or on_ashp) else 1

        # licensing: Orange Book holder not marketing (approval with no active NDC listing)
        dormant = sorted(set(obm.loc[~obm["appl_key"].isin(active_appls), "applicant_full_name"].dropna()) - {""}) if len(obm) else []
        ct = contacts.get(k)
        if ct is not None and str(ct.get("open_to_partner", "")).lower() in ("yes", "true", "1"):
            ev["licensing"], sc["licensing"] = (ct.get("holder", ""), "holder not marketing, open to a partner (team contact)"), 5
        elif dormant:
            ev["licensing"], sc["licensing"] = ("; ".join(dormant[:3]), "Orange Book approval with no active NDC listing; not contacted"), 3
        else:
            ev["licensing"], sc["licensing"] = ("", "no holder found that is not marketing"), 1

        # channel fit: Role 4 agent, Stage A (team input)
        ch = chan[(chan.get("molecule", pd.Series(dtype=str)).map(key) == k) & (chan.get("format", pd.Series(dtype=str)) == f)] if len(chan) else chan
        if len(ch):
            qs = [float(ch.iloc[0][q]) for q in ("q1", "q2", "q3", "q4") if str(ch.iloc[0].get(q, "")).strip()]
            ev["channel_fit"], sc["channel_fit"] = (round(sum(qs) / len(qs), 2), "Role 4 agent, Stage A"), round(sum(qs) / len(qs), 2)
        else:
            ev["channel_fit"], sc["channel_fit"] = (None, "Stage A not run yet"), None

        # step 4: checks
        if str(getattr(m, "holder_conflict", "") or ""):
            flags.append("sources disagree on a holder")
        if fda and not on_ashp and len(ins["ashp"]):
            flags.append("on the FDA list but not in the ASHP file")
        pts, cov, lo, hi = score_row(sc, w)

        # step 5: cutoffs
        hard = "DEA Schedule II" in bars or "Radioactive" in bars
        cut = {"generic_path_open": not blocked, "no_hard_permit": not hard,
               "coverage_min": cov >= next(x.get("min", 0) for x in d["cutoffs"] if x["id"] == "coverage_min")}
        row = {"line_id": f"{mol}|{f}|{strength}", "molecule": mol, "format": f, "strength": strength, "dosage_form_group": dfg,
               "n_packages": len(g), "generic_holders": "; ".join(holders), "score": pts, "coverage": cov, "score_low": lo, "score_high": hi,
               "passes_cutoffs": all(cut.values()), "cutoffs_failed": "; ".join(x for x, ok in cut.items() if not ok),
               "check_flags": "; ".join(flags), "run_date": today}
        for cr in CRIT:
            v, src = ev[cr]
            row[f"{cr}_value"] = "" if v is None else v
            row[f"{cr}_score"] = "" if sc[cr] is None else sc[cr]
            row[f"{cr}_source"] = src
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
