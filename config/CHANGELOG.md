# Config change log (guardrail G4)

Every change to `config/*.yaml` needs an entry here: date, what changed, why, and the
config hash (`python -c "from engine.config import config_files_hash as h; print(h())"`).
A test fails when the current hash is not listed. Newest entry first.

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
