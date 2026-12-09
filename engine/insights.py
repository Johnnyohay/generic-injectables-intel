"""Dec 8 insights per drug group (molecule + dosage_form_group):
- supply_label / supply_detail: supply chain challenges or improvements, from the data;
- launch_potential / launch_potential_why: a rule-based rank (config rules.yaml), NOT a business score.
Every part names the column it comes from."""
from datetime import date

import pandas as pd

KEYS = ["molecule", "dosage_form_group"]


def _months_ago(today: str, months: int) -> str:
    return (pd.Timestamp(today) - pd.DateOffset(months=months)).strftime("%Y-%m-%d")


def shortage_facts(shortage: pd.DataFrame, links: pd.DataFrame, pv: pd.DataFrame, reasons: dict) -> pd.DataFrame:
    """One row per drug group: what the linked FDA shortage records say (all statuses)."""
    cols = KEYS + ["demand_records", "reasons", "discontinuing", "resolved", "unavailable"]
    if shortage is None or shortage.empty or links is None or links.empty:
        return pd.DataFrame(columns=cols)
    sh = shortage.copy()
    for c in ("shortage_reason", "discontinued_date", "resolved_note", "company_name"):
        if c not in sh:
            sh[c] = ""
    sh = sh.fillna("")
    x = links[["shortage_row", "package_ndc_642"]].merge(sh.drop(columns=["package_ndc_642"], errors="ignore"), on="shortage_row").merge(
        pv.assign(molecule=pv.substance_names)[["package_ndc_642"] + KEYS].drop_duplicates(), on="package_ndc_642")
    x["cause"] = x.shortage_reason.map(lambda r: reasons.get(r, r.lower()) if r else "")
    out = []
    for k, g in x.groupby(KEYS):
        g = g.drop_duplicates("shortage_row")
        cur = g[g.status_std == "current"]
        disc = g[g.status_std == "discontinuing"]
        res = g[g.status_std == "resolved"]
        out.append({
            "molecule": k[0], "dosage_form_group": k[1],
            "demand_records": int((cur.cause == "demand increase").sum()),
            "reasons": sorted({c for c in cur.cause if c and c != "demand increase"}),
            "discontinuing": sorted({(f"{r.company_name}" + (f" ({r.discontinued_date})" if r.discontinued_date else "")).strip()
                                     for r in disc.itertuples()}),
            "resolved": sorted({r.update_date for r in res.itertuples() if r.update_date}),
            "unavailable": int(cur.availability_std.isin(["unavailable", "limited"]).sum()),
        })
    return pd.DataFrame(out, columns=cols)


def add(g: pd.DataFrame, facts: pd.DataFrame, cfg: dict, today: str, newest_generic: pd.Series = None) -> tuple:
    """Adds supply_label, supply_detail, shortage_demand_records, shortage_causes,
    launch_potential, launch_potential_why. Returns (g, holders_average)."""
    sup = cfg["rules"].get("supply", {})
    lp = cfg["rules"].get("launch_potential", {})
    g = g.merge(facts, on=KEYS, how="left")
    for c in ("reasons", "discontinuing", "resolved"):
        g[c] = g[c].map(lambda v: v if isinstance(v, list) else [])
    for c in ("demand_records", "unavailable"):
        g[c] = g[c].fillna(0).astype(int)
    new_since = _months_ago(today, sup.get("new_supplier_months", 12))

    labels, details = [], []
    for r in g.itertuples():
        bad, good = [], []
        if r.discontinuing:
            bad.append("discontinuing: " + ", ".join(r.discontinuing))           # shortage_fda.status = To Be Discontinued
        for c in r.reasons:
            bad.append("shortage cause: " + c)                                     # shortage_fda.shortage_reason
        if r.unavailable:
            bad.append(f"{r.unavailable} shortage record(s) unavailable or limited")  # shortage_fda.availability
        if r.n_holders == 1:
            bad.append("single generic source")                                    # molecule_summary.n_holders
        if r.resolved:
            good.append("shortage resolved " + max(r.resolved))                   # shortage_fda.status = Resolved
        if r.newest_appl_approval and r.newest_appl_approval >= new_since:
            good.append("new generic supplier approved " + r.newest_appl_approval)  # Drugs@FDA approval date
        label = ("supply challenge, improving" if bad and good else "supply challenge" if bad
                 else "supply improving" if good else "")
        labels.append(label)
        details.append("; ".join(bad + good))
    g["supply_label"], g["supply_detail"] = labels, details
    g["shortage_demand_records"] = g.demand_records
    g["shortage_causes"] = g.reasons.map(lambda v: "; ".join(v))

    with_generic = g[g.n_holders >= 1]
    avg = round(float(with_generic.n_holders.mean()), 2) if len(with_generic) else 0.0
    simple = set(lp.get("simple_forms", []))
    scores, whys = [], []
    for r in g.itertuples():
        pts, why = 0, []
        if r.demand_records > 0:
            pts += lp.get("demand_shortage", 4); why.append(f"{lp.get('demand_shortage', 4)} pts: shortage, reason demand increase")
        elif r.on_fda_list:
            pts += lp.get("other_shortage", 2); why.append(f"{lp.get('other_shortage', 2)} pts: on FDA shortage list (not demand)")
        if 1 <= r.n_holders < avg:
            pts += lp.get("holders_below_average", 2); why.append(f"{lp.get('holders_below_average', 2)} pts: {r.n_holders} holder(s), below average {avg}")
        if r.n_holders >= 1 and int(r.appls_approved_recent) == 0:
            pts += lp.get("no_recent_generic_approval", 1); why.append(f"{lp.get('no_recent_generic_approval', 1)} pts: no new generic approval in 24 months")
        if r.dosage_form_group in simple:
            pts += lp.get("simple_form", 1); why.append(f"{lp.get('simple_form', 1)} pts: simple form")
        scores.append(pts); whys.append("; ".join(why))
    g["launch_potential"], g["launch_potential_why"] = scores, whys
    g["holders_average"] = avg
    g = g.drop(columns=["demand_records", "reasons", "discontinuing", "resolved", "unavailable"])
    return g, avg
