"""Insights per drug group (molecule + dosage_form_group):
- supply_label / supply_detail: supply chain challenges or improvements, from the data;
- shortage_driver, trend, trend_detail (Dec 9): a shortage says a need or a flow is changing; the
  trend says where it is going next (gap still open, supply leaving, or rivals already entered);
- launch_potential / launch_potential_why: a rule-based rank (config rules.yaml), NOT a business score.
Every part names the column it comes from."""
from datetime import date

import pandas as pd

KEYS = ["molecule", "dosage_form_group"]


def _months_ago(today: str, months: int) -> str:
    return (pd.Timestamp(today) - pd.DateOffset(months=months)).strftime("%Y-%m-%d")


def iso(d) -> str:
    """FDA shortage dates are MM/DD/YYYY; Drugs@FDA dates are YYYY-MM-DD. Returns YYYY-MM-DD or ''."""
    d = str(d or "").strip()
    if len(d) == 10 and d[2] == "/" and d[5] == "/":
        return f"{d[6:]}-{d[:2]}-{d[3:5]}"
    return d[:10] if len(d) >= 10 and d[4] == "-" else ""


NOT_SUPPLY = {"demand increase", "other reason", ""}


def shortage_facts(shortage: pd.DataFrame, links: pd.DataFrame, pv: pd.DataFrame, reasons: dict,
                   today: str = None, leaving_months: int = 12) -> pd.DataFrame:
    """One row per drug group: what the linked FDA shortage records say (all statuses).
    first_posted: earliest initial_posting_date of the CURRENT records (when FDA first posted them).
    leaving: a "To Be Discontinued" record, or a discontinued_date in the last leaving_months."""
    cols = KEYS + ["demand_records", "reasons", "discontinuing", "resolved", "unavailable", "first_posted", "leaving"]
    if shortage is None or shortage.empty or links is None or links.empty:
        return pd.DataFrame(columns=cols)
    sh = shortage.copy()
    for c in ("shortage_reason", "discontinued_date", "resolved_note", "company_name", "initial_posting_date"):
        if c not in sh:
            sh[c] = ""
    sh = sh.fillna("")
    x = links[["shortage_row", "package_ndc_642"]].merge(sh.drop(columns=["package_ndc_642"], errors="ignore"), on="shortage_row").merge(
        pv.assign(molecule=pv.ingredient_key if "ingredient_key" in pv else pv.substance_names)[["package_ndc_642"] + KEYS].drop_duplicates(), on="package_ndc_642")
    x["cause"] = x.shortage_reason.map(lambda r: reasons.get(r, r.lower()) if r else "")
    since = _months_ago(today or date.today().isoformat(), leaving_months)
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
            "first_posted": min([d for d in cur.initial_posting_date.map(iso) if d] or [""]),
            "leaving": bool(len(disc)) or any(iso(d) >= since for d in g.discontinued_date if iso(d)),
        })
    return pd.DataFrame(out, columns=cols)


def entry_flow(entries: pd.DataFrame, first_posted: str, today: str, months: int = 24) -> dict:
    """Generic approvals of one drug group: how many came after the shortage was first posted, and
    the last `months` against the `months` before (Drugs@FDA original approval date)."""
    if entries is None or entries.empty:
        return {"since": [], "last": 0, "prev": 0}
    e = entries[entries.approval_date.astype(str) != ""].drop_duplicates("appl_key")
    a, b = _months_ago(today, months), _months_ago(today, 2 * months)
    since = e[e.approval_date > first_posted] if first_posted else e.iloc[0:0]
    return {"since": sorted(zip(since.approval_date, since.holder, since.appl_key)),
            "last": int((e.approval_date > a).sum()),
            "prev": int(((e.approval_date <= a) & (e.approval_date > b)).sum())}


def add(g: pd.DataFrame, facts: pd.DataFrame, cfg: dict, today: str, entries: pd.DataFrame = None) -> tuple:
    """Adds supply_label, supply_detail, shortage_demand_records, shortage_causes, shortage_first_posted,
    shortage_driver, trend, trend_detail, launch_potential, launch_potential_why. Returns (g, holders_average).
    entries: one row per generic application of a group: KEYS + appl_key, approval_date, holder."""
    sup = cfg["rules"].get("supply", {})
    lp = cfg["rules"].get("launch_potential", {})
    g = g.merge(facts, on=KEYS, how="left")
    # Owner decision Dec 9 (6b): the score counts RX holders only (Orange Book type RX); DISCN is shown apart.
    hx = g["n_holders_rx"] if "n_holders_rx" in g else g["n_holders"]
    g = g.assign(hrx_score=hx.fillna(0).astype(int))
    for c in ("reasons", "discontinuing", "resolved"):
        g[c] = g[c].map(lambda v: v if isinstance(v, list) else [])
    for c in ("demand_records", "unavailable"):
        g[c] = g[c].fillna(0).astype(int)
    g["first_posted"] = g["first_posted"].fillna("")
    g["leaving"] = g["leaving"].fillna(False).astype(bool)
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
        if r.hrx_score == 1:
            bad.append("single generic RX holder")                                 # molecule_summary.n_holders_rx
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

    with_generic = g[g.hrx_score >= 1]
    avg = round(float(with_generic.hrx_score.mean()), 2) if len(with_generic) else 0.0
    simple = set(lp.get("simple_forms", []))
    months = int(lp.get("trend_months", 24))
    by_group = {k: e for k, e in entries.groupby(KEYS)} if entries is not None and not entries.empty else {}
    scores, whys, drivers, trends, tdetails = [], [], [], [], []
    for r in g.itertuples():
        pts, why, tr = 0, [], []
        flow = entry_flow(by_group.get((r.molecule, r.dosage_form_group)), r.first_posted, today, months)
        on_list = bool(r.on_fda_list)
        supply = [c for c in r.reasons if c not in NOT_SUPPLY]
        driver = ""
        if on_list:   # shortage_fda.shortage_reason, current records
            driver = " + ".join([x for x, ok in (("supply", supply), ("demand", r.demand_records > 0)) if ok]) or "unknown"
        drivers.append(driver)
        # 1. Change: a shortage says a need or a flow is changing (any cause).
        if on_list:
            n = lp.get("shortage_change", 2); pts += n
            why.append(f"{n} pts: on FDA shortage list, driver {driver}")
            # 2. Gap still open: no generic approval since FDA first posted the shortage.
            if not flow["since"]:
                n = lp.get("gap_open", 2); pts += n
                why.append(f"{n} pts: no new generic approval since the shortage was posted {r.first_posted or 'date unknown'}")
                tr.append(f"gap still open since {r.first_posted}" if r.first_posted else "gap still open")
            else:
                d, h, k = flow["since"][0]
                tr.append(f"others already responded: {len(flow['since'])} generic approval(s) since {r.first_posted}, first {h} {d} ({k})")
        # 3. Supply leaving: a company discontinuing (status or discontinued_date in the last 12 months).
        if r.leaving:
            n = lp.get("supply_leaving", 1); pts += n
            why.append(f"{n} pts: supply leaving (discontinuation)")
            tr.append("supply leaving")
        # 4. Entry trend not rising: approvals last 24 months <= the 24 months before.
        #    Owner decision Dec 9 (6a): 0 and 0 gets no point ("no entry at all" is not "entry falling").
        if r.hrx_score >= 1:
            if flow["last"] == 0 and flow["prev"] == 0:
                why.append(f"0 pts: no generic approvals in {2 * months // 12} years")
            elif flow["last"] <= flow["prev"]:
                n = lp.get("entry_not_rising", 1); pts += n
                why.append(f"{n} pts: generic approvals not rising ({flow['last']} in {months} months, {flow['prev']} before)")
            else:
                tr.append(f"entry rising: {flow['last']} approval(s) in {months} months, {flow['prev']} before")
        # 5. Few rivals: RX generic holders below the average.
        if 1 <= r.hrx_score < avg:
            n = lp.get("holders_below_average", 2); pts += n
            why.append(f"{n} pts: {r.hrx_score} RX holder(s), below average {avg}")
        # 6. Simple form.
        if r.dosage_form_group in simple:
            n = lp.get("simple_form", 1); pts += n
            why.append(f"{n} pts: simple form")
        opening = (on_list and not flow["since"]) or r.leaving
        closing = bool(flow["since"]) or flow["last"] > flow["prev"]
        trends.append("opening, rivals entering" if opening and closing else "opening" if opening else "closing" if closing else "")
        tdetails.append("; ".join(tr))
        scores.append(pts); whys.append("; ".join(why))
    g["launch_potential"], g["launch_potential_why"] = scores, whys
    g["shortage_driver"], g["trend"], g["trend_detail"] = drivers, trends, tdetails
    g["shortage_first_posted"] = g.first_posted
    g["holders_average"] = avg
    g = g.drop(columns=["hrx_score", "demand_records", "reasons", "discontinuing", "resolved", "unavailable", "first_posted", "leaving"])
    return g, avg


def resolution_reference(shortage: pd.DataFrame, by_drug: bool = False):
    """D5 (decision Dec 9): how long FDA shortages lasted when they were resolved. No prediction.
    End date = update_date of a record with status resolved (FDA gives no separate end date: a proxy).
    Returns median years, number of records and number of distinct drugs (the sample size)."""
    empty = {"median_years": "", "records": 0, "drugs": 0}
    if shortage is None or shortage.empty or "status_std" not in shortage:
        return ({}, empty) if by_drug else empty
    r = shortage[shortage.status_std == "resolved"]
    start = pd.to_datetime(r.initial_posting_date.map(iso), errors="coerce")
    end = pd.to_datetime(r.update_date.map(iso), errors="coerce")
    yrs = ((end - start).dt.days / 365.25).dropna()
    yrs = yrs[yrs >= 0]
    if yrs.empty:
        return ({}, empty) if by_drug else empty
    drug = r.loc[yrs.index].get("ingredient_key", r.loc[yrs.index].generic_name)
    pooled = {"median_years": round(float(yrs.median()), 1), "records": int(len(yrs)), "drugs": int(drug.nunique())}
    if not by_drug:
        return pooled
    per = {k: {"median_years": round(float(v.median()), 1), "records": int(len(v))} for k, v in yrs.groupby(drug)}
    return per, pooled


def add_resolution(m: pd.DataFrame, ref, today: str, per_drug: dict = None, benchmark: dict = None) -> pd.DataFrame:
    """D5, relabelled Dec 9 (item 1a): durations from FDA data are an UPPER BOUND (end date = FDA last
    update), shown per drug and pooled, always with n records and n drugs, next to an external benchmark."""
    m = m.copy()
    per_drug = per_drug or {}
    first = m.get("shortage_first_posted", pd.Series("", index=m.index)).fillna("")
    age = [round((pd.Timestamp(today) - pd.Timestamp(f)).days / 365.25, 1) if f else "" for f in first]
    m["shortage_age_years"] = age
    d = [per_drug.get(k, {}) for k in m.molecule]
    m["resolved_upper_bound_years_this_drug"] = [x.get("median_years", "") for x in d]
    m["resolved_upper_bound_records_this_drug"] = [x.get("records", 0) for x in d]
    bench = ""
    if benchmark:
        bench = (f"benchmark: median shortage duration of injectables {benchmark['injectables_median_years']} years "
                 f"(95% lower bound {benchmark['lower_95_years']}; {benchmark['source']}, {benchmark['published']}, "
                 f"p. {benchmark['page']}, FDA data {benchmark['data_years']})")
    m["duration_benchmark"] = bench
    pooled = (f"all drugs {ref['median_years']} years ({ref['records']} records, {ref['drugs']} drugs)"
              if ref.get("records") else "all drugs: no resolved record")
    texts = []
    for a, x in zip(age, d):
        if a == "":
            texts.append("")
            continue
        this = (f"this drug {x['median_years']} years ({x['records']} records)" if x.get("records")
                else "this drug: no resolved record")
        texts.append(f"on the FDA list {a} years. Resolved FDA shortages, upper bound (end date = FDA last update): "
                     f"{this}; {pooled}" + (f". {bench[0].upper() + bench[1:]}" if bench else ""))
    m["resolution_context"] = texts
    return m
