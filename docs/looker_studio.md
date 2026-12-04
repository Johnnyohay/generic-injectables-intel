# Looker Studio connection

Looker Studio reads the Google Sheet directly with its built-in Google Sheets
connector. No code and no extra keys.

## Connect (10 minutes)

1. Open lookerstudio.google.com > Create > Report.
2. Add data > Google Sheets > pick the engine's Sheet.
3. Add these tabs as separate data sources, with "Use first row as headers" on:
   * `molecule_summary` (main view)
   * `signal_log`
   * `package` (primary table, one row per package code)
   * `run_metrics`
   * `shortage_fda`
   * `label_facts`
   * `run_info`
4. In each data source, set these field types:
   * `n_packages`, `n_products`, `n_labelers`, `n_holders`, `signal_strength`, `fda_shortage_records`, `value`: Number
   * `on_fda_list`, `on_ashp_list`, `thin_competition`, `verified`: Boolean
   * `signal_date`: Date (YYYY-MM-DD)
6. Keep the Sheet in "My Drive", not a shared drive: Looker Studio cannot read shared drives.
   * `source_url`, `evidence_url`: URL
5. Data freshness: Resource > Manage added data sources > Edit > set refresh to
   every 12 hours (the Sheet changes once a day).

## Suggested pages

| Page | Charts | Answers (case "executive test") |
|---|---|---|
| 1. Signal map | Table of `molecule_summary` sorted by `signal_strength`; filter by `therapeutic_area`; scatter `n_holders` vs `fda_shortage_records` | Where should we focus? |
| 2. What changed | `signal_log` table, filter by `signal_type` and date | What changed? |
| 3. Who matters | `package` table grouped by `holder_company` and `company` | Who matters? |
| 4. Evidence and gaps | `label_facts` with `verified` filter; `run_info` | What evidence supports it? What still needs verification? |

## Rules for the dashboard

* Show `source_url` / `evidence_url` as clickable links on every table.
* Label `signal_strength` as "signal count", never as "opportunity score".
* Add a text box with the date from `run_info.run_date`.
