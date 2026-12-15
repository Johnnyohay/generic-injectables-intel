# Config change log (guardrail G4)

Every change to `config/*.yaml` needs an entry here: date, what changed, why, and the
config hash (`python -c "from engine.config import config_files_hash as h; print(h())"`).
A test fails when the current hash is not listed. Newest entry first.

## 2026-12-15 (b): public sources found, synthetic private data, AI jobs, gaps closed (owner request)
- inputs/vizient_eml.csv: Vizient Essential Medications List, January 2026, a free public PDF on vizientinc.com.
  229 injectables with the volume group (low, medium, high) and the resiliency score. Scale now uses it first.
- inputs/ashp_manual.csv: 122 injectable entries from the public ASHP current shortages list, read in a normal
  browser on 2026-12-15 (no bot check, no API). Only drug name and dates kept; notes in our own words.
- inputs/channel_fit.csv: 5 rows from the team's Role 4 agent brief (Dec 13 starting evidence, hypotheses).
- decision.yaml: synthetic block. Owner rule: only private company data may be synthesized, and it is labeled
  SYNTHETIC. Unit cost per container (placeholder), channel fees (Role 4 brief), margin floor 20% (client rule),
  licensing openness from holders that left the drug (cut points 8 and 2). New cutoff margin_floor (Role 4: fail
  removes the line). freshness_days for the date checks.
- Engine: one line per total amount in one container, majority format (the two ertapenem 1 g lines are one line);
  every evidence field has a date; Medicaid then Part D fallbacks for demand and price; licensing counts only ANDA
  holders with no active listing for the drug at all; FDA shortage per line (package code, or the text read by
  rules, then by the AI). The AI matches names and reads shortage text; code checks each answer.
- config hash: b62b66ef9b91

## 2026-12-15 (a): decision engine (team proposal "How the engine chooses one product")
- decision.yaml (new): scope (Anti-infectives; vial, powder vial, IV bag; generic path), product line = molecule x
  format x strength, 7 weighted criteria (weights from the team sheet), 5/3/1 limits (PROPOSAL, team to confirm),
  three cutoffs (PROPOSAL: the document does not name them), decision rule (PROPOSAL), labels (CMS outpatient proxy;
  market size unknown), team input files in config/inputs/.
- therapeutic_classes.yaml: antiviral DNA polymerase classes added; substances for products with no FDA class
  (levofloxacin, acyclovir, foscarnet, cyclophosphamide, levetiracetam and others); salt forms now match.
  Unclassified products 4,445 to 541 of 8,232.
- ASHP hand-entry file moved into the repo (config/inputs/ashp_manual.csv): the Sheet tab was removed Dec 14,
  so the daily run had no ASHP input.
- config hash: 4939d15f30fb

## 2026-12-14 (f): price proxy for the go-to-market step (owner decision)
- rules.yaml context comment: public programs paid per claim (CMS total spending / claims, 2020 and 2024) is used as
  a public price proxy for the breakeven and profit forecast. Not a selling price; pricing stays out of the case
  scope, so it is shown as context. Costs (making, freight, cold chain, GPO fee, promotion) are user sliders.
- config hash: 929c65369d46

## 2026-12-14 (e): context sources for claims, ethics and environment (owner decision)
- rules.yaml context: CMS Medicare Part B, Part D and Medicaid Spending by Drug (claims, beneficiaries, units, total
  spending; no per-unit price), WHO AWaRe 2025, WHO Essential Medicines List 2025, EPA hazardous waste P and U lists
  (40 CFR 261.33). NOT on the case's approved list: shown as context and used as simulation inputs only; no effect
  on scope, joins, points or signals (not in the scope hash). Table context_drug. NIOSH hazardous drugs list not
  added: cdc.gov refuses automated downloads.
- config hash: 1da5308f02d0

## 2026-12-14 (d): repo made public (owner decision)
- Comments only: the owner's first name replaced by "owner" in rules.yaml and sources.yaml. No rule changed.
- config hash: c2b4e2b7976e

## 2026-12-14 (c): owner rules for every run: more drug classes, specific AI insights
- therapeutic_classes.yaml: 7 more classes (Hematology and anticoagulation, Nutrition fluids and electrolytes,
  Endocrine and metabolism, Neurology and psychiatry, Gastrointestinal and antiemetics, Medical imaging, Antidotes and
  reversal agents); anticoagulant words moved from Cardiovascular to Hematology; vasopressors and inotropes added to
  Cardiovascular. On the Dec 14 data: unclassified products 4,447 to 1,082 of 8,233. Tags only, not in the scope hash.
- AI analyst (code, engine/analyst.py): an insight must not repeat the totals the dashboard shows (real openings,
  on the list, score 7 or more) unless its headline names a drug; so_what must name a drug or company and an action,
  general advice is dropped; drug names in plain case; RX holder changes go into the change facts.
- config hash: da2a6b065890

## 2026-12-14 (b): data run and AI run split; sources downloaded only when changed (owner decisions)
- The daily data run no longer runs the AI. The AI analyst has its own workflow (analyst.yml) that starts when the
  data run succeeds and reads its tables from BigQuery.
- FDA sources (openFDA NDC and shortages, Orange Book, Drugs@FDA, NDC excluded file) are checked first (openFDA
  meta.last_updated and count; HTTP Last-Modified, ETag, size for zips). Unchanged: the stored copy in data/raw_cache
  is used, no download. Radar news is read every day.
- rules.yaml analyst: num_ctx 8192, timeout_seconds 600. Fact pack about 1,900 tokens (was about 4,500).
- config hash: 6a91066e9bc8

## 2026-12-14: AI analyst timings after the first scheduled run
- The Dec 14 run: the insights call timed out at 600 s on the CPU runner, and BigQuery refused a 59-day table expiry.
  rules.yaml analyst timeout_seconds 1500, tagging_seconds_max 600. Fact pack: top 15 drug groups (was 25).
  BigQuery expiry steps down 59, 55, 50, 45 days. Job timeout 80 minutes.
- config hash: c60b03f1a41f

## 2026-12-13 (c): AI analyst on a free local model (no account, no key)
- Owner decision: free, and no sign-up for the owner. rules.yaml analyst: provider ollama, model qwen3.5:4b, run
  inside the daily GitHub run (Docker). Code-built bottom_line_facts, numbers in words are checked, a change insight
  needs a change in the data, one retry with the reasons when fewer than 3 insights pass. Not in the scope hash.
- config hash: 93288a9126a7

## 2026-12-13 (b): AI analyst on the Groq free plan
- GitHub Models answered with plain text "OK" in the first real run: GitHub retired it in July 2026 (reported, not
  checked on a GitHub page). rules.yaml analyst: provider groq, model openai/gpt-oss-120b, fallback openai/gpt-oss-20b,
  key GROQ_API_KEY. Gemini free tier is the documented backup. Not in the scope hash.
- config hash: cd57baa53779

## 2026-12-13: AI analyst on GitHub Models (free)
- rules.yaml analyst: provider github, model openai/gpt-4.1, fallback openai/gpt-4.1-mini, token GITHUB_MODELS_TOKEN
  (the workflow's own token, permission models: read). Owner decision: free only, no paid key. Not in the scope hash.
- config hash: 8f869efc3a4d

## 2026-12-12: AI analyst (owner request)
- rules.yaml analyst: enabled, provider xai (Grok), model grok-4, key XAI_API_KEY. Skipped when the key is not set.
- countries.json: ISO3 country list (Natural Earth 110m plus 14 small countries). The AI country tags are checked against it.
- Tags radar stories with country and theme (radar_geo) and writes checked insights (ai_insights). Context only:
  no change to rows, joins, ranking or signals. Not part of the scope hash, so no scope change.
- config hash: 83c2e166d326

## 2026-12-09 (g): signal hold off
- rules.yaml signals.hold: false. The owner approved the final run. Not part of the scope hash, so no scope change.
- config hash: 0e048e6a7cf0

## 2026-12-09 (f): DEA schedule (display only), RX holders for thin competition and earlier cases
- mappings.yaml ndc.product.dea_schedule (optional field, WARN not BLOCK). Shown, never scored. Observed.
- thin_competition and precedent holder matching use n_holders_rx, like the score (owner decision Dec 9).
- Word order of multi-ingredient names never creates or splits a group (key parts are sorted; test added).
- config hash: 3f77197170b8

## 2026-12-09 (e): owner decisions before Dec 10 (salt split, RX holders, route fix, evidence levels, ASHP count)
- Salt families: a salt-free family stays one drug group only when Orange Book shows the same reference
  standard (rld_same = Y). N and unknown families are split per salt (salts kept, parts sorted); the family
  stays in ingredient_family for display. Owner rule: no merge without evidence.
- Holders: n_holders = known Orange Book holders only; packages with no holder go to
  n_packages_holder_unknown (no labeler fallback). New n_holders_rx and n_holders_discn. The launch
  potential score uses RX holders only. holder_conflict shows DISCN-in-Orange-Book holders with an active
  NDC listing.
- Entry not rising: 0 approvals in both 24-month windows gives no point ("no generic approvals in 4 years").
- NDC excluded counts use all injection routes; the old "INJECT" filter is logged with suffix
  _narrow_inject_filter (explains the Dec 4 249 and the Dec 9 251).
- shortage_categories.availability.unavailable adds "not available" (needed for ASHP manual rows).
  New count n_suppliers_ashp_available from ashp_manual only, with ashp_update_date_newest.
- Evidence levels (Observed / Inferred / Unknown) on signals (evidence_level) and drug groups (evidence_*).
- config hash: 4f049af8e357

## 2026-12-09 (d): shortage duration relabelled, real end dates, ASHP manual fields
- molecule_summary: durations from FDA data are an UPPER BOUND (end date = FDA last update), shown per
  drug (resolved_upper_bound_years_this_drug, _records_this_drug) and pooled, with n records and n drugs.
- rules.yaml duration_benchmark: HHS/ASPE data brief "Drug Shortages", Jan 8, 2025, p. 12: median
  shortage duration of injectables 4.60 years (95% lower bound 4.30), FDA data 2018 to 2023. Read in the PDF.
- New append-only file data/snapshots/shortage_status_changes.csv: first day a record is seen resolved
  (status_change_date). shortage_fda gets status_change_date and end_date_last_update (old method), both kept.
  Backfill over the stored snapshots Dec 3 to Dec 10 found 0 changes (resolved stayed at 59).
- mappings.yaml shortages_ashp and the ashp_manual tab: drug, presentation, supplier, availability_status,
  ashp_page_url, ashp_update_date, date_checked, notes_own_words, package_ndc (optional link).
  sources.yaml: owner decision, no ASHP API, no scraping, no copied text. Mapping change = one G1 scope
  change (signals are held anyway).
- config hash: 58f2d0a28c0c

## 2026-12-09 (c): signal hold
- rules.yaml signals.hold: true. Signals are still detected but go to signal_log_suppressed with reason
  "held until the owner approves". Owner rule of Dec 9: hold signals until the final run is approved.
- config hash: f41581c15d0e

## 2026-12-09 (b): ingredient key, NDC excluded file, shortage age (audit decisions 3, 4, 5)
- rules.yaml ingredient_key.salt_words: drug groups use a salt-free ingredient key (VANCOMYCIN and
  VANCOMYCIN HYDROCHLORIDE are one group). Raw substance_names stays in product and package;
  molecule_summary.molecule_spellings lists the raw spellings; new tab ingredient_key_review lists every
  merge for a person to check. Esters (DECANOATE) are not salts. Full Dec 9 data: 774 -> 712 drug groups.
  SCOPE CHANGE: G1 applies once (previous day rebuilt, signals held).
- sources.yaml ndc_excluded (role raw_only_excluded): FDA NDC excluded zip, archived daily in the raw
  layer, never joined. run_metrics gets excluded_anda_injectable_* counts (rows and product codes).
  Full Dec 9 data: 251 ANDA injectable records ended in the last 12 months, all flag D.
- rules.yaml scope_exclude_sources: + ndc_excluded (it does not decide which rows exist).
- molecule_summary: shortage_age_years and resolution_context (median length of resolved FDA shortages,
  with its sample size; FDA update date used as the end date, a proxy). No prediction.
- config hash: 60bccbe8294b

## 2026-12-09: shortage + trend score, precedents (connect the dots)
- rules.yaml launch_potential (owner, Dec 9): a shortage is not where the market goes next; it says
  a need or a flow is changing. A demand shortage can mean the ship has sailed (others already
  responded); the trend says where it goes next. New terms: on the FDA list, any cause +2 (cause goes
  to the label shortage_driver: supply / demand / unknown); no generic approval since FDA first posted
  the shortage +2 (gap still open); supply leaving +1 (To Be Discontinued, or discontinued_date in 12
  months); generic approvals in the last 24 months not more than the 24 before +1; holders below
  average +2 and simple form +1 unchanged. Removed: demand shortage +4, other shortage +2, no recent
  approval +1. Max 9. New columns: shortage_driver, trend (opening / closing / opening, rivals
  entering), trend_detail, shortage_first_posted. Packages count 0 (confirmed by the owner, Dec 9).
- rules.yaml precedents (new): for each drug on the shortage list, up to 3 earlier cases where a
  shortage was posted and a new generic was approved after it, matched on shared cause, class,
  dosage form group, holders and time in shortage (min 3 points). Outcome is what FDA data shows
  today (entrant still listed, package codes, shortage status); sales are not in public FDA data.
  New tab precedents; columns precedent_count, precedent_insight.
- engine/config.py scope_hash no longer includes rules launch_potential, precedents and supply
  (they score and label rows; they do not decide which rows exist or how they link). The hash value
  changes once with this entry: the next run sees one G1 scope change (rebuild of the previous day,
  signals held for that day). Later score changes do not hold signals.
- config hash: ca923532702c

## 2026-12-08 (c): brands, shortage reasons, supply label, launch potential, radar watch list
- sources.yaml ndc: search adds NDA and NDA AUTHORIZED GENERIC (brands, for the generic vs
  non-generic view; owner: "add all the data you need"). BLA stays out. SCOPE CHANGE: G1 applies once.
- rules.yaml market_by_category: ANDA and NDA authorized generic = generic, NDA = brand.
  n_holders, holders, thin_competition and approvals count GENERIC holders only; brands are in
  n_brand_holders, brand_holders, brand_names. New column market_type.
- mappings.yaml shortages_fda: shortage_reason, discontinued_date, related_info, resolved_note
  (optional: WARN, not BLOCK, when no record has them).
- rules.yaml supply: supply_label / supply_detail per drug group (discontinuing, shortage cause,
  unavailable, single generic source; resolved shortage, new generic supplier in 12 months).
- rules.yaml launch_potential: demand shortage +4, other shortage +2, n_holders below the
  average of generic groups +2 (owner: below average gets the high grade), no new generic
  approval in 24 months +1, simple form +1. Packages count 0 (a package count is not
  demand; confirmed by the owner on Dec 9). Rule-based rank, not a business score.
- sources.yaml radar_hub: watch list (companies.json) and theme heat (sectors.json);
  antimicrobialresistance -> Anti-infectives, heat >= 4. Columns radar_watch, radar_theme,
  radar_correlation, radar_flag.
- config hash: 0de782784870

## 2026-12-08 (b): radar news labels (context only)
- sources.yaml: radar_hub (kind radar_json). Reads the stories of the learning hub's "radar" subject
  (public JSON) and links them to drug groups by ingredient name, and to thin-market approval
  holders by company name when the story is about a supply or market event. Window 30 days.
  NOT one of the case's approved sources: labels and links only. Requested by the owner, Dec 8.
- rules.yaml: radar_hub added to scope_exclude_sources. Scope hash unchanged (no G1 rebuild).
- New outputs: radar_mentions tab; molecule_summary columns radar_drug_mentions,
  radar_holder_mentions, radar_label, radar_latest. Signals do not use them.
- config hash: ea8c1684333a

## 2026-12-08: therapeutic class tags, Drugs@FDA, recall source (off)
- therapeutic_classes.yaml (new): classes as TAGS from the FDA pharmacologic class, ingredient
  names and FDA shortage categories. Nothing is dropped. Why: the dashboard filters on Anti-infectives
  by default and can switch to other classes later (decision Dec 8).
- sources.yaml: drugs_at_fda (case-approved): original approval date and sponsor per application.
- sources.yaml: recalls_openfda built as an openFDA source, enabled: false. NOT in the case's approved
  list; switch on only after faculty agree.
- rules.yaml: scope_exclude_sources (enrichment sources are not part of the G1 scope hash);
  approvals.recent_months = 24.
- mappings.yaml: drugs_at_fda and recalls_openfda.
- Scope hash changes once (the old recall placeholder left the hash): G1 applies on the next run.
- config hash: 1da9992431b1

## 2026-12-04 (d): decisions L, M, N, O
- dosage_form_groups.yaml (new): 20 dosage form spellings in 7 groups (solution for injection, powder
  for injection, suspension, emulsion, liposomal, kit, other). Bare "INJECTION" is resolved only from
  the DailyMed label title ("for Injection" = powder, "Injection" = solution); otherwise "unspecified"
  (WARN). Why: drugs were split by spelling (vancomycin in 2 rows, false thin competition). Decision L.
- sources.yaml: never-injected words (DROPS, ORAL, OPHTHALMIC and similar) on the dosage form, and on
  the label title when the dosage form lacks INJECT. Why: azelastine eye drops, azithromycin oral suspension.
- sources.yaml: drop records whose only routes are IRRIGATION or EXTRACORPOREAL. Decision M.
- sources.yaml: new source dailymed_label_titles (SPL title, cached in data/label_titles.json).
- Scope change: G1 applies on the next run.
- config hash: 9a1faa4adb18

## 2026-12-04 (c): guardrails and scope rule F2
- sources.yaml: scope rule = route in `routes_any` OR dosage form contains INJECTION
  (`dosage_form_any`), then drop TABLET / CAPSULE (`drop_dosage_form_containing`). Applied in the
  openFDA query and again locally. Why: route-only filter dropped 6 dehydrated alcohol injections
  (route PERCUTANEOUS) and kept a sevelamer tablet listed with route PARENTERAL (decision F2).
- sources.yaml: INTRAPLEURAL, INTRACAVITARY, INTRAOCULAR stay in `routes_any` (decision Dec 4).
- sources.yaml: `expected_update_days` per source (NDC 3, shortages 3, Orange Book 45). Why: G2 freshness check.
- rules.yaml: `dq` thresholds (BLOCK >10% record change, WARN >2%, holders >= 99%,
  generic injectable shortage match >= 90%). Why: guardrail G2.
- rules.yaml: comment on scope change handling (G1).
- config hash: aae109091986

## 2026-12-04 (b): raw archive, route filter, early exit, company map status
- sources.yaml: NDC pull by parenteral route list instead of dosage form "INJECTION". Why: injectables
  listed as SOLUTION / SOLUTION, CONCENTRATE were missed (shortage match 510 of 542).
- rules.yaml: `company_map` uses status pending / approved / rejected; AI suggestions run once, not daily.
  Trailing AND / & removed from company names ("Becton Dickinson and Company").
- schema.yaml: company_map status column.
- config hash: not recorded (before G4)

## 2026-12-04 (a): Dec 4 decisions
- schema.yaml: primary key = package code; product code for grouping; every record kept.
- mappings.yaml: product_id added.
- rules.yaml: fixed shortage status / availability categories; company cleaning rules; shortage join
  package code first, then drug name + dosage form; `shortage_statuses: [current]`.
- sources.yaml: Orange Book URL verified (2026-12-03 run).
- config hash: not recorded (before G4)

## 2026-12-03: initial config
- First version: sources, mappings, schema, rules.
- config hash: not recorded (before G4)
