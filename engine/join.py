"""JOINED layer: filter to the active therapeutic areas, link tables on the fixed
keys, and build the molecule summary that feeds opportunity scoring.

Primary key = package code (decision Dec 4). Product code is for grouping only.
Shortage join (decision A): package code first; drug name + dosage form only for
shortage records that have no package code."""
import pandas as pd

from . import classes, companies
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


# ---------------------------------------------------------------- shortage join

def _drug_key(substance_names: str, generic_name: str = "", dosage_form: str = "") -> frozenset:
    """Exact set of ingredient names. Falls back to the drug name with the dosage
    form words removed (for records with no ingredient field)."""
    subs = N.split_multi(substance_names)
    if subs:
        return frozenset(subs)
    name = N.clean_name(generic_name)
    form = N.clean_name(dosage_form)
    if form and name.endswith(" " + form):
        name = name[: -len(form) - 1].strip()
    return frozenset([name]) if name else frozenset()


def match_shortages(shortage: pd.DataFrame, package_view: pd.DataFrame, use_form: bool = True):
    """Return (shortage with match_method + matched_packages, link table).
    match_method: package_code | name_form | none_package_not_in_scope | none_no_name_match."""
    if shortage is None or shortage.empty:
        return shortage, pd.DataFrame(columns=["shortage_row", "package_ndc_642", "match_method"])
    sh = shortage.reset_index(drop=True).copy()
    sh["shortage_row"] = sh.index
    in_scope = set(package_view.package_ndc_642)
    pv_keys = package_view.assign(
        _key=[_drug_key(s) for s in package_view.substance_names.fillna("")],
        _form=package_view.dosage_form.fillna("").str.upper(),
    )
    links, methods, counts = [], [], []
    for _, r in sh.iterrows():
        code = r.get("package_ndc_642", "")
        if code:
            if code in in_scope:
                links.append((r.shortage_row, code, "package_code"))
                methods.append("package_code"); counts.append(1)
            else:
                methods.append("none_package_not_in_scope"); counts.append(0)
            continue
        key = _drug_key(r.get("substance_names", ""), r.get("generic_name", ""), r.get("dosage_form", ""))
        form = str(r.get("dosage_form", "")).strip().upper()
        if not key or (use_form and not form):
            methods.append("none_no_name_match"); counts.append(0)
            continue
        hit = pv_keys[(pv_keys._key == key) & (pv_keys._form.str.startswith(form) if use_form else True)]
        for code in hit.package_ndc_642:
            links.append((r.shortage_row, code, "name_form"))
        methods.append("name_form" if len(hit) else "none_no_name_match"); counts.append(len(hit))
    sh["match_method"] = methods
    sh["matched_packages"] = counts
    return sh, pd.DataFrame(links, columns=["shortage_row", "package_ndc_642", "match_method"])


# ---------------------------------------------------------------- build

def build(cfg, adapted: dict, company_map: pd.DataFrame = None) -> dict:
    product = adapted["product"]
    package = adapted["package"]
    application = adapted.get("application", pd.DataFrame(columns=["appl_key", "applicant_full_name", "te_code", "ob_type"]))
    shortage = adapted.get("shortage", pd.DataFrame())
    ashp = adapted.get("shortage_ashp", pd.DataFrame())
    company_rules = cfg["rules"].get("company_names", {})

    product, shortage = filter_areas(cfg, product, shortage)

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
    product["holder_clean"] = product["applicant_full_name"].fillna("").map(lambda v: N.company_clean(v, company_rules))
    product = companies.apply(product, company_map, "company_clean", "company")
    product = companies.apply(product, company_map, "holder_clean", "holder_company")
    product["therapeutic_classes"] = classes.tag_products(cfg, product)          # tags, nothing dropped

    # Drugs@FDA: original approval date and sponsor per application (enrichment only)
    appr = adapted.get("approval")
    if appr is not None and not appr.empty:
        a = appr[appr.appl_key != ""].drop_duplicates("appl_key")[["appl_key", "approval_date", "sponsor"]]
        product = product.merge(a.rename(columns={"approval_date": "appl_approval_date", "sponsor": "appl_sponsor"}),
                                on="appl_key", how="left")
    for c in ("appl_approval_date", "appl_sponsor"):
        product[c] = product[c].fillna("") if c in product else ""

    # Recalls (only when the source is enabled): count per record by ANDA number or product code
    rc = adapted.get("recall")
    product["recalls_recent"] = 0
    recall_link = pd.DataFrame(columns=["recall_number", "product_id"])
    if rc is not None and not rc.empty:
        months = cfg["sources"]["sources"].get("recalls_openfda", {}).get("recent_months", 24)
        since = (pd.Timestamp.today() - pd.DateOffset(months=months)).strftime("%Y%m%d")
        recent = rc[rc.recall_initiation_date.astype(str) >= since]
        links = []
        for r in recent.itertuples():
            ks = set(str(r.appl_keys).split("; ")) - {""}
            ps = set(str(r.product_ndc_642s).split("; ")) - {""}
            hit = product[product.appl_key.isin(ks) | product.product_ndc_642.isin(ps)]
            links += [(r.recall_number, pid) for pid in hit.product_id]
        recall_link = pd.DataFrame(links, columns=["recall_number", "product_id"]).drop_duplicates()
        n = recall_link.groupby("product_id").recall_number.nunique()
        product["recalls_recent"] = product.product_id.map(n).fillna(0).astype(int)

    # Drug group key (decision Dec 9): salt-free ingredient key next to the raw substance_names.
    salt = cfg["rules"].get("ingredient_key", {}).get("salt_words", [])
    product["ingredient_family"] = product["substance_names"].fillna("").map(lambda s: N.ingredient_key(s, salt))
    # Salt check (owner decision Dec 9): a family stays merged only when Orange Book shows the same reference
    # standard (rld_same = Y). Otherwise each salt is its own group; the family is kept for display.
    from . import salt_review
    rv = product.groupby("ingredient_family").agg(
        raw_spellings=("substance_names", lambda x: " | ".join(sorted(set(x)))),
        n_spellings=("substance_names", "nunique"), n_product_records=("product_id", "nunique")).reset_index()
    rv = rv[rv.n_spellings > 1].sort_values("n_product_records", ascending=False).rename(columns={"ingredient_family": "ingredient_key"})
    rv = salt_review.classify(rv, product, application)
    split = set(rv.loc[rv.rld_same != "Y", "ingredient_key"])
    key = lambda s, fam: N.ingredient_key(s, []) if fam in split else fam      # salts kept, parts sorted
    product["ingredient_key"] = [key(s, f) for s, f in zip(product.substance_names.fillna(""), product.ingredient_family)]
    # PACKAGE VIEW: primary table, one row per package code, product fields attached by record
    pcols = ["product_id", "product_ndc", "generic_name", "brand_name", "substance_names", "ingredient_key", "ingredient_family", "strengths",
             "dosage_form", "dosage_form_group", "route", "marketing_category", "labeler_name", "company", "appl_key",
             "application_holder", "holder_company", "holder_found_in_orange_book", "ob_type", "therapeutic_area",
             "therapeutic_classes", "appl_approval_date", "appl_sponsor", "recalls_recent",
             "spl_set_id", "evidence_url", "dea_schedule"]
    package = package[package.product_id.isin(product.product_id)]
    package_view = package.merge(product[[c for c in pcols if c in product.columns]], on="product_id", how="left")
    mk = cfg["rules"].get("market_by_category", {"ANDA": "generic"})
    package_view["market"] = package_view["marketing_category"].fillna("").str.upper().map(
        {k.upper(): v for k, v in mk.items()}).fillna("other")

    # shortage join (FDA, then ASHP)
    statuses = {s.lower() for s in cfg["rules"]["signals"].get("shortage_statuses", ["current"])}
    shortage, links = match_shortages(shortage, package_view)
    if shortage is not None and not shortage.empty and "substance_names" in shortage:
        fam = shortage["substance_names"].fillna("").map(lambda s: N.ingredient_key(s, salt))
        shortage["ingredient_key"] = [key(s, f) for s, f in zip(shortage.substance_names.fillna(""), fam)]
    if shortage is not None and not shortage.empty:
        shortage["therapeutic_classes"] = classes.tag_shortages(cfg, shortage)
    if not links.empty:
        l = links.merge(shortage[["shortage_row", "status_std", "availability_std"]], on="shortage_row")
        per_pkg = l.groupby("package_ndc_642").agg(
            fda_shortage_records=("shortage_row", "nunique"),
            fda_status_std=("status_std", lambda s: "; ".join(sorted(set(s)))),
            fda_availability_std=("availability_std", lambda s: "; ".join(sorted(set(s)))),
            fda_match_method=("match_method", lambda s: "; ".join(sorted(set(s)))),
        ).reset_index()
        package_view = package_view.merge(per_pkg, on="package_ndc_642", how="left")
    for c in ["fda_status_std", "fda_availability_std", "fda_match_method"]:
        if c not in package_view:
            package_view[c] = ""
    package_view["fda_shortage_records"] = package_view.get("fda_shortage_records", 0)
    package_view["fda_shortage_records"] = package_view["fda_shortage_records"].fillna(0).astype(int)
    package_view = package_view.fillna({"fda_status_std": "", "fda_availability_std": "", "fda_match_method": ""})

    ashp_m, ashp_links = match_shortages(
        ashp.assign(substance_names="", dosage_form="") if not ashp.empty else ashp, package_view, use_form=False)

    # label facts from NDC package descriptions (fixed rules), verified = FALSE
    facts = package_view["description"].map(N.package_facts).apply(pd.Series) if not package_view.empty else pd.DataFrame()
    label_facts = pd.concat([package_view[["package_ndc_642", "product_ndc_642", "description", "evidence_url"]].reset_index(drop=True),
                             facts.reset_index(drop=True)], axis=1) if not package_view.empty else pd.DataFrame()
    if not label_facts.empty:
        dm = adapted.get("dailymed")
        if dm is not None and not dm.empty:
            label_facts = label_facts.merge(dm[["package_ndc_642", "dailymed_description"]], on="package_ndc_642", how="left")
        label_facts["verified"] = False

    molecule = molecule_summary(cfg, package_view, shortage, links, ashp_m, ashp_links, statuses)
    if not molecule.empty:   # recalls per drug group: unique recall reports, not package rows
        molecule["recalls_recent"] = 0
        if not recall_link.empty:
            g = package_view.assign(molecule=package_view.ingredient_key)[["product_id", "molecule", "dosage_form_group"]].drop_duplicates()
            n = recall_link.merge(g, on="product_id").groupby(["molecule", "dosage_form_group"]).recall_number.nunique().rename("n").reset_index()
            molecule = molecule.drop(columns="recalls_recent").merge(n, on=["molecule", "dosage_form_group"], how="left")
            molecule["recalls_recent"] = molecule.pop("n").fillna(0).astype(int)
    prec = pd.DataFrame()
    if not molecule.empty:   # Dec 9: earlier cases of shortage -> new generic entrant -> outcome
        from . import precedents
        p = package_view.assign(molecule=package_view.ingredient_key)
        p["holder_or_labeler"] = p["holder_company"].where(p["holder_company"].fillna("") != "", "LABELER:" + p["company"].fillna(""))
        if "market" not in p:
            p["market"] = "generic"
        p["appl_approval_date"] = p.get("appl_approval_date", "")
        prec = precedents.build(molecule, shortage, links, package_view, generic_entries(p), cfg,
                                pd.Timestamp.today().strftime("%Y-%m-%d"))
        molecule = precedents.add_to_summary(molecule, prec)
        from . import insights as _ins
        per, pooled = _ins.resolution_reference(shortage, by_drug=True)
        molecule = _ins.add_resolution(molecule, pooled, pd.Timestamp.today().strftime("%Y-%m-%d"), per,
                                       cfg["rules"].get("duration_benchmark"))
    # Labels on claims (owner decision Dec 9, 6g). Observed = read in FDA data; Inferred = concluded by a rule;
    # Unknown = no data. Anything built on a proxy says "proxy", never market size or revenue.
    if not molecule.empty:
        on = molecule.get("on_fda_list", pd.Series(False, index=molecule.index)).astype(bool)
        drv = molecule.get("shortage_driver", pd.Series("", index=molecule.index)).fillna("")
        molecule["evidence_supply_label"] = molecule.get("supply_label", "").map(lambda v: "Observed" if v else "Unknown")
        molecule["evidence_shortage_driver"] = [("Unknown" if d in ("", "unknown") else "Observed") if o else ""
                                                for o, d in zip(on, drv)]
        molecule["evidence_trend"] = molecule.get("trend", "").map(lambda v: "Inferred" if v else "")
        molecule["evidence_launch_potential"] = "Inferred (proxy score from public FDA data; not market size or revenue)"
        molecule["evidence_precedent"] = molecule.get("precedent_insight", "").map(
            lambda v: "Inferred (outcome is a proxy: listing and approvals, not sales)" if v else "")
        molecule["evidence_duration"] = molecule.get("resolution_context", "").map(
            lambda v: "Observed (proxy end date = FDA last update, upper bound)" if v else "")
        molecule["evidence_holder_conflict"] = molecule.get("holder_conflict", "").map(lambda v: "Observed" if v else "")
    # Review list: every salt-free family that joins 2+ raw spellings, with the Orange Book check and the split.
    rv["split_applied"] = rv.rld_same.map(lambda v: "N" if v == "Y" else "Y")
    rv["holder_counts_if_split"] = salt_review.holder_counts(rv, package_view)
    rv["groups_after_split"] = [" | ".join(sorted(set(product.loc[product.ingredient_family == k, "ingredient_key"]))) for k in rv.ingredient_key]
    return {
        "ingredient_key_review": rv,
        "precedents": prec,
        "package": package_view,
        "product": product,
        "application": application[application.appl_key.isin(product.appl_key)] if not application.empty else application,
        "shortage_fda": shortage,
        "shortage_link": links,
        "shortage_ashp": ashp_m,
        "label_facts": label_facts,
        "molecule_summary": molecule,
        "recall": rc if rc is not None else pd.DataFrame(),
        "recall_link": recall_link,
    }


def molecule_summary(cfg, pv, shortage, links, ashp, ashp_links, statuses):
    if pv.empty:
        return pd.DataFrame()
    thin = cfg["rules"]["signals"]["thin_competition_max_holders"]
    p = pv.assign(molecule=pv["ingredient_key"] if "ingredient_key" in pv else pv["substance_names"])
    if "dosage_form_group" not in p:
        p["dosage_form_group"] = p["dosage_form"]
    holder = p["holder_company"].where(p["holder_company"].fillna("") != "", "LABELER:" + p["company"].fillna(""))
    p = p.assign(holder_or_labeler=holder)
    for c, d in (("therapeutic_classes", "Unclassified"), ("appl_approval_date", ""), ("recalls_recent", 0)):
        if c not in p:
            p[c] = d
    p["recalls_recent"] = p["recalls_recent"].fillna(0).astype(int)
    recent_since = (pd.Timestamp.today() - pd.DateOffset(months=cfg["rules"].get("approvals", {}).get("recent_months", 24))).strftime("%Y-%m-%d")
    keys = ["molecule", "dosage_form_group"]      # decision L: group, not raw spelling
    if "market" not in p:
        p["market"] = "generic"
    g = p.groupby(keys).agg(
        dosage_forms_raw=("dosage_form", lambda s: "; ".join(sorted(set(s)))),
        molecule_spellings=("substance_names", lambda s: " | ".join(sorted(set(s)))),
        ingredient_family=("ingredient_family" if "ingredient_family" in p else "substance_names", "first"),
        dea_schedule=("dea_schedule" if "dea_schedule" in p else "substance_names",
                      (lambda s: "; ".join(sorted({x for x in s.fillna("") if x}))) if "dea_schedule" in p else (lambda s: "")),
        therapeutic_area=("therapeutic_area", "first"),
        n_packages=("package_ndc_642", "nunique"),
        n_products=("product_ndc_642", "nunique"),
        n_labelers=("company", "nunique"),
        n_applications=("appl_key", "nunique"),
        therapeutic_classes=("therapeutic_classes", classes.union),
        markets=("market", lambda s: set(s)),
    ).reset_index()
    # Competition counts generic holders only (ANDA + NDA authorized generic); brands are listed apart.
    gen = p[p.market == "generic"].copy()
    # Owner decisions Dec 9 (6a, 6b): a package with no Orange Book holder is "holder unknown", never counted as
    # a holder. Holders are split by Orange Book type of their application: RX (any RX product) vs DISCN only.
    # The score uses RX holders. Join is at application level (6c open): an application with RX and DISCN
    # products counts as RX.
    if "ob_type" not in gen:
        gen["ob_type"] = ""
    gen["holder_known"] = gen["holder_company"].fillna("")
    gen["ob_type"] = gen["ob_type"].fillna("")
    gen["holder_rx"] = gen.holder_known.where(gen.ob_type.str.contains("RX") & (gen.holder_known != ""), "")
    gen["holder_discn"] = gen.holder_known.where((gen.ob_type == "DISCN") & (gen.holder_known != ""), "")
    nz = lambda s: {x for x in s if x}
    gh = gen.groupby(keys).agg(
        n_holders=("holder_known", lambda s: len(nz(s))),
        n_holders_rx=("holder_rx", lambda s: len(nz(s))),
        n_holders_discn=("holder_discn", lambda s: len(nz(s))),
        n_packages_holder_unknown=("holder_known", lambda s: int((s == "").sum())),
        holders=("holder_known", lambda s: "; ".join(sorted(nz(s)))),
        newest_appl_approval=("appl_approval_date", lambda s: max([x for x in s if x] or [""])),
        appls_approved_recent=("appl_approval_date", lambda s: len({k for k, d in zip(gen.loc[s.index, "appl_key"], s) if d and d >= recent_since})),
    ).reset_index()
    br = p[p.market == "brand"].groupby(keys).agg(
        n_brand_holders=("holder_or_labeler", "nunique"),
        brand_holders=("holder_or_labeler", lambda s: "; ".join(sorted(set(s)))),
        brand_names=("brand_name", lambda s: "; ".join(sorted({x for x in s if x}))),
    ).reset_index()
    g = g.merge(gh, on=keys, how="left").merge(br, on=keys, how="left")
    nc = ["n_holders", "n_holders_rx", "n_holders_discn", "n_packages_holder_unknown", "appls_approved_recent", "n_brand_holders"]
    g[nc] = g[nc].fillna(0).astype(int)
    # Conflict (6b): a holder whose application is DISCN in Orange Book but still has an active NDC listing.
    cf = gen[gen.holder_discn != ""].groupby(keys).apply(
        lambda d: "; ".join(sorted({f"{h} ({k})" for h, k in zip(d.holder_discn, d.appl_key)}))).rename("holder_conflict").reset_index() \
        if (gen.holder_discn != "").any() else pd.DataFrame(columns=keys + ["holder_conflict"])
    g = g.merge(cf, on=keys, how="left")
    g["holder_conflict"] = g.holder_conflict.fillna("").map(
        lambda v: f"conflict: DISCN in Orange Book, active NDC listing: {v}" if v else "")
    g[["holders", "newest_appl_approval", "brand_holders", "brand_names"]] = g[["holders", "newest_appl_approval", "brand_holders", "brand_names"]].fillna("")
    g["market_type"] = g.pop("markets").map(lambda m: "brand + generic" if {"brand", "generic"} <= m
                                            else "generic only" if "generic" in m else "brand only")

    def count(lk, sh, status_filter):
        if lk is None or lk.empty or sh is None or sh.empty:
            return pd.DataFrame(columns=keys + ["n"])
        x = lk.merge(sh[["shortage_row", "status_std"]], on="shortage_row")
        if status_filter:
            x = x[x.status_std.str.lower().isin(statuses)]
        x = x.merge(p[["package_ndc_642"] + keys], on="package_ndc_642")
        return x.groupby(keys).shortage_row.nunique().rename("n").reset_index()

    fda = count(links, shortage, True).rename(columns={"n": "fda_shortage_records"})
    ash = count(ashp_links, ashp, False).rename(columns={"n": "ashp_shortage_records"})
    g = g.merge(fda, on=keys, how="left").merge(ash, on=keys, how="left")
    g[["fda_shortage_records", "ashp_shortage_records"]] = g[["fda_shortage_records", "ashp_shortage_records"]].fillna(0).astype(int)
    # Third competitor count (owner decision Dec 9): suppliers ASHP shows as available. Source: ashp_manual only.
    if ashp_links is not None and not ashp_links.empty and ashp is not None and not ashp.empty:
        cols = [c for c in ("shortage_row", "company_name", "availability_std", "ashp_update_date") if c in ashp]
        x = ashp_links.merge(ashp[cols], on="shortage_row").merge(p[["package_ndc_642"] + keys], on="package_ndc_642")
        av = x[x.get("availability_std", "") == "available"]
        sa = av.groupby(keys).agg(n_suppliers_ashp_available=("company_name", lambda s: len({v for v in s if v}))).reset_index()
        sd = x.groupby(keys).agg(ashp_update_date_newest=("ashp_update_date", lambda s: max([v for v in s if v] or [""]))).reset_index()
        g = g.merge(sa, on=keys, how="left").merge(sd, on=keys, how="left")
    for c in ("n_suppliers_ashp_available", "ashp_update_date_newest"):
        if c not in g:
            g[c] = 0 if c.startswith("n_") else ""
    g["n_suppliers_ashp_available"] = g.n_suppliers_ashp_available.fillna(0).astype(int)
    g["ashp_update_date_newest"] = g.ashp_update_date_newest.fillna("")
    g["on_fda_list"] = g.fda_shortage_records > 0
    g["on_ashp_list"] = g.ashp_shortage_records > 0
    # Owner decision Dec 9: thin competition counts RX holders only, like the score.
    g["thin_competition"] = (g.n_holders_rx >= 1) & (g.n_holders_rx <= thin)   # brand-only groups have no generic market
    g["signal_strength"] = g.apply(_strength, axis=1)
    from . import insights
    today = pd.Timestamp.today().strftime("%Y-%m-%d")
    lp = cfg["rules"].get("launch_potential", {})
    facts = insights.shortage_facts(shortage, links, pv, cfg["rules"].get("supply", {}).get("reasons", {}),
                                    today, int(lp.get("leaving_months", 12)))
    g, avg = insights.add(g, facts, cfg, today, generic_entries(p))
    g.attrs["holders_average"] = avg
    g["note"] = "Signal only. Not evidence of a commercially viable opportunity (no sales data in scope)."
    return g.sort_values(["signal_strength", "n_holders"], ascending=[False, True])


def generic_entries(p: pd.DataFrame) -> pd.DataFrame:
    """One row per generic application of a drug group: appl_key, Drugs@FDA approval date, holder."""
    cols = ["molecule", "dosage_form_group", "appl_key", "approval_date", "holder"]
    if p.empty or "appl_key" not in p:
        return pd.DataFrame(columns=cols)
    gen = p[(p.market == "generic") & (p.appl_key.fillna("") != "")]
    return (gen.assign(approval_date=gen.appl_approval_date.fillna("").astype(str), holder=gen.holder_or_labeler)
            [cols].drop_duplicates(["molecule", "dosage_form_group", "appl_key"]))


def _strength(r) -> int:
    """Transparent count of signals, not a business score. Scoring belongs to
    the Opportunity Prioritization role."""
    return int(r.on_fda_list) + int(r.on_ashp_list) + int(r.thin_competition)
