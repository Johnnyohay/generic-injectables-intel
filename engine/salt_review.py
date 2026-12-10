"""Salt merge check (decision Dec 9, item 2). Display and review only: counts are NOT changed here.

For each ingredient key that joins 2+ raw spellings, check in Orange Book (all injectable listings) whether
the spellings point to the same reference standard (RS) and whether their TE codes make them substitutable.
- rld_same: Y = the spellings share an RS application (or, when no RS is flagged, the same Orange Book
  ingredient); N = both have Orange Book listings but no shared RS or ingredient; unknown = a spelling has
  no injectable Orange Book listing (BLA, unapproved, or not matched).
- te_code_match: Y = rld_same Y and every spelling has an A-rated TE code; N = rld_same N, or a spelling has
  only B codes; unknown = otherwise (blank TE codes).
- holder_counts_if_split: generic holders per dosage form group, merged vs each spelling alone (proposal).
"""
import pandas as pd

# Orange Book DF;Route: older listings say INJECTABLE;INJECTION, newer ones SOLUTION;INTRAVENOUS etc.
INJECTABLE_ROUTES = "INJECTION|INTRAVENOUS|INTRAMUSCULAR|SUBCUTANEOUS|INTRATHECAL|INTRADERMAL|INTRAVITREAL|EPIDURAL|INTRA-ARTERIAL|INTRACAVERNOUS|INTRAVESICAL|INTRA-ARTICULAR|INTRALESIONAL|INFILTRATION|PERINEURAL|INTRACARDIAC|INTRAOCULAR|INTRACAMERAL"
COLUMNS = ["rld_same", "te_code_match", "evidence", "proposed_action", "holder_counts_if_split"]


def _norm(ingr: str) -> str:
    return "; ".join(sorted(p.strip() for p in str(ingr).upper().split(";") if p.strip()))


def check(rv: pd.DataFrame, product: pd.DataFrame, application: pd.DataFrame, package_view: pd.DataFrame) -> pd.DataFrame:
    """Classification plus holder counts (kept for tests and one-off use)."""
    out = classify(rv, product, application)
    return out.assign(holder_counts_if_split=holder_counts(out, package_view, "ingredient_key"))


def classify(rv: pd.DataFrame, product: pd.DataFrame, application: pd.DataFrame) -> pd.DataFrame:
    rv = rv.copy()
    if rv.empty:
        for c in COLUMNS:
            rv[c] = ""
        return rv
    route = application.df_route.fillna("").str.upper().str.split(";").str[-1].fillna("")
    ob = application[route.str.contains(INJECTABLE_ROUTES)].copy()
    ob["ingr_n"] = ob.ingredient.map(_norm)
    rs_by_ingr = ob[ob.rs == "Yes"].groupby("ingr_n").appl_key.agg(set).to_dict()
    out = []
    for r in rv.itertuples():
        sp = [s.strip() for s in r.raw_spellings.split(" | ")]
        info = {}
        for s in sp:
            keys = set(product.loc[product.substance_names == s, "appl_key"]) - {""}
            rows = ob[ob.appl_key.isin(keys)]
            ingr = set(rows.ingr_n)
            info[s] = {"ingr": ingr, "te": set(rows.te_code) - {""},
                       "rs": set().union(*[rs_by_ingr.get(i, set()) for i in ingr]) if ingr else set()}
        if any(not info[s]["ingr"] for s in sp):
            rld = "unknown"
        elif all(info[s]["rs"] for s in sp):
            rld = "Y" if set.intersection(*[info[s]["rs"] for s in sp]) else "N"
        else:
            rld = "Y" if set.intersection(*[info[s]["ingr"] for s in sp]) else "N"
        if rld == "N" or any(info[s]["te"] and all(t.startswith("B") for t in info[s]["te"]) for s in sp):
            te = "N"
        elif rld == "Y" and all(any(t.startswith("A") for t in info[s]["te"]) for s in sp):
            te = "Y"
        else:
            te = "unknown"
        ev = " || ".join(
            f"{s}: Orange Book ingredient {' / '.join(sorted(info[s]['ingr'])) or 'none (no injectable listing)'}; "
            f"TE {'/'.join(sorted(info[s]['te'])) or 'blank'}; RS {', '.join(sorted(info[s]['rs'])) or 'none'}" for s in sp)
        action = {"Y": "keep merged", "N": "split: each salt counted separately (owner decision Dec 9)",
                  "unknown": "split: no merge without evidence (owner decision Dec 9)"}[rld]
        out.append({"rld_same": rld, "te_code_match": te, "evidence": ev, "proposed_action": action})
    return pd.concat([rv.reset_index(drop=True), pd.DataFrame(out, columns=COLUMNS[:4])], axis=1)


def holder_counts(rv: pd.DataFrame, package_view: pd.DataFrame, family_col: str = "ingredient_family") -> list:
    """Generic holders per dosage form group: whole family vs each salt spelling alone."""
    pv = package_view[package_view.get("market", pd.Series("generic", index=package_view.index)) == "generic"]
    holder = lambda d: d.holder_company.fillna("").where(d.holder_company.fillna("") != "", "LABELER:" + d.company.fillna(""))
    srt = lambda s: "; ".join(sorted(x.strip() for x in str(s).split(";") if x.strip()))   # word order never splits
    pv = pv.assign(substance_names=pv.substance_names.map(srt))
    res = []
    for r in rv.itertuples():
        sp = sorted({srt(s) for s in r.raw_spellings.split(" | ")})
        g = pv[pv[family_col] == r.ingredient_key]
        chg = []
        for f, d in g.groupby("dosage_form_group"):
            each = {s: holder(d[d.substance_names == s]).nunique() for s in sp if (d.substance_names == s).any()}
            if len(each) > 1:
                chg.append(f"{f}: merged {holder(d).nunique()} -> " + ", ".join(f"{k} {v}" for k, v in each.items()))
        res.append(" ; ".join(chg))
    return res
