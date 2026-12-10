"""Deterministic normalization rules (the 'adapted' layer). No AI here."""
import re

_SEGMENT_WIDTHS = (6, 4, 2)  # FDA final rule (March 2026): uniform 6-4-2 NDC


def ndc_642(ndc) -> str:
    """Convert a hyphenated NDC (4-4-2, 5-3-2, 5-4-1, product 'LLLLL-PPPP') to the
    uniform 12-digit 6-4-2 format by left-padding each segment with zeros, as the
    FDA final rule describes. Returns '' if the input cannot be read safely.
    Un-hyphenated input is rejected on purpose: without hyphens the segment
    boundaries are ambiguous."""
    if ndc is None:
        return ""
    s = str(ndc).strip()
    parts = s.split("-")
    if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
        return ""
    out = []
    for part, width in zip(parts, _SEGMENT_WIDTHS):
        if len(part) > width:
            return ""
        out.append(part.zfill(width))
    return "-".join(out)


_APPL_PREFIX = {"ANDA": "A", "NDA": "N", "BLA": "B"}


def appl_key(application_number=None, appl_type=None, appl_no=None) -> str:
    """One join key for applications across sources.
    NDC/openFDA give 'ANDA075243'; Orange Book gives type 'A' + number '075243'.
    Both become 'A075243'."""
    if application_number:
        m = re.match(r"^\s*(ANDA|NDA|BLA)\s*0*(\d+)\s*$", str(application_number).upper())
        if not m:
            return ""
        return _APPL_PREFIX[m.group(1)] + m.group(2).zfill(6)
    if appl_type and appl_no:
        t = str(appl_type).strip().upper()[:1]
        n = re.sub(r"\D", "", str(appl_no))
        if t in ("A", "N", "B") and n:
            return t + n.zfill(6)
    return ""


def clean_name(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip().upper()


def split_multi(value, sep=";") -> list:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [clean_name(v) for v in value if str(v).strip()]
    return [clean_name(v) for v in str(value).split(sep) if v.strip()]


_CONTAINERS = ("VIAL", "AMPULE", "AMPUL", "SYRINGE", "BAG", "CARTRIDGE", "BOTTLE", "PEN", "KIT")
_FILL = re.compile(r"([\d.]+)\s*(mL|L)\s+in\s+1\s+([A-Z][A-Z ,\-]*)", re.IGNORECASE)
_COUNT = re.compile(r"^\s*(\d+)\s+([A-Z][A-Z ,\-]*?)\s+in\s+1\s+(CARTON|BOX|CASE|TRAY|PACKAGE)", re.IGNORECASE)


def package_facts(description: str) -> dict:
    """Read container type, fill volume and units per pack from an NDC package
    description, e.g. '10 VIAL in 1 CARTON (...) > 10 mL in 1 VIAL (...)'.
    Fixed rules only. Returns empty values when the text does not match."""
    d = description or ""
    facts = {"container_type": "", "fill_volume_ml": "", "units_per_pack": "", "rule": ""}
    m = _FILL.search(d)
    if m:
        vol = float(m.group(1)) * (1000 if m.group(2).upper() == "L" else 1)
        facts["fill_volume_ml"] = f"{vol:g}"
        facts["container_type"] = _container(m.group(3))
        facts["rule"] = "fill_regex"
    c = _COUNT.search(d)
    if c:
        facts["units_per_pack"] = c.group(1)
        if not facts["container_type"]:
            facts["container_type"] = _container(c.group(2))
        facts["rule"] = (facts["rule"] + "+count_regex").strip("+")
    return facts


def _container(text: str) -> str:
    t = text.upper()
    for c in _CONTAINERS:
        if c in t:
            return "AMPULE" if c == "AMPUL" else c
    return ""


def company_clean(value, rules: dict) -> str:
    """Fixed company-name cleaning (decision D, step 1): upper case, remove the
    listed characters, then remove legal suffixes from the end (repeatedly).
    'Hospira, Inc.' and 'Hospira, Inc' both become 'HOSPIRA'."""
    s = clean_name(value)
    if not s:
        return ""
    for ch in rules.get("remove_characters", ""):
        s = s.replace(ch, " ")
    s = re.sub(r"\s+", " ", s).strip()
    suffixes = sorted({clean_name(x) for x in rules.get("legal_suffixes", []) + rules.get("trailing_words", [])},
                      key=len, reverse=True)
    changed = True
    while changed:
        changed = False
        for suf in suffixes:
            if s.endswith(" " + suf):
                s = s[: -len(suf) - 1].strip()
                changed = True
                break
    return s


def category(value, patterns: dict) -> str:
    """Map free text to a fixed category (first pattern contained in the text wins).
    Blank or no match -> 'unknown'. The raw text is kept by the caller."""
    t = str(value or "").strip().lower()
    if not t:
        return "unknown"
    for cat, pats in patterns.items():
        if any(p.lower() in t for p in pats):
            return cat
    return "unknown"


def form_group(dosage_form: str, title: str, groups_cfg: dict) -> tuple:
    """(group, how). how = 'mapping' | 'label title' | 'unspecified: <reason>' (decision L).
    Bare spellings listed in resolve_from_label_title are settled only from the label title."""
    form = clean_name(dosage_form)
    unspec = groups_cfg.get("unspecified_group", "unspecified")
    res = (groups_cfg.get("resolve_from_label_title") or {}).get(form)
    if res:
        t = " " + re.sub(r"\s+", " ", str(title or "").upper()) + " "
        if not t.strip():
            return unspec, "unspecified: no label title"
        for ph in res.get("ignore_phrases") or []:
            t = t.replace(ph.upper(), " ")
        for w in res.get("unclear_words") or []:
            if re.search(r"\b" + re.escape(w.upper()) + r"\b", t):
                return unspec, f"unspecified: label title has '{w}'"
        for rule in res.get("rules") or []:
            if re.search(r"\b" + re.escape(rule["contains"].upper()) + r"\b", t):
                return rule["group"], "label title"
        return res.get("otherwise", unspec), "unspecified: label title does not say"
    for g, forms in (groups_cfg.get("groups") or {}).items():
        if form in {clean_name(f) for f in forms}:
            return g, "mapping"
    return unspec, "unspecified: spelling not in config/dosage_form_groups.yaml"


def has_word(text: str, words) -> str:
    """First word of the list found in text as a whole word ('' if none)."""
    t = str(text or "").upper()
    for w in words or []:
        if re.search(r"(?<![A-Z])" + re.escape(w.upper()) + r"(?![A-Z])", t):
            return w
    return ""


def ingredient_key(substance_names, salt_words) -> str:
    """Salt-free ingredient key for drug groups (decision Dec 9), next to the raw text.
    'VANCOMYCIN HYDROCHLORIDE' -> 'VANCOMYCIN'. A part that is only salt words
    ('SODIUM CHLORIDE', 'MAGNESIUM SULFATE') stays as it is. Parts are sorted and de-duplicated."""
    salt = {w.upper() for w in salt_words or []}
    out = set()
    for part in split_multi(substance_names):
        words = re.findall(r"[A-Z0-9\-]+", part.upper())
        kept = [w for w in words if w not in salt]
        out.add(" ".join(kept) if kept else " ".join(words))
    return "; ".join(sorted(x for x in out if x))
