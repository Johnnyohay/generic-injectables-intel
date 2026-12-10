"""NDC excluded file (decision Dec 9): FDA's list of NDC product records taken out of the NDC Directory
(Products_excluded.txt, Packages_excluded.txt). Kept as RAW only: archived every day, never joined.
It makes the "recent exits" count reproducible. Counts are rows (product records) and product codes, a floor.
"""
import io
import zipfile
from datetime import date, timedelta

import pandas as pd


def _products(files) -> pd.DataFrame:
    for f in files or []:
        try:
            z = zipfile.ZipFile(f)
        except (zipfile.BadZipFile, OSError):
            continue
        name = next((n for n in z.namelist() if n.lower() == "products_excluded.txt"), None)
        if name:
            return pd.read_csv(io.BytesIO(z.read(name)), sep="\t", dtype=str, encoding="latin-1").fillna("")
    return pd.DataFrame()


def _count(ex: pd.DataFrame, inj: pd.DataFrame, today: str, months: int, suffix: str) -> list:
    keys = set("A" + inj.appl_no.str.zfill(6))
    a = ex[ex.MARKETINGCATEGORYNAME.str.upper() == "ANDA"].copy()
    a["k"] = "A" + a.APPLICATIONNUMBER.str.upper().str.replace("ANDA", "", regex=False).str.zfill(6)
    g = a[a.k.isin(keys)]
    end = pd.to_datetime(g.ENDMARKETINGDATE, format="%Y%m%d", errors="coerce")
    start = (date.fromisoformat(today) - timedelta(days=round(months * 365.25 / 12))).isoformat()
    last = (end >= start) & (end <= today)
    x = g[last]
    flags = x.NDC_EXCLUDE_FLAG.value_counts().to_dict()
    return [(f"excluded_anda_injectable_records{suffix}", len(g)),
            (f"excluded_anda_injectable_product_codes{suffix}", int(g.PRODUCTNDC.nunique())),
            (f"excluded_anda_injectable_end_last_{months}m_records{suffix}", int(last.sum())),
            (f"excluded_anda_injectable_end_last_{months}m_product_codes{suffix}", int(x.PRODUCTNDC.nunique())),
            (f"excluded_anda_injectable_end_last_{months}m_flags{suffix}", "; ".join(f"{k} {v}" for k, v in sorted(flags.items())))]


def metrics(files, application: pd.DataFrame, today: str, months: int = 12) -> list:
    """Generic (ANDA) injectable records in the excluded file. Injectable = the ANDA has an injectable route
    in Orange Book. Owner decision Dec 9: the main counts use ALL injection routes (INJECTION, INTRAVENOUS,
    SUBCUTANEOUS, ...). The old narrow filter (route text contains "INJECT", used for the Dec 4 "249" and the
    Dec 9 "251") is logged next to it with the suffix _narrow_inject_filter, so old numbers stay explainable."""
    from .salt_review import INJECTABLE_ROUTES
    ex = _products(files)
    if ex.empty or application is None or application.empty:
        return []
    anda = application[application.appl_type == "A"]
    route = anda.df_route.fillna("").str.upper().str.split(";").str[-1].fillna("")
    full = anda[route.str.contains(INJECTABLE_ROUTES)]
    narrow = anda[anda.df_route.fillna("").str.upper().str.contains("INJECT")]
    return _count(ex, full, today, months, "") + _count(ex, narrow, today, months, "_narrow_inject_filter")
