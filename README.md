# Generic Injectables Launch Engine: Public Market Intelligence

Daily pipeline that turns public FDA data on generic injectables into a
traceable database and a signal map, written to a Google Sheet that the team
edits and Looker Studio reads.

Built for a university business challenge (Dec 2026).
Role: Public Market Intelligence, Data Integration & Signal Detection.

## How it works

```
SOURCES ──> RAW ──> ADAPTED ──> JOINED ──> SIGNALS ──> GOOGLE SHEET ──> LOOKER STUDIO
            as      fixed       filter +    compare     team edits,     dashboard
            published rules     link keys   with        human checks
                                            yesterday
```

| Layer | What happens | Where |
|---|---|---|
| Raw | Files saved exactly as the source publishes them. Never edited. | `data/raw/<date>/`, kept permanently: one file per day in the GitHub Release `raw-archive` |
| Adapted | Fields renamed by `config/mappings.yaml`; NDCs to 6-4-2; application keys; names cleaned; fixed shortage categories | `data/adapted/` |
| Joined | Therapeutic-area filter, package table (primary), links on fixed keys, molecule summary | `data/joined/` and the Sheet |
| Signals | New packages, exits, possible relabels, early exits ("To Be Discontinued"), shortage changes, thin competition | `signal_log` tab (append only, each signal once) |

## Everything that may change is in `config/`

| File | Change it when |
|---|---|
| `sources.yaml` | Add, switch off or re-point a source; change the openFDA query |
| `mappings.yaml` | A source renames a field, or we want a new field |
| `schema.yaml` | We change tables or keys |
| `rules.yaml` | Therapeutic areas are assigned; signal thresholds agreed; AI on/off |

No code change is needed for any of these.

## Sources

| Source | In case list | Method | Checked |
|---|---|---|---|
| FDA NDC Directory | Yes | openFDA API, filtered to ANDA injectables (about 6 calls) | Yes, 2026-12-03 |
| FDA Drug Shortages | Yes | openFDA API (2 calls) | Yes, 2026-12-03 |
| Orange Book | Yes | Monthly zip, `products.txt` | Yes, 2026-12-03 |
| DailyMed | Yes | Packaging API per SPL set ID, only inside active areas, max 200/run | Endpoint documented |
| ASHP Shortages | Yes | No public bulk API: team enters rows in the `ashp_manual` tab | n/a |
| RxNorm, recalls | No | Off until faculty approve | n/a |

## Keys

* Package: `package_ndc_642` (FDA 2033 6-4-2 format, zero padded). **Primary key**: the sold unit, unique in the NDC data.
* Product: `product_ndc_642`. Grouping only: one product code can sit in several label documents.
* Record: `product_id` (product code + label document). Every record is kept.
* Application: `appl_key` = type letter + 6 digits. `ANDA075243` and Orange Book `A` + `075243` both become `A075243`.

Hyphen-less NDCs are rejected on purpose: without hyphens the segments are ambiguous.

## Rules the engine keeps

1. Every row carries `source`, `source_url`, `pulled_at`.
2. The machine never marks a fact as verified. People do, in `verification_log`.
3. `molecule_summary.signal_strength` is a count of signals, not a business score.
   Scoring belongs to the Opportunity Prioritization role.
4. Competition is counted by application holder (Orange Book), not by labeler,
   so repackagers do not inflate the count.
5. One failing source does not stop the run; `run_info` shows what failed.
6. Shortage join: package code first; drug name + dosage form only for shortage records with no package code.
   `shortage_fda.match_method` shows how each record matched. Status and availability get fixed
   categories (`status_std`, `availability_std`); the raw text is kept.
7. A package that leaves the list is an `EXIT` only if the same drug, strength and company has no
   other active package. Otherwise it is a `POSSIBLE_RELABEL` for a person to check.
8. Company names: fixed cleaning rules (`rules.yaml`), then the `company_map` tab. AI suggests rows
   once, on request (`python -m engine.companies suggest`), with `status = pending`; only rows a
   person sets to `approved` change a name.
9. A signal is logged only on the day it first appears.
10. Guardrails: scope-change baseline (G1), data quality checks with BLOCK / WARN in the
    `dq_report` tab (G2), regression tests from real cases (G3, `tests/test_regressions.py`),
    config change log (G4, `config/CHANGELOG.md`, enforced by a test), row reconciliation raw ->
    adapted -> joined in the `reconciliation` tab (G5), and no push unless tests pass and there is
    no BLOCK (G6, `scripts/pre_push_check.sh --install`).

## Setup (one time, about 20 minutes)

1. Create a Google Sheet. Copy its ID from the URL (`/d/<SHEET_ID>/edit`).
2. In Google Cloud Console: create a project, enable the Google Sheets API,
   create a service account, and download its JSON key.
3. Share the Sheet with the service account email (Editor).
4. In the GitHub repo: Settings > Secrets and variables > Actions. Add
   `GOOGLE_SERVICE_ACCOUNT_JSON` (whole JSON text) and `SHEET_ID`.
   Optional: `OPENFDA_API_KEY`.
5. Actions tab > `daily-intelligence-run` > Run workflow.

Never commit the JSON key. `.gitignore` blocks the common file names.

## Run locally

```
pip install -r requirements.txt
python -m pytest -q
python -m engine.run --no-sheets      # CSV output in data/joined/
```

Rebuild any past day from the permanent raw archive:

```
python -m engine.archive restore 2026-12-04
python -m engine.run --offline data/raw/2026-12-04 --no-sheets
```

## Monday checklist (after areas are assigned)

1. In `rules.yaml`, replace the example area with the real ones and set `active: true`.
2. Agree `thin_competition_max_holders` with the Opportunity Prioritization role.
3. Run the workflow manually. Check `run_info` and `molecule_summary`.

## Known limits

* No sales or pricing data (out of scope). Signals show where to look, not market size.
* ASHP has no public bulk download in this design; it is manual.
* `EXIT` still needs a check against the NDC excluded file or end-marketing date.
* Application numbers that start with "BA" are not read, so those products have no holder.

See `docs/looker_studio.md` for the dashboard.
