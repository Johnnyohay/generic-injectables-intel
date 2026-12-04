"""JOINED layer: filter to the active therapeutic areas, link tables on the fixed
keys, and build the molecule summary that feeds opportunity scoring."""
import pandas as pd

from . import normalize as N
from .config import active_areas


def _matches_area(substances: str, pharm_class: str, area: dict) -> bool:
    subs = set(N.split_multi(substances))
    if subs & {N.clean_name(s) for s in area.get("substances", [])}:
        return True
    pc = (pharm_class or "").upper()
    return any(k.upper() in pc for k in area.get("pharm_class_keywords", []))


def filter_areas(cfg, product: pd.DataFrame, shortage: pd.DataFrame):
    areas = active_areas(cfg)
    if not areas:
        product = product.assign(therapeutic_area="ALL (no filter active)")
        shortage = shortage.assign(therapeutic_area="ALL (no filter active)")
        return product, shortage

    def tag_product(r):
        hits = [a["name"] for a in areas if _matches_area(r["substance_names"], r.get("pharm_class", ""), a)]
        return "; ".join(hits)

    def tag_shortage(r):
        cats = str(r.get("therapeutic_category", "")).upper()
        hits = []
        for a in areas:
            if any(c.upper() in cats for c in a.get("shortage_categories", [])) or _matches_area(
                r.get("substance_names", ""), "", a
            ):
                hits.append(a["name"])
        return "; ".join(hits)

    product = product.assign(therapeutic_area=product.apply(tag_product, axis=1))
    shortage = shortage.assign(therapeutic_area=shortage.apply(tag_shortage, axis=1)) if not shortage.empty else shortage
    return product[product.therapeutic_area != ""], shortage[shortage.get("therapeutic_area", "") != ""] if not shortage.empty else shortage


def build(cfg, adapted: dict) -> dict:
    product = adapted["product"]
    package = adapted["package"]
    application = adapted.get("application", pd.DataFrame(columns=["appl_key", "applicant_full_name", "te_code", "ob_type"]))
    shortage = adapted.get("shortage", pd.DataFrame())
    ashp = adapted.get("shortage_ashp", pd.DataFrame())

    product, shortage = filter_areas(cfg, product, shortage)
    package = package[package.product_ndc_642.isin(product.product_ndc_642)]

    # Orange Book: one row per application (strengths collapsed)
    ob = (
        application.groupby("appl_key")
        .agg(
            applicant_full_name=("applicant_full_name", "first"),
            te_codes=("te_code", lambda s: "; ".join(sorted({x for x in s if x}))),
            ob_type=("ob_type", lambda s: "; ".join(sorted({x for x in s if x}))),
        )
        .reset_index()
        if not application.empty
        else pd.DataFrame(columns=["appl_key", "applicant_full_name", "te_codes", "ob_type"])
    )
    product = product.merge(ob, on="appl_key", how="left")
    product["application_holder"] = product["applicant_full_name"].fillna("").map(N.clean_name)
    product["holder_found_in_orange_book"] = product["application_holder"] != ""

    # label facts from NDC package descriptions (fixed rules), verified = FALSE
    facts = package["description"].map(N.package_facts).apply(pd.Series) if not package.empty else pd.DataFrame()
    label_facts = pd.concat([package[["package_ndc_642", "product_ndc_642", "description"]].reset_index(drop=True),
                             facts.reset_index(drop=True)], axis=1) if not package.empty else pd.DataFrame()
    if not label_facts.empty:
        label_facts = label_facts.merge(product[["product_ndc_642", "evidence_url"]], on="product_ndc_642", how="left")
        dm = adapted.get("dailymed")
        if dm is not None and not dm.empty:
            label_facts = label_facts.merge(dm[["package_ndc_642", "dailymed_description"]], on="package_ndc_642", how="left")
        label_facts["verified"] = False

    molecule = molecule_summary(cfg, product, shortage, ashp)
    return {
        "product": product,
        "package": package,
        "application": application[application.appl_key.isin(product.appl_key)] if not application.empty else application,
        "shortage_fda": shortage,
        "shortage_ashp": ashp,
        "label_facts": label_facts,
        "molecule_summary": molecule,
    }


def molecule_summary(cfg, product, shortage, ashp):
    if product.empty:
        return pd.DataFrame()
    statuses = {s.upper() for s in cfg["rules"]["signals"].get("shortage_statuses", ["Current"])}
    thin = cfg["rules"]["signals"]["thin_competition_max_holders"]
    p = product.assign(molecule=product["substance_names"])
    holder = p["application_holder"].where(p["application_holder"] != "", "LABELER:" + p["labeler_name"])
    p = p.assign(holder_or_labeler=holder)
    g = p.groupby(["molecule", "dosage_form"]).agg(
        therapeutic_area=("therapeutic_area", "first"),
        n_products=("product_ndc_642", "nunique"),
        n_labelers=("labeler_name", "nunique"),
        n_applications=("appl_key", "nunique"),
        n_holders=("holder_or_labeler", "nunique"),
        holders=("holder_or_labeler", lambda s: "; ".join(sorted(set(s)))),
    ).reset_index()

    def shortage_hits(mol, df, status_col=None):
        if df is None or df.empty:
            return 0
        subs = set(N.split_multi(mol))
        names = df.get("substance_names", df.get("generic_name", pd.Series(dtype=str))).fillna("")
        mask = names.map(lambda x: bool(set(N.split_multi(x)) & subs) or any(s in str(x) for s in subs))
        if status_col and status_col in df:
            mask &= df[status_col].str.upper().isin(statuses)
        return int(mask.sum())

    g["fda_shortage_records"] = g.molecule.map(lambda m: shortage_hits(m, shortage, "status"))
    g["ashp_shortage_records"] = g.molecule.map(lambda m: shortage_hits(m, ashp))
    g["on_fda_list"] = g.fda_shortage_records > 0
    g["on_ashp_list"] = g.ashp_shortage_records > 0
    g["thin_competition"] = g.n_holders <= thin
    g["signal_strength"] = g.apply(_strength, axis=1)
    g["note"] = "Signal only. Not evidence of a commercially viable opportunity (no sales data in scope)."
    return g.sort_values(["signal_strength", "n_holders"], ascending=[False, True])


def _strength(r) -> int:
    """Transparent count of signals, not a business score. Scoring belongs to
    the Opportunity Prioritization role."""
    return int(r.on_fda_list) + int(r.on_ashp_list) + int(r.thin_competition)
