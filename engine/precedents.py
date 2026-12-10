"""Precedents (Dec 9): connect the dots between a drug in shortage now and earlier cases.

For every drug group on the FDA shortage list today (the target), find other drug groups where
FDA posted a shortage and a NEW generic was approved after it (the precedent). Report who entered,
how long after the shortage, and what the FDA data shows today (entrant still listed, its package
codes, the shortage status now). Rank precedents by what they share with the target:
shortage cause, therapeutic class, dosage form group, number of generic holders, time in shortage.

Only public FDA data. Sales, market share or "success" are NOT in this data: the outcome columns
are proxies and say so. Rules: config/rules.yaml `precedents`.
"""
import pandas as pd

from .insights import KEYS, NOT_SUPPLY, iso

COLUMNS = ["molecule", "dosage_form_group", "target_first_posted", "target_years", "target_driver", "target_causes",
           "rank", "match_points", "match_on", "precedent_molecule", "precedent_dosage_form_group",
           "precedent_first_posted", "precedent_causes", "entrant", "entrant_appl_key", "entrant_approval",
           "years_to_entry", "entrant_package_codes", "entrants_since_shortage", "precedent_status_now",
           "precedent_holders_now", "insight"]


def _years(a: str, b: str) -> float:
    return round((pd.Timestamp(b) - pd.Timestamp(a)).days / 365.25, 1)


def _classes(v) -> set:
    return {c.strip() for c in str(v).split(";") if c.strip() and c.strip() != "Unclassified"}


def _title(s: str) -> str:
    return str(s).lower().replace(";", " +")


def shortage_history(shortage: pd.DataFrame, links: pd.DataFrame, pv: pd.DataFrame, reasons: dict) -> pd.DataFrame:
    """One row per drug group with any FDA shortage record (all statuses): first posting, causes, status now."""
    cols = KEYS + ["first_posted", "causes", "status_now"]
    if shortage is None or shortage.empty or links is None or links.empty:
        return pd.DataFrame(columns=cols)
    sh = shortage.copy().fillna("")
    for c in ("shortage_reason", "initial_posting_date"):
        if c not in sh:
            sh[c] = ""
    x = links[["shortage_row", "package_ndc_642"]].merge(sh.drop(columns=["package_ndc_642"], errors="ignore"), on="shortage_row").merge(
        pv.assign(molecule=pv.ingredient_key if "ingredient_key" in pv else pv.substance_names)[["package_ndc_642"] + KEYS].drop_duplicates(), on="package_ndc_642")
    out = []
    for k, g in x.groupby(KEYS):
        g = g.drop_duplicates("shortage_row")
        st = set(g.status_std)
        out.append({"molecule": k[0], "dosage_form_group": k[1],
                    "first_posted": min([d for d in g.initial_posting_date.map(iso) if d] or [""]),
                    "causes": sorted({reasons.get(r, r.lower()) for r in g.shortage_reason if r}),
                    "status_now": "still on the FDA shortage list" if "current" in st
                    else "a company is discontinuing" if "discontinuing" in st
                    else "shortage resolved" if "resolved" in st else "status not given"})
    return pd.DataFrame(out, columns=cols)


def build(molecule: pd.DataFrame, shortage: pd.DataFrame, links: pd.DataFrame, pv: pd.DataFrame,
          entries: pd.DataFrame, cfg: dict, today: str) -> pd.DataFrame:
    rules = cfg["rules"].get("precedents", {})
    w = rules.get("points", {})
    if molecule is None or molecule.empty:
        return pd.DataFrame(columns=COLUMNS)
    hist = shortage_history(shortage, links, pv, cfg["rules"].get("supply", {}).get("reasons", {}))
    if hist.empty:
        return pd.DataFrame(columns=COLUMNS)
    m = molecule.set_index(KEYS)
    pk = pv.groupby("appl_key").package_ndc_642.nunique() if "appl_key" in pv else pd.Series(dtype=int)
    ent = {k: e for k, e in entries.groupby(KEYS)} if entries is not None and not entries.empty else {}

    # Precedent cases: a shortage was posted, then a new generic was approved.
    cases = []
    for h in hist.itertuples():
        e = ent.get((h.molecule, h.dosage_form_group))
        if not h.first_posted or e is None:
            continue
        after = e[(e.approval_date.astype(str) != "") & (e.approval_date > h.first_posted)].sort_values("approval_date")
        if after.empty:
            continue
        f = after.iloc[0]
        row = m.loc[(h.molecule, h.dosage_form_group)] if (h.molecule, h.dosage_form_group) in m.index else None
        n_now = int(getattr(row, "n_holders_rx", row.n_holders)) if row is not None else 0   # RX holders (owner decision Dec 9)
        cases.append({"molecule": h.molecule, "dosage_form_group": h.dosage_form_group, "first_posted": h.first_posted,
                      "causes": h.causes, "status_now": h.status_now, "entrant": f.holder, "appl_key": f.appl_key,
                      "approval": f.approval_date, "years": _years(h.first_posted, f.approval_date),
                      "packages": int(pk.get(f.appl_key, 0)), "n_since": len(after), "holders_now": n_now,
                      "holders_before": max(n_now - len(after), 0),
                      "classes": _classes(row.therapeutic_classes) if row is not None else set()})

    out = []
    targets = molecule[molecule.on_fda_list.astype(bool)]
    for t in targets.itertuples():
        h = hist[(hist.molecule == t.molecule) & (hist.dosage_form_group == t.dosage_form_group)]
        t_first = getattr(t, "shortage_first_posted", "") or (h.first_posted.iloc[0] if len(h) else "")
        t_causes = set(h.causes.iloc[0]) if len(h) else set()
        t_years = _years(t_first, today) if t_first else None
        t_classes = _classes(t.therapeutic_classes)
        scored = []
        for c in cases:
            if c["molecule"] == t.molecule:
                continue
            pts, on = 0, []
            shared = (t_causes & set(c["causes"])) - {"other reason"}
            if shared:
                pts += w.get("shared_cause", 2); on.append("cause: " + ", ".join(sorted(shared)))
            sc = t_classes & c["classes"]
            if sc:
                pts += w.get("same_class", 2); on.append("class: " + ", ".join(sorted(sc)))
            if c["dosage_form_group"] == t.dosage_form_group:
                pts += w.get("same_form", 1); on.append("form: " + t.dosage_form_group)
            t_h = int(getattr(t, "n_holders_rx", t.n_holders))
            if abs(t_h - c["holders_before"]) <= int(rules.get("holders_within", 1)):
                pts += w.get("similar_holders", 1); on.append(f"RX holders: {t_h} now vs {c['holders_before']} before entry")
            if t_years is not None and abs(t_years - c["years"]) <= float(rules.get("years_within", 1.5)):
                pts += w.get("similar_duration", 1); on.append(f"time: {t_years} yrs in shortage vs entry after {c['years']} yrs")
            if pts >= int(rules.get("min_points", 3)):
                scored.append((pts, c["approval"], c, on))
        scored.sort(key=lambda s: (-s[0], s[1]), reverse=False)
        for i, (pts, _, c, on) in enumerate(scored[: int(rules.get("max_per_drug", 3))], 1):
            causes_t = ", ".join(sorted(t_causes - {"other reason"})) or "no cause given"
            sentence = (
                f"{_title(t.molecule)} ({t.dosage_form_group}) is on the FDA shortage list since {t_first or 'an unknown date'}"
                f"{f' ({t_years} years)' if t_years is not None else ''}, driver {getattr(t, 'shortage_driver', '') or 'unknown'}, "
                f"causes: {causes_t}. Comparable case: {_title(c['molecule'])} ({c['dosage_form_group']}), shortage posted "
                f"{c['first_posted']}{', cause ' + ', '.join(c['causes']) if c['causes'] else ''}. {c['entrant']} got generic "
                f"approval {c['appl_key']} on {c['approval']}, {c['years']} years later. Outcome in FDA data: still listed with "
                f"{c['packages']} package code(s); {c['n_since']} generic approval(s) since that shortage; {c['status_now']}. "
                f"Match on {'; '.join(on)}. Sales and market share are not in public FDA data.")
            out.append({"molecule": t.molecule, "dosage_form_group": t.dosage_form_group, "target_first_posted": t_first,
                        "target_years": t_years if t_years is not None else "", "target_driver": getattr(t, "shortage_driver", ""),
                        "target_causes": "; ".join(sorted(t_causes)), "rank": i, "match_points": pts, "match_on": "; ".join(on),
                        "precedent_molecule": c["molecule"], "precedent_dosage_form_group": c["dosage_form_group"],
                        "precedent_first_posted": c["first_posted"], "precedent_causes": "; ".join(c["causes"]),
                        "entrant": c["entrant"], "entrant_appl_key": c["appl_key"], "entrant_approval": c["approval"],
                        "years_to_entry": c["years"], "entrant_package_codes": c["packages"],
                        "entrants_since_shortage": c["n_since"], "precedent_status_now": c["status_now"],
                        "precedent_holders_now": c["holders_now"], "insight": sentence})
    return pd.DataFrame(out, columns=COLUMNS)


def add_to_summary(molecule: pd.DataFrame, prec: pd.DataFrame) -> pd.DataFrame:
    """precedent_count and precedent_insight (the best match) per drug group."""
    m = molecule.copy()
    if prec is None or prec.empty:
        m["precedent_count"], m["precedent_insight"] = 0, ""
        return m
    top = prec[prec["rank"] == 1][KEYS + ["insight"]].rename(columns={"insight": "precedent_insight"})
    n = prec.groupby(KEYS).size().rename("precedent_count").reset_index()
    m = m.merge(n, on=KEYS, how="left").merge(top, on=KEYS, how="left")
    m["precedent_count"] = m.precedent_count.fillna(0).astype(int)
    m["precedent_insight"] = m.precedent_insight.fillna("")
    return m
