"""AI analyst (owner request Dec 12): reads the day's data and writes two tables.

1. radar_geo: each radar news story tagged with the country where the event happens and a theme,
   so the dashboard can show a world map. The radar feed has no country field; the model reads the
   title and the text. Tags are kept in data/snapshots/radar_geo.csv, so a story is tagged once.
2. ai_insights: 3 to 6 short insights from a fact pack built from the engine's own tables.
   Every number and every drug group in an insight is checked against the fact pack by code.
   An insight that fails the check is dropped and counted in run_metrics.

Rules:
- Context only. It never changes the scope, the joins, the ranking (launch_potential) or the signals.
- Output is marked ai_written = TRUE, verified = FALSE. A person checks it.
- Off unless config rules.yaml -> analyst.enabled is true AND the API key is set.
- Provider (rules.yaml -> analyst): ollama (an open model run inside the daily GitHub run: free,
  no account, no key), groq or gemini (free tiers, need a free key), xai or anthropic (paid).
"""
import json
import os
import re
from pathlib import Path

import pandas as pd
import requests

GEO_COLUMNS = ["story_id", "story_date", "story_title", "story_url", "source_name", "story_type", "radar_sectors",
               "country_iso3", "country_name", "theme", "relevance", "why_it_matters", "provider", "model", "tagged_on"]
INSIGHT_COLUMNS = ["run_date", "rank", "category", "headline", "detail", "so_what", "drug_groups", "figures",
                   "check", "ai_written", "verified", "provider", "model"]
THEMES = ["shortage", "supply and manufacturing", "recall and quality", "approval and regulation",
          "pricing and policy", "antimicrobial resistance", "clinical and research", "market and deals", "other"]
CATEGORIES = ["opportunity", "supply risk", "competition", "change since last run", "world news", "data caution"]
GEO_FILE = "radar_geo.csv"
GLOBAL = "WLD"


# ---------------------------------------------------------------- model call

# OpenAI-style chat endpoints. github: GitHub Models, retired by GitHub in July 2026 (kept for the record).
URLS = {"groq": "https://api.groq.com/openai/v1/chat/completions",
        "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "xai": "https://api.x.ai/v1/chat/completions",
        "github": "https://models.github.ai/inference/chat/completions"}
KEY_ENV = {"ollama": "OLLAMA_READY", "groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY", "xai": "XAI_API_KEY",
           "github": "GITHUB_MODELS_TOKEN", "anthropic": "ANTHROPIC_API_KEY"}


def _settings(cfg: dict) -> dict:
    a = dict(cfg["rules"].get("analyst", {}) or {})
    a.setdefault("provider", "groq")
    a.setdefault("model", "openai/gpt-oss-120b")
    a.setdefault("api_key_env", KEY_ENV.get(a["provider"], "ANALYST_API_KEY"))
    return a


def enabled(cfg: dict) -> bool:
    a = _settings(cfg)
    return bool(a.get("enabled")) and bool(os.environ.get(a["api_key_env"]))


USED = {}   # the model that answered last (a fallback model can answer)


def ask(cfg: dict, system: str, user: str, max_tokens: int = 3000) -> str:
    """One model call. Returns the reply text. Raises on an HTTP error.
    Free tiers: when a model is busy or out of its daily quota (HTTP 429), or the request is too
    large for it (413), the next model in analyst.fallback_models is tried."""
    a = _settings(cfg)
    key = os.environ[a["api_key_env"]]
    if a["provider"] == "ollama":
        return _ollama(a, system, user, max_tokens)
    if a["provider"] == "anthropic":
        r = requests.post("https://api.anthropic.com/v1/messages",
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": a["model"], "max_tokens": max_tokens, "system": system,
                                "messages": [{"role": "user", "content": user}]},
                          timeout=180)
        r.raise_for_status()
        USED["model"] = a["model"]
        return next(b["text"] for b in r.json().get("content", []) if b.get("type") == "text")
    url = a.get("url") or URLS[a["provider"]]
    last = None
    for model in [a["model"]] + list(a.get("fallback_models") or []):
        try:
            out = _openai_style(url, key, model, system, user, max_tokens)
            USED["model"] = model
            return out
        except requests.HTTPError as e:
            last = e
            if e.response is None or e.response.status_code not in (413, 429, 503):
                raise
            print(f"analyst: {model} returned {e.response.status_code}, trying the next model")
    raise last


def _ollama(a: dict, system: str, user: str, max_tokens: int) -> str:
    """A local open model served by Ollama (free, no account, no key). In the daily run the workflow
    starts it and sets OLLAMA_READY=1. JSON output, no thinking step, a context large enough for the fact pack."""
    r = requests.post(a.get("url", "http://localhost:11434/api/chat"),
                      json={"model": a["model"], "stream": False, "think": False,
                            **({"format": "json"} if a.get("json_mode") else {}),   # some versions refuse it (501)
                            "options": {"temperature": 0.2, "num_ctx": int(a.get("num_ctx", 12288)), "num_predict": max_tokens},
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
                      timeout=int(a.get("timeout_seconds", 1200)))
    r.raise_for_status()
    USED["model"] = a["model"]
    body = r.json()
    print(f"analyst: {a['model']} read {body.get('prompt_eval_count')} tokens in {body.get('prompt_eval_duration', 0) / 1e9:.0f}s, "
          f"wrote {body.get('eval_count')} in {body.get('eval_duration', 0) / 1e9:.0f}s")
    return body["message"]["content"]


def _openai_style(url: str, key: str, model: str, system: str, user: str, max_tokens: int) -> str:
    r = requests.post(url, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      json={"model": model, "temperature": 0.2, "max_tokens": max_tokens,
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
                      timeout=180)
    r.raise_for_status()
    try:
        return r.json()["choices"][0]["message"]["content"]
    except ValueError:
        raise ValueError(f"{url} answered without JSON: {r.text[:80]!r}") from None


def parse_json(text: str):
    """The first JSON object or list in the reply (models can wrap it in a code fence)."""
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M)
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON in reply")
    s = min(starts)
    e = max(text.rfind("}"), text.rfind("]"))
    return json.loads(text[s:e + 1])


# ---------------------------------------------------------------- 1. radar stories -> country + theme

GEO_SYSTEM = (
    "You tag pharmaceutical news stories. For each story, give the country where the event happens "
    "(ISO 3166-1 alpha-3 code, for example USA, IND, NGA, GBR). Use WLD when the story is global or about "
    "many countries, and an empty string when the text does not say. Do not guess from the source name alone. "
    "Pick one theme from this list: " + ", ".join(THEMES) + ". "
    "relevance: 2 = directly about injectable or hospital drugs, their supply, shortages, quality or approvals; "
    "1 = pharma context (policy, pricing, resistance trends); 0 = not about medicines. "
    "why: one short plain sentence on why it matters for a generic injectable supplier, using only the story text. "
    "Return JSON only: {\"tags\": [{\"id\": ..., \"country\": ..., \"theme\": ..., \"relevance\": 0, \"why\": ...}]}"
)


def tag_stories(cfg: dict, stories: list, known: pd.DataFrame, countries: dict, today: str) -> pd.DataFrame:
    """Tags only the stories not in `known`. countries: {ISO3: name} for the check."""
    a = _settings(cfg)
    done = set(known.story_id) if known is not None and not known.empty else set()
    todo = [s for s in stories if s.get("id") and s["id"] not in done]
    rows = []
    import time
    t0, budget, size = time.time(), int(a.get("tagging_seconds_max", 1500)), int(a.get("tagging_batch", 15))
    for i in range(0, len(todo), size):         # small batches: short prompts, short replies
        if time.time() - t0 > budget:
            print(f"analyst: tagging time budget used; {len(todo) - i} stories wait for the next run")
            break
        batch = todo[i:i + size]
        payload = [{"id": s["id"], "title": s.get("title", ""), "text": str(s.get("body", ""))[:400],
                    "source": (s.get("src") or {}).get("t", ""), "orgs": s.get("orgs") or s.get("companies") or []}
                   for s in batch]
        try:
            tags = parse_json(ask(cfg, GEO_SYSTEM, json.dumps(payload, ensure_ascii=False))).get("tags", [])
        except Exception as e:  # noqa: BLE001 (one failed batch must not stop the run)
            print(f"analyst: radar tagging batch failed: {type(e).__name__}: {e}")
            continue
        by_id = {t.get("id"): t for t in tags if isinstance(t, dict)}
        for s in batch:
            t = by_id.get(s["id"])
            if not t:
                continue
            iso = str(t.get("country", "")).upper().strip()
            iso = iso if iso == GLOBAL or iso in countries else ""
            theme = t.get("theme") if t.get("theme") in THEMES else "other"
            try:
                rel = max(0, min(2, int(t.get("relevance", 0))))
            except (TypeError, ValueError):
                rel = 0
            rows.append({"story_id": s["id"], "story_date": s.get("d", ""), "story_title": s.get("title", ""),
                         "story_url": (s.get("src") or {}).get("u", ""), "source_name": (s.get("src") or {}).get("t", ""),
                         "story_type": s.get("type", ""), "radar_sectors": ", ".join(s.get("sectors") or []),
                         "country_iso3": iso, "country_name": "Global" if iso == GLOBAL else countries.get(iso, ""),
                         "theme": theme, "relevance": rel, "why_it_matters": _clean(t.get("why", "")),
                         "provider": a["provider"], "model": USED.get("model", a["model"]), "tagged_on": today})
    new = pd.DataFrame(rows, columns=GEO_COLUMNS)
    allrows = pd.concat([known, new], ignore_index=True) if known is not None and not known.empty else new
    return allrows.drop_duplicates("story_id", keep="last")


# ---------------------------------------------------------------- 2. fact pack -> insights

def _n(s, default=0):
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return default


def short(m) -> str:
    """A long multi-ingredient name in short form: first ingredient + how many more."""
    parts = [x.strip() for x in str(m).split(";") if x.strip()]
    return parts[0] + f" + {len(parts) - 1} more" if len(parts) > 2 else "; ".join(parts)


def fact_pack(joined: dict, prev_ms, geo: pd.DataFrame, today: str, prev_day: str = "") -> dict:
    """The only facts the model may use. Kept small (Dec 14): on a runner with no GPU the model's time
    grows with every word it reads, so the pack holds one-line facts, not tables."""
    ms = joined["molecule_summary"].copy()
    ms["lp"] = ms.get("launch_potential", pd.Series(0, index=ms.index)).map(_n)
    sh = joined.get("shortage_fda", pd.DataFrame())
    col = lambda c: ms.get(c, pd.Series("", index=ms.index)).fillna("").astype(str)
    cnt = lambda c, n=5: {str(k): int(v) for k, v in col(c).str.split(":").str[0].str.split(",").str[0]
                          .str.strip().replace("", "none").value_counts().head(n).items()}
    yes = lambda c: col(c).str.upper().eq("TRUE")
    top = ms.sort_values(["lp", "molecule"], ascending=[False, True]).head(8)
    lic = {}
    cd = joined.get("context_drug")
    if cd is not None and not cd.empty and "license_level" in cd:
        lic = {(r.molecule, r.dosage_form_group): (r.license_level, r.license_barriers) for r in cd.itertuples()}
    facts = {
        "run_date": today,
        "totals": {
            "drug_groups": len(ms),
            "on_fda_shortage_list": int(yes("on_fda_list").sum()),
            "thin_competition": int(yes("thin_competition").sum()),
            "launch_potential_7_or_more": int((ms.lp >= 7).sum()),
            "fda_shortage_records": len(sh),
            "fda_shortage_current": int((sh.get("status_std", pd.Series(dtype=str)) == "current").sum()),
            "fda_shortage_discontinuing": int((sh.get("status_std", pd.Series(dtype=str)) == "discontinuing").sum()),
        },
        "bottom_line_facts": bottom_line(ms),
        # Owner rule (Dec 14, all runs): the dashboard already shows these totals; an insight must not repeat them.
        "dashboard_already_shows": shown_totals(ms),
        "top_8_by_points": [
            f"{short(r.molecule)} | {r.dosage_form_group} | {r.lp} points | {getattr(r, 'n_holders_rx', '')} RX holders | "
            f"on FDA list: {'yes' if str(getattr(r, 'on_fda_list', '')).upper() == 'TRUE' else 'no'} | "
            f"first posted {getattr(r, 'shortage_first_posted', '') or 'n/a'} | trend {getattr(r, 'trend', '') or 'none'} | "
            f"driver {getattr(r, 'shortage_driver', '') or 'n/a'} | "
            f"license {lic.get((r.molecule, r.dosage_form_group), ('not checked',))[0]}"
            for r in top.itertuples()],
        "counts": {"trend": cnt("trend"), "shortage_driver": cnt("shortage_driver"), "supply_label": cnt("supply_label", 4)},
    }
    if lic:
        # Owner rule (Dec 14): raise drugs where licenses are hard to get (DEA Schedule II, radioactive, patents, exclusivity)
        real = ms[_real(ms)[1]] if len(ms) else ms
        keys = list(dict.fromkeys([(r.molecule, r.dosage_form_group) for r in top.itertuples()] +
                                  [(r.molecule, r.dosage_form_group) for r in real.itertuples()]))
        facts["hard_licenses_top_and_real_openings"] = [
            f"{short(m)} ({f}): {lic[(m, f)][0]}: {lic[(m, f)][1].split(';')[0]}" for m, f in keys
            if (m, f) in lic and lic[(m, f)][0] == "high"][:8]
    if "status_std" in sh and "company_name" in sh:
        d = sh[sh.status_std == "discontinuing"]
        facts["companies_discontinuing_most_records"] = {str(k): int(v) for k, v in d.company_name.value_counts().head(5).items()}
    pm = prev_ms
    if pm is not None and not pm.empty and "launch_potential" in pm:
        a = ms.set_index(["molecule", "dosage_form_group"])
        b = pm.set_index(["molecule", "dosage_form_group"])
        moved = []
        for k in a.index.intersection(b.index):
            x, y = _n(a.at[k, "launch_potential"]), _n(b.at[k, "launch_potential"])
            if x != y:
                moved.append((abs(x - y), f"{short(k[0])} ({k[1]}): {y} to {x} points"))
            if "n_holders_rx" in b and _n(a.at[k, "n_holders_rx"]) != _n(b.at[k, "n_holders_rx"]):
                moved.append((0.5, f"{short(k[0])} ({k[1]}): RX holders {_n(b.at[k, 'n_holders_rx'])} to {_n(a.at[k, 'n_holders_rx'])}"))
        facts["changes_since"] = prev_day
        facts["launch_potential_changes"] = [t for _, t in sorted(moved, reverse=True)[:8]]
        facts["new_drug_groups"] = len(a.index.difference(b.index))
        facts["dropped_drug_groups"] = len(b.index.difference(a.index))
    if geo is not None and not geo.empty:
        g = geo[geo.relevance.map(_n) >= 1]
        facts["world_news_last_30_days"] = {
            "stories_pharma_relevant": len(g),
            "by_country": {str(k): int(v) for k, v in g[g.country_name != ""].country_name.value_counts().head(8).items()},
            "by_theme": {str(k): int(v) for k, v in g.theme.value_counts().head(6).items()},
            "examples": [f"{r.country_name or 'no country'} | {r.theme} | {str(r.story_title)[:90]}"
                         for r in g.sort_values("story_date", ascending=False).head(5).itertuples()],
        }
    rm = joined.get("radar_mentions")
    if rm is not None and not rm.empty:
        facts["drug_groups_in_the_news"] = [f"{short(r.molecule)}: {r.label}: {str(r.story_title)[:90]}" for r in rm.itertuples()][:5]
    return facts


def _real(ms: pd.DataFrame):
    yes = lambda c: ms.get(c, pd.Series("", index=ms.index)).astype(str).str.upper().eq("TRUE")
    holders = ms.get("n_holders_rx", pd.Series("", index=ms.index)).map(lambda v: _n(v, -1))
    trend = ms.get("trend", pd.Series("", index=ms.index)).astype(str)
    on = yes("on_fda_list")
    return on, on & trend.str.startswith("opening") & ~trend.str.contains("rivals entering") & holders.between(1, 3)


def shown_totals(ms: pd.DataFrame) -> dict:
    on, real = _real(ms)
    lp = ms.get("lp", ms.get("launch_potential", pd.Series(0, index=ms.index)).map(_n))
    return {"real_openings": int(real.sum()), "on_fda_shortage_list": int(on.sum()), "score_7_or_more": int((lp >= 7).sum())}


def bottom_line(ms: pd.DataFrame) -> list:
    """Key facts worked out by code, as sentences, so the model does no arithmetic."""
    yes = lambda c: ms.get(c, pd.Series("", index=ms.index)).astype(str).str.upper().eq("TRUE")
    holders = ms.get("n_holders_rx", pd.Series("", index=ms.index)).map(lambda v: _n(v, -1))
    trend = ms.get("trend", pd.Series("", index=ms.index)).astype(str)
    on = yes("on_fda_list")
    gap_open = trend.str.startswith("opening") & ~trend.str.contains("rivals entering")
    real = on & gap_open & holders.between(1, 3)
    top5 = ms.sort_values(["lp", "molecule"], ascending=[False, True]).head(5)
    out = [
        f"REAL OPENINGS: {int(real.sum())} drug groups. Each one is on the FDA shortage list, has the gap still open "
        f"(no new generic approval since the shortage was posted) and has only 1 to 3 active generic holders.",
        f"ON THE SHORTAGE LIST: {int(on.sum())} of {len(ms)} drug groups. Only {int(real.sum())} of these {int(on.sum())} are real openings; "
        f"the other {int(on.sum() - real.sum())} have more holders, rivals entering or the gap closing.",
        f"{int((ms.lp >= 7).sum())} drug groups score 7 or more of 9 points.",
        f"{int((on & trend.str.contains('rivals entering')).sum())} drug groups on the list already have rivals entering.",
        "The top 5 by points: " + "; ".join(f"{short(r.molecule)} {r.lp} points" for r in top5.itertuples()) + ".",
    ]
    if real.any():
        ranked = ms[real].sort_values(["lp", "molecule"], ascending=[False, True])
        names = list(dict.fromkeys(short(m) for m in ranked.molecule))
        out.append("Real openings, highest points first: " + ", ".join(names[:8]) + (f" and {len(names) - 8} more" if len(names) > 8 else "") + ".")
    return out


INSIGHT_SYSTEM = (
    "You are a market analyst for a company that wants to launch a generic injectable drug in the US hospital market. "
    "You get a fact pack from a data engine built on public FDA sources plus world pharma news. "
    "Write 3 to 6 insights a launch team cannot see at a glance on the dashboard: which named drugs to study first and why, "
    "which supply risk is rising, which rivals moved, what changed since the last run, what the news means for supply. "
    "Each insight must connect at least two facts and name at least one drug or company. "
    "If hard_licenses_top_and_real_openings is not empty, one insight must raise it: name the drugs and the license "
    "they need (for example a DEA Schedule II quota), and say it slows or blocks entry. "
    "The dashboard already shows the totals in dashboard_already_shows (real openings, drug groups on the shortage list, "
    "groups scoring 7 or more). Do NOT write an insight about those totals and do not put those numbers in a headline. "
    "Use bottom_line_facts only as background to pick the drugs. "
    "Strict rules: use ONLY numbers and drug names that appear in the fact pack. "
    "Write drug names in plain case (Hydroxocobalamin, not HYDROXOCOBALAMIN). "
    "Write every number as digits (write 23, never twenty-three). "
    "No outside knowledge, no prices, no forecasts, no company advice beyond what the facts support. "
    "Never claim a cause, a demand change or a raw material effect that the facts do not state. "
    "Do not forecast: no 'expected', 'likely', 'suggests', 'will', 'soon'. Say what the data shows today. "
    "When you compare two numbers, the direction must match them (a smaller number is not growth). "
    "Use the category 'change since last run' only when the fact pack has launch_potential_changes. "
    "Short forms like 'Alanine + 18 more' are fine. "
    "The headline states the finding with a drug name, for example 'Hydroxocobalamin: 1 holder, gap open since 2024, Teva leaving'. "
    "so_what is one specific next step for the launch team: it names the drug or company and the action "
    "(for example 'Pull the Hydroxocobalamin labels and the Teva exit date first'). "
    "Never a general advice like 'monitor the market' or 'check quality history'. It must not predict delays, prices, demand or shelves. "
    "Plain short sentences. No em dashes. "
    "category: one of " + ", ".join(CATEGORIES) + ". "
    "drug_groups: the molecule names you mention, as in the fact pack (empty list if none). "
    "Return JSON only: {\"insights\": [{\"category\": ..., \"headline\": ... (max 14 words), "
    "\"detail\": ... (max 50 words), \"so_what\": ... (max 25 words), \"drug_groups\": [...]}]}"
)

GENERIC = re.compile(r"\b(monitor|keep an eye|stay alert|check quality history|consider the market|watch the market)\b", re.I)


def _vocab(molecules: set) -> set:
    return {w for m in molecules for w in re.findall(r"[A-Z][A-Z\-]{3,}", m.upper())}


def plain(text: str, vocab: set) -> str:
    """Owner rule (Dec 14): drug names in plain case on the dashboard (HYDROXOCOBALAMIN -> Hydroxocobalamin)."""
    return re.sub(r"\b[A-Z][A-Z\-]{3,}\b", lambda m: m.group(0).capitalize() if m.group(0) in vocab else m.group(0), str(text or ""))


NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")


def _numbers(text: str) -> set:
    return {m.replace(",", "").rstrip("%") for m in NUM.findall(text or "")}


WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                       "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
WORD_NUM = re.compile(r"\b(" + "|".join(TENS) + r")(?:[- ](" + "|".join(list(WORDS)[1:10]) + r"))?\b|\b(" + "|".join(list(WORDS)[2:]) + r")\b", re.I)


def _word_numbers(text: str) -> set:
    """Numbers written as words (two to ninety-nine), so they are checked too. 'one' is skipped: it is mostly a pronoun."""
    out = set()
    for m in WORD_NUM.finditer(text or ""):
        if m.group(3):
            out.add(str(WORDS[m.group(3).lower()]))
        else:
            out.add(str(TENS[m.group(1).lower()] + (WORDS[m.group(2).lower()] if m.group(2) else 0)))
    return out


def resolve(m, molecules: set) -> str:
    """The full molecule name for a name the model wrote (full, or short form 'X + 18 more'); '' if none."""
    u = re.sub(r"\s*\+\s*\d+\s+MORE$", "", str(m).upper().strip())
    if u in molecules:
        return u
    hits = sorted(x for x in molecules if x.split(";")[0].strip() == u or x.startswith(u + ";"))
    return hits[0] if hits else ""


def check(ins: dict, facts: dict, molecules: set) -> str:
    """'' when the insight passes; else the reason it is dropped."""
    pack = json.dumps(facts, ensure_ascii=False)
    allowed = _numbers(pack)
    text = " ".join(str(ins.get(k, "")) for k in ("headline", "detail", "so_what"))
    if ins.get("category") == "change since last run" and not facts.get("launch_potential_changes"):
        return "a change insight with no change in the data"
    for n in _word_numbers(text):
        if n not in allowed:
            return f"number {n} (in words) is not in the data"
    for n in _numbers(text):
        if n not in allowed and not (len(n) == 4 and n.startswith("20")):   # years are fine
            return f"number {n} is not in the data"
    for m in ins.get("drug_groups") or []:
        if not resolve(m, molecules):
            return f"drug group {m} is not in the data"
    if not ins.get("headline"):
        return "no headline"
    # Owner rules (Dec 14, all runs): no repeat of the dashboard totals; a specific so_what.
    shown = {str(v) for v in (facts.get("dashboard_already_shows") or {}).values()}
    words = _vocab(molecules)
    head = str(ins.get("headline", ""))
    if _numbers(head) & shown and not any(w in head.upper() for w in words):
        return "repeats a total the dashboard already shows"
    so = str(ins.get("so_what", ""))
    named = any(w in so.upper() for w in words) or bool(re.search(r"\b[A-Z][a-z]+ (Inc|Pharma|Pharmaceuticals|Kabi|Hikma|Pfizer|Teva)\b|Pfizer|Teva|Hikma|Fresenius|Sagent|Hospira", so))
    if GENERIC.search(so) or not (named or _numbers(so)):
        return "so_what is not specific (name the drug or company and the action)"
    return ""


def _ask_insights(cfg, facts, feedback=""):
    user = json.dumps(facts, ensure_ascii=False)
    if feedback:
        user += "\n\nYour last answer had insights that failed the check:\n" + feedback + \
                "\nWrite the insights again. Numbers as digits, copied from the fact pack."
    got = parse_json(ask(cfg, INSIGHT_SYSTEM, user, 3000))
    return got.get("insights", []) if isinstance(got, dict) else got


def write_insights(cfg: dict, facts: dict, molecules: set, today: str) -> tuple:
    """Returns (insights table, number dropped). When fewer than 3 pass, one more try with the reasons."""
    a = _settings(cfg)
    kept, dropped, feedback = [], 0, ""
    for attempt in range(2):
        try:
            got = _ask_insights(cfg, facts, feedback)
        except Exception as e:  # noqa: BLE001
            print(f"analyst: insights failed: {type(e).__name__}: {e}")
            break
        fails = []
        for ins in got[:6]:
            if not isinstance(ins, dict):
                continue
            why = check(ins, facts, molecules)
            if why:
                dropped += 1
                fails.append(f"- {ins.get('headline', '')}: {why}")
                print(f"analyst: dropped insight ({why}): {ins.get('headline', '')}")
            elif all(ins.get("headline") != k.get("headline") for k in kept):
                kept.append(ins)
        if len(kept) >= 3 or not fails:
            break
        feedback = "\n".join(fails)
    rows = [{"run_date": today, "rank": i + 1,
             "category": ins.get("category") if ins.get("category") in CATEGORIES else "opportunity",
             "headline": plain(_clean(ins.get("headline")), _vocab(molecules)), "detail": plain(_clean(ins.get("detail")), _vocab(molecules)),
             "so_what": plain(_clean(ins.get("so_what")), _vocab(molecules)),
             "drug_groups": "; ".join(dict.fromkeys(resolve(m, molecules) for m in ins.get("drug_groups") or [])),
             "figures": ", ".join(sorted(_numbers(" ".join(str(ins.get(k, "")) for k in ("headline", "detail", "so_what"))))),
             "check": "numbers and drug names found in the data", "ai_written": True, "verified": False,
             "provider": a["provider"], "model": USED.get("model", a["model"])} for i, ins in enumerate(kept[:6])]
    return pd.DataFrame(rows, columns=INSIGHT_COLUMNS), dropped


REASON_SYSTEM = (
    "You explain a product recommendation to a launch team in 2 or 3 short sentences, plain English. "
    "A fixed rule already chose the product; do not change or question the choice. Use only the facts given. "
    "Use every number exactly as given and add no new number. Do not use dashes. Return plain text only.")


def write_reason(cfg: dict, result: dict, top: dict) -> str:
    """Step 7 (team proposal Dec 15): the rule decides, the AI writes the reason. The reason is kept only when
    every number in it is in the facts; else it is dropped and the dashboard shows the rule's text."""
    facts = {"decision": result.get("decision"), "product": result.get("top_line"), "rule_text": result.get("reason_rule"),
             "evidence": {k: v for k, v in top.items() if k.endswith(("_value", "_score", "_source")) and v not in ("", None)},
             "score": top.get("score"), "range": [top.get("score_low"), top.get("score_high")], "coverage": top.get("coverage")}
    try:
        txt = ask(cfg, REASON_SYSTEM, json.dumps(facts, default=str), max_tokens=400).strip()
    except Exception as e:  # noqa: BLE001
        print(f"decision reason: model failed ({type(e).__name__})")
        return ""
    allowed = _numbers(json.dumps(facts, default=str)) | {str(int(float(top.get('coverage') or 0) * 100))}
    extra = _numbers(txt) - allowed
    if not txt or extra:
        print(f"decision reason dropped: numbers not in the facts {sorted(extra)[:5]}")
        return ""
    return txt.replace("\u2014", ", ").replace("\u2013", " to ")


def _clean(s) -> str:
    return re.sub("\\s*[\u2014\u2013]\\s*", ", ", str(s or "")).strip()


# ---------------------------------------------------------------- run step

def countries() -> dict:
    """ISO3 -> name, from config/countries.json (the same list the dashboard map draws)."""
    f = Path(__file__).resolve().parent.parent / "config" / "countries.json"
    return json.loads(f.read_text()) if f.exists() else {}


TRACK = ["molecule", "dosage_form_group", "launch_potential", "trend", "on_fda_list", "n_holders_rx"]


def _previous_points(snap_dir: Path, today: str):
    """The last earlier day's points file (data/snapshots/points_<day>.csv), for 'what changed'."""
    days = sorted(f.stem.split("_", 1)[1].replace(".csv", "") for f in snap_dir.glob("points_*.csv.gz"))
    days = [d for d in days if d < today]
    if not days:
        return None, ""
    return pd.read_csv(snap_dir / f"points_{days[-1]}.csv.gz", dtype=str).fillna(""), days[-1]


def run_step(cfg: dict, joined: dict, stories: list, snap_dir: Path, today: str) -> dict:
    """Adds radar_geo and ai_insights to joined. Returns metrics {name: value}.
    Always saves the day's points file (small), so changes can be found once the step is on."""
    ms = joined["molecule_summary"]
    snap_dir.mkdir(parents=True, exist_ok=True)
    prev_ms, prev_day = _previous_points(snap_dir, today)
    ms[[c for c in TRACK if c in ms]].to_csv(snap_dir / f"points_{today}.csv.gz", index=False)
    if not enabled(cfg):
        return {"analyst_enabled": 0}
    f = snap_dir / GEO_FILE
    known = pd.read_csv(f, dtype=str).fillna("") if f.exists() else pd.DataFrame(columns=GEO_COLUMNS)
    geo = tag_stories(cfg, stories or [], known, countries(), today) if stories else known
    geo.to_csv(f, index=False)
    live_ids = {s.get("id") for s in stories or []}
    geo_now = geo[geo.story_id.isin(live_ids)] if live_ids else geo
    facts = fact_pack(joined, prev_ms, geo_now, today, prev_day)
    molecules = set(joined["molecule_summary"].molecule.astype(str).str.upper())
    ins, dropped = write_insights(cfg, facts, molecules, today)
    joined["radar_geo"] = geo_now.reset_index(drop=True)
    joined["ai_insights"] = ins
    return {"analyst_enabled": 1, "radar_stories_tagged": len(geo_now),
            "radar_stories_with_country": int((geo_now.country_iso3 != "").sum()),
            "ai_insights_kept": len(ins), "ai_insights_dropped": dropped}


# ---------------------------------------------------------------- decision engine: the AI's two jobs (Dec 15)
# Step 2: match a name from a team input or public list to the engine's drug name.
# Step 3: read a shortage text and give the format and the total amount in one container.
# The rules try first. The AI gets only what the rules could not do, and every AI answer is checked by code.

NAME_SYSTEM = (
    "You match drug names. For each input name, pick the ONE drug from the list that is the same active ingredient "
    "(salts and spelling may differ). If none is the same ingredient, answer \"none\". Never invent a name. "
    "Return only JSON: {\"matches\": [{\"input\": \"...\", \"match\": \"<exact name from the list or none>\"}]}")

TEXT_SYSTEM = (
    "You read FDA drug shortage presentation texts. For each text give the container format and the TOTAL amount of the "
    "first ingredient in ONE container. format is one of: vial, powder vial, IV bag, pharmacy bulk, syringe, ampule, other. "
    "unit is mg or unit. Convert g to mg and mcg to mg. If the text does not say the container volume for a per-mL "
    "strength, answer amount null. Never guess. Return only JSON: "
    "{\"items\": [{\"text\": \"...\", \"format\": \"...\", \"amount\": <number or null>, \"unit\": \"mg|unit\"}]}")


def _words(name: str) -> set:
    from .context import base
    return {w for w in base(name).split() if len(w) >= 4}


def name_ok(name: str, match: str) -> bool:
    """Code check of an AI name match: every word of the match (4+ letters, salts and hydrates left out) is in the input.
    'Cytarabine (Conventional)' -> 'CYTARABINE' passes; 'Bupivacaine with Epinephrine' -> 'EPINEPHRINE; LIDOCAINE' fails."""
    mw = {w for w in _words(match) if not w.endswith("HYDRATE")}
    return bool(mw) and mw <= _words(name)


def match_names(cfg: dict, names: list, molecules: list, batch: int = 25) -> list:
    """-> [(input, match)]. Kept only when the match is in the list and passes name_ok."""
    out, mol_set = [], {m.upper(): m for m in molecules}
    for i in range(0, len(names), batch):
        part = names[i:i + batch]
        cand = sorted({m for m in molecules if _words(m) & set().union(*(_words(n) for n in part))} or set(molecules))[:400]
        try:
            res = parse_json(ask(cfg, NAME_SYSTEM, json.dumps({"names": part, "list": cand}), max_tokens=1500)) or {}
        except Exception as e:  # noqa: BLE001
            print(f"name match: model failed ({type(e).__name__})")
            continue
        for r in res.get("matches", []) if isinstance(res, dict) else []:
            n, m = str(r.get("input", "")), str(r.get("match", "")).upper()
            if n in part and m in mol_set and name_ok(n, m):
                out.append((n, mol_set[m]))
    return out


def _amount_ok(text: str, amount: float) -> bool:
    nums = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]
    ok = set(nums) | {a * b for a in nums for b in nums}
    ok |= {x * 1000 for x in ok} | {x / 1000 for x in ok}
    return any(abs(amount - x) < 1e-6 * max(1, x) for x in ok)


def extract_presentation(cfg: dict, texts: list, batch: int = 20) -> list:
    """-> [(text, {'format', 'amount', 'unit'})]. Kept only when the format is allowed and the amount comes from
    the numbers in the text (one number, or two multiplied, g to mg allowed)."""
    allowed = {"vial", "powder vial", "IV bag", "pharmacy bulk", "syringe", "ampule", "other"}
    out = []
    for i in range(0, len(texts), batch):
        part = texts[i:i + batch]
        try:
            res = parse_json(ask(cfg, TEXT_SYSTEM, json.dumps({"texts": part}), max_tokens=2000)) or {}
        except Exception as e:  # noqa: BLE001
            print(f"text read: model failed ({type(e).__name__})")
            continue
        for r in res.get("items", []) if isinstance(res, dict) else []:
            t, f, a, u = r.get("text", ""), r.get("format", ""), r.get("amount"), str(r.get("unit", "")).lower()
            if t in part and f in allowed and isinstance(a, (int, float)) and a > 0 and u in ("mg", "unit") and _amount_ok(t, float(a)):
                out.append((t, {"format": f, "amount": float(a), "unit": u}))
    return out
