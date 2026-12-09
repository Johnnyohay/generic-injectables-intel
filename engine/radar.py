"""Radar: news context from the "radar" subject of the learning hub (a separate project).

The hub publishes its stories as JSON in a public repo. This module reads that file and links
each story to our drug groups (ingredient named in the story) and to approval holders (company
named in the story). It only adds context labels. It never changes the scope, the joins or the
signals, and it is not one of the case's approved FDA sources.

Labels (radar_label in molecule_summary, label in radar_mentions):
  drug in the news                     the ingredient is named in a story
  shortage in the news + FDA list      a story about a shortage names the drug, and the drug is on the FDA list
  shortage in the news, not on FDA list   a story about a shortage names the drug, but the FDA list does not have it
  approval in the news + recent appr.  a story about an approval names the drug, and Drugs@FDA has an approval in the window
  holder in the news (thin market)     a company that is one of the few approval holders of a thin-competition
                                       group is named in a story about supply or a market event (shortage, recall, plant, launch, deal...)
                                       and the story names none of our drugs
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .raw import _get

COLUMNS = ["molecule", "dosage_form_group", "match_on", "matched_term", "label", "story_date",
           "story_title", "story_url", "story_type", "story_id"]

SALT_WORDS = {"HYDROCHLORIDE", "HCL", "SODIUM", "POTASSIUM", "SULFATE", "PHOSPHATE", "ACETATE", "CITRATE",
              "MESYLATE", "TARTRATE", "BROMIDE", "CHLORIDE", "SUCCINATE", "LACTATE", "MALEATE", "CALCIUM",
              "MAGNESIUM", "DISODIUM", "MONOHYDRATE", "DIHYDRATE", "ANHYDROUS", "TROMETHAMINE", "BESYLATE",
              "FUMARATE", "GLUCONATE", "DECANOATE", "EDISYLATE", "METHYLSULFATE", "HYCLATE", "PENTAHYDRATE",
              "TRIHYDRATE", "LIPOSOMAL", "MONOBASIC", "DIBASIC", "HEPTAHYDRATE", "HEXAHYDRATE", "AND", "IN", "WATER", "FOR", "INJECTION", "USP"}
COMPANY_WORDS = {"INC", "LLC", "LTD", "LIMITED", "CORP", "CORPORATION", "CO", "COMPANY", "USA", "US", "PLC", "AG",
                 "SA", "GMBH", "PVT", "PRIVATE", "PHARMACEUTICALS", "PHARMACEUTICAL", "PHARMA", "LABORATORIES",
                 "LABS", "HOLDINGS", "GROUP", "THE", "OF", "AN", "AND", "DIV", "DIVISION", "SUB", "AMERICA", "NORTH", "INDUSTRIES", "HEALTHCARE"}


def fetch(src: dict, out_dir: Path) -> list:
    """updates.json (stories), companies.json (radar's watch list), sectors.json (theme heat)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    base = src["url"].rsplit("/", 1)[0]
    files = []
    for name in ["updates.json"] + list(src.get("extra_files", [])):
        data = _get(f"{base}/{name}").json()
        if not isinstance(data, list):
            raise ValueError(f"radar {name} is not a list")
        f = out_dir / name
        f.write_text(json.dumps(data, indent=1))
        files.append(f)
    return files


def load(files, name: str = "updates.json") -> list:
    for f in files or []:
        if Path(f).name == name:
            return json.loads(Path(f).read_text())
    return []


def watch_terms(entities: list) -> dict:
    """Radar's watch list: entities of kind drug whose name or alias is one word or more.
    Returns {UPPER TERM: entity name}."""
    out = {}
    for e in entities or []:
        if e.get("kind") != "drug":
            continue
        for t in [e.get("name", "")] + list(e.get("aliases") or []):
            t = str(t).upper().strip()
            if len(t) >= 5:
                out[t] = e.get("name", t)
    return out


def add_watch_and_theme(molecule: pd.DataFrame, entities: list, sectors: list, src: dict) -> pd.DataFrame:
    """radar_watch: the drug (ingredient term) is on radar's watch list.
    radar_theme: a radar theme mapped to one of the drug's therapeutic classes is hot."""
    m = molecule.copy()
    terms = watch_terms(entities)
    stop = {s.upper() for s in src.get("drug_terms_ignore", [])}

    def watched(mol):
        hits = sorted({terms[t] for t in drug_terms(mol, stop) if t in terms}
                      | {terms[t] for t in terms if _has(str(mol).upper(), t)})
        return "; ".join(hits)
    m["radar_watch"] = m.molecule.map(watched)
    heat_min = int(src.get("theme_heat_min", 4))
    cmap = src.get("theme_to_class", {})
    hot = {sid: s.get("heat", 0) for s in sectors or [] for sid in [s.get("id")] if sid in cmap and s.get("heat", 0) >= heat_min}

    def theme(classes):
        cl = {c.strip() for c in str(classes).split(";")}
        return "; ".join(f"{sid} theme heat {h}" for sid, h in sorted(hot.items()) if cmap[sid] in cl)
    m["radar_theme"] = m.therapeutic_classes.map(theme)
    return m


def drug_terms(molecule: str, stop: set) -> list:
    """'PIPERACILLIN SODIUM; TAZOBACTAM SODIUM' -> ['PIPERACILLIN', 'TAZOBACTAM']."""
    out = []
    for part in str(molecule).split(";"):
        words = [w for w in re.findall(r"[A-Z0-9\-]+", part.upper()) if w not in SALT_WORDS]
        term = " ".join(words).strip()
        if len(term) >= 5 and term not in stop:
            out.append(term)
    return out


def company_term(name: str) -> str:
    words = [w for w in re.findall(r"[A-Z0-9]+", str(name).upper()) if w not in COMPANY_WORDS]
    t = " ".join(words[:2]).strip()
    return t if len(t) >= 5 else ""


def _has(text: str, term: str) -> bool:
    return re.search(r"(?<![A-Z0-9])" + re.escape(term) + r"(?![A-Z0-9])", text) is not None


def link(stories: list, molecule: pd.DataFrame, cfg_src: dict, today: str) -> pd.DataFrame:
    if not stories or molecule is None or molecule.empty:
        return pd.DataFrame(columns=COLUMNS)
    since = (date.fromisoformat(today) - timedelta(days=int(cfg_src.get("window_days", 30)))).isoformat()
    stop = {s.upper() for s in cfg_src.get("drug_terms_ignore", [])}
    shortage_words = [w.upper() for w in cfg_src.get("shortage_words", ["SHORTAGE"])]
    approval_words = [w.upper() for w in cfg_src.get("approval_words", ["APPROV"])]
    holder_words = [w.upper() for w in cfg_src.get("holder_story_words", ["SHORTAGE", "RECALL", "DISCONTINU", "PLANT",
                    "FACILITY", "WARNING LETTER", "ACQUI", "DIVEST", "SUPPLY", "MANUFACTUR", "LAUNCH", "APPROV", "EXIT"])]
    terms = {}
    holders = {}
    for r in molecule.itertuples():
        key = (r.molecule, r.dosage_form_group)
        for t in drug_terms(r.molecule, stop):
            terms.setdefault(t, []).append(r)
        if str(r.thin_competition).upper() != "TRUE":
            continue
        for h in str(r.holders).split(";"):
            ct = company_term(h)
            if ct:
                holders.setdefault(ct, []).append(r)
    rows = []
    for s in stories:
        d = str(s.get("d", ""))[:10]
        if d < since:
            continue
        text = " ".join([str(s.get("title", "")), str(s.get("body", "")), str(s.get("why", ""))]).upper()
        orgs = " | ".join(str(x) for x in (s.get("companies") or []) + (s.get("orgs") or [])).upper()
        url = (s.get("src") or {}).get("u", "")
        base = {"story_date": d, "story_title": s.get("title", ""), "story_url": url,
                "story_type": s.get("type", ""), "story_id": s.get("id", "")}
        hit_groups = set()
        for t, groups in terms.items():
            if not _has(text, t):
                continue
            for r in groups:
                label = "drug in the news"
                if any(w in text for w in shortage_words):
                    label = ("shortage in the news + FDA list" if str(r.on_fda_list).upper() == "TRUE"
                             else "shortage in the news, not on FDA list")
                elif any(w in text for w in approval_words) and int(getattr(r, "appls_approved_recent", 0) or 0) > 0:
                    label = "approval in the news + recent approval"
                rows.append(dict(base, molecule=r.molecule, dosage_form_group=r.dosage_form_group,
                                 match_on="drug", matched_term=t, label=label))
                hit_groups.add((r.molecule, r.dosage_form_group))
        for ct, groups in holders.items():
            if hit_groups:
                break  # the story names a drug we track: link it to that drug only, not to the company's other drugs
            if not any(w in text for w in holder_words):
                break  # a company story with no supply or market event (for example earnings) gets no holder label
            if not (_has(orgs, ct) or _has(text, ct)):
                continue
            for r in groups:
                if (r.molecule, r.dosage_form_group) in hit_groups:
                    continue
                rows.append(dict(base, molecule=r.molecule, dosage_form_group=r.dosage_form_group,
                                 match_on="holder", matched_term=ct, label="holder in the news (thin market)"))
    out = pd.DataFrame(rows, columns=COLUMNS).drop_duplicates(["molecule", "dosage_form_group", "story_id"])
    return out.sort_values(["story_date", "molecule"], ascending=[False, True]).reset_index(drop=True)


LABEL_RANK = ["shortage in the news, not on FDA list", "shortage in the news + FDA list", "approval in the news + recent approval", "drug in the news", "holder in the news (thin market)"]


def add_to_summary(molecule: pd.DataFrame, mentions: pd.DataFrame) -> pd.DataFrame:
    m = molecule.copy()
    for c, d in (("radar_drug_mentions", 0), ("radar_holder_mentions", 0), ("radar_label", ""), ("radar_latest", "")):
        m[c] = d
    if mentions.empty or m.empty:
        return m
    keys = ["molecule", "dosage_form_group"]
    g = mentions.groupby(keys)
    agg = pd.DataFrame({
        "radar_drug_mentions": g.apply(lambda x: int((x.match_on == "drug").sum())),
        "radar_holder_mentions": g.apply(lambda x: int((x.match_on == "holder").sum())),
        "radar_label": g.label.apply(lambda s: min(s, key=LABEL_RANK.index)),
        "radar_latest": g.story_date.max(),
    }).reset_index()
    m = m.drop(columns=["radar_drug_mentions", "radar_holder_mentions", "radar_label", "radar_latest"]).merge(agg, on=keys, how="left")
    m["radar_drug_mentions"] = m.radar_drug_mentions.fillna(0).astype(int)
    m["radar_holder_mentions"] = m.radar_holder_mentions.fillna(0).astype(int)
    m["radar_label"] = m.radar_label.fillna("")
    m["radar_latest"] = m.radar_latest.fillna("")
    return m


def combine(m: pd.DataFrame) -> pd.DataFrame:
    """radar_flag TRUE when any radar link exists; radar_correlation = every link in one text."""
    m = m.copy()
    for c in ("radar_label", "radar_watch", "radar_theme"):
        if c not in m:
            m[c] = ""
    def text(r):
        parts = []
        if r.radar_label:
            parts.append(r.radar_label)
        if r.radar_watch:
            parts.append("on radar watch list: " + r.radar_watch)
        if r.radar_theme:
            parts.append(r.radar_theme)
        return "; ".join(parts)
    m["radar_correlation"] = m.apply(text, axis=1) if len(m) else ""
    m["radar_flag"] = m["radar_correlation"] != ""
    return m
