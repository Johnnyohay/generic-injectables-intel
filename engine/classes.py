"""Therapeutic class TAGS (Dec 8). No record is dropped: each product, package, drug group and
shortage record gets a '; '-joined list of classes from config/therapeutic_classes.yaml."""
import re

import pandas as pd

UNCLASSIFIED = "Unclassified"


def _words_re(words):
    words = [w for w in (words or []) if str(w).strip()]
    if not words:
        return None
    return re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")(?![A-Za-z])", re.I)


def _compiled(cfg):
    out = []
    for c in (cfg.get("therapeutic_classes") or {}).get("classes", []):
        out.append((c["name"], _words_re(c.get("pharm_class_keywords")),
                    {str(s).upper() for s in c.get("substances") or []} | {_base(s) for s in c.get("substances") or []},
                    {str(s).strip().lower() for s in c.get("shortage_categories") or []}))
    return out


def _base(name) -> str:
    from .context import base
    return base(name)


def tag_products(cfg, product: pd.DataFrame) -> pd.Series:
    cls = _compiled(cfg)
    out = []
    for pc, subs in zip(product.get("pharm_class", pd.Series([""] * len(product))).fillna(""),
                        product["substance_names"].fillna("")):
        s = {x.strip().upper() for x in str(subs).split(";") if x.strip()}
        s |= {_base(x) for x in s}          # Dec 15: salt forms match too (SUGAMMADEX SODIUM -> SUGAMMADEX)
        hits = [n for n, rx, names, _ in cls if (rx is not None and rx.search(str(pc))) or (s & names)]
        out.append("; ".join(hits) if hits else UNCLASSIFIED)
    return pd.Series(out, index=product.index)


def tag_shortages(cfg, shortage: pd.DataFrame) -> pd.Series:
    cls = _compiled(cfg)
    out = []
    for cat in shortage.get("therapeutic_category", pd.Series([""] * len(shortage))).fillna(""):
        c = {x.strip().lower() for x in str(cat).split(";") if x.strip()}
        hits = [n for n, _, _, cats in cls if c & cats]
        out.append("; ".join(hits) if hits else UNCLASSIFIED)
    return pd.Series(out, index=shortage.index)


def union(values) -> str:
    s = sorted({x.strip() for v in values for x in str(v).split(";") if x.strip()} - {UNCLASSIFIED})
    return "; ".join(s) if s else UNCLASSIFIED
