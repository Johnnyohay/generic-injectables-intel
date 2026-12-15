"""Run the engine: raw -> adapted -> joined -> signals -> outputs.

  python -m engine.run                 # full run, writes CSVs and (if BQ_DATASET is set) BigQuery
  python -m engine.run --no-sheets     # local run, CSV output only (flag kept; there is no Sheet now)
  python -m engine.run --offline DIR   # use raw files already in DIR (no downloads); the day is
                                       # taken from the folder name (data/raw/2026-12-04) or --date
"""
import argparse
import os
import json
import shutil
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from . import adapt, ai, companies, context, decision, dq, join, radar, raw, signals
from .config import DATA_DIR, active_areas, config_files_hash, enabled_sources, load, scope_hash


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-sheets", action="store_true")
    ap.add_argument("--offline", type=Path, help="read raw files from this folder instead of downloading")
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR)
    ap.add_argument("--date", help="run date YYYY-MM-DD (default: folder name of --offline, else today)")
    args = ap.parse_args(argv)
    day = args.date
    if not day and args.offline:
        try:
            day = date.fromisoformat(args.offline.name).isoformat()
        except ValueError:
            day = None
    return run(args.data_dir, offline=args.offline, use_sheets=not args.no_sheets, today=day)


def _fetch(srcs, raw_root: Path, offline: bool, state: dict, today: str, log: list, fallbacks: list = None,
           cache_root: Path = None) -> dict:
    """fallbacks: (source, day, reason, where) for every zip taken from the Mac mirror or the raw archive because the download failed.
    cache_root: the last downloaded copy of each FDA source (data/raw_cache, kept between runs by the workflow)."""
    fallbacks = [] if fallbacks is None else fallbacks
    cache_root = cache_root or (DATA_DIR / "raw_cache")
    files = {}
    for sid, src in srcs.items():
        d = raw_root / sid
        if src["kind"] in ("sheet_tab", "dailymed", "dailymed_titles", "not_implemented"):
            continue
        try:
            reused, version = False, ""
            if not offline and src["kind"] in ("openfda_api", "zip_file"):
                # Owner decision Dec 14: download a source only when it changed at the source.
                version = raw.probe(src)
                old = state.get(sid) if isinstance(state.get(sid), dict) else {}
                cached = cache_root / sid
                force = {x.strip() for x in os.environ.get("FORCE_SOURCES", "").split(",") if x.strip()}
                if ("all" not in force and sid not in force) and version and old.get("version") == version \
                        and cached.is_dir() and any(cached.iterdir()):
                    d.mkdir(parents=True, exist_ok=True)
                    for f in cached.iterdir():
                        shutil.copy2(f, d / f.name)
                    files[sid], reused = sorted(d.glob("*")), True
            if reused:
                pass
            elif offline:
                files[sid] = sorted(d.glob("*"))
            elif src["kind"] == "openfda_api":
                files[sid] = raw.fetch_openfda(src, d)
            elif src["kind"] == "zip_file":
                try:
                    files[sid] = raw.fetch_zip(src, d)
                except raw.NotAZip as e:
                    from . import archive, mirror
                    got, where = mirror.pull(sid, d), "Mac mirror"
                    if not got:
                        got, where = archive.last_good_zip(sid, today, d, raw_root.parent.parent), "raw archive"
                    if not got:
                        raise
                    files[sid], day = got
                    fallbacks.append((sid, day, str(e), where))
            elif src["kind"] == "radar_json":
                files[sid] = radar.fetch(src, d)
            if not offline and not reused and version and files.get(sid):
                cached = cache_root / sid             # keep a copy for the days the source does not change
                shutil.rmtree(cached, ignore_errors=True)
                cached.mkdir(parents=True, exist_ok=True)
                for f in files[sid]:
                    shutil.copy2(f, cached / Path(f).name)
            h = raw.folder_hash(files[sid]) if files[sid] else ""
            prev = state.get(sid)
            prev = prev if isinstance(prev, dict) else {"hash": prev, "changed_on": None}
            changed = prev.get("hash") != h
            fb = next((f for f in fallbacks if f[0] == sid), None)
            status = f"ok, {fb[3]} copy from {fb[1]} (download refused)" if fb else (
                "ok, not changed at the source: stored copy used, no download" if reused else "ok")
            log.append((sid, status, len(files[sid]), "changed" if changed else "unchanged"))
            state[sid] = {"hash": h, "changed_on": today if changed or not prev.get("changed_on") else prev["changed_on"],
                          "version": "" if fb else version}
        except Exception as e:  # one failing source must not stop the others
            files[sid] = []
            log.append((sid, f"FAILED: {e}", 0, ""))
    return files


def _titles(cfg, srcs, files, raw_root, offline, data_dir, today, log):
    """Label titles for the records that need one (decision L / never-injected check).
    Order: raw_root/dailymed_label_titles/titles.json if present (a rebuild of a stored day),
    else the cache data/label_titles.json, fetching what is missing when online."""
    src = srcs.get("dailymed_label_titles")
    if not src:
        return {}
    groups = cfg.get("dosage_form_groups", {})
    ids = [adapt.label_set_id(r) for r in dq._json_records(files["ndc"]) if adapt.needs_title(r, srcs["ndc"], groups)]
    stored = raw_root / "dailymed_label_titles" / "titles.json" if raw_root is not None else None
    cache = data_dir / "label_titles.json"
    if stored is not None and stored.exists() and (offline or raw_root is None):
        return json.loads(stored.read_text())
    if offline or raw_root is None:
        c = json.loads(cache.read_text()) if cache.exists() else {}
        return {s: c[s]["title"] for s in ids if s in c}
    t = raw.fetch_label_titles(src, raw_root / "dailymed_label_titles", ids, cache, today)
    if log is not None:
        log.append(("dailymed_label_titles", "ok", len(t), f"{len(set(ids))} set IDs needed"))
    return t


def _build(cfg, srcs, files, ashp_df, company_map, raw_root=None, offline=True, log=None, data_dir=None, today=None):
    """raw files -> adapted -> joined, with the current config."""
    m = cfg["mappings"]
    adapted = {}
    if not files.get("ndc"):
        raise SystemExit("NDC source returned no data; stopping (nothing to join).")
    titles = _titles(cfg, srcs, files, raw_root, offline, data_dir or DATA_DIR, today or date.today().isoformat(), log)
    adapted.update(adapt.adapt_ndc(files["ndc"], m["ndc"], srcs["ndc"], rules=cfg["rules"],
                                   groups=cfg.get("dosage_form_groups", {}), titles=titles))
    if files.get("shortages_fda"):
        adapted.update(adapt.adapt_shortages_fda(files["shortages_fda"], m["shortages_fda"], srcs["shortages_fda"], rules=cfg["rules"]))
    if files.get("orange_book"):
        adapted.update(adapt.adapt_orange_book(files["orange_book"], m["orange_book"], srcs["orange_book"]))
    if files.get("drugs_at_fda"):
        adapted.update(adapt.adapt_drugs_at_fda(files["drugs_at_fda"], m["drugs_at_fda"], srcs["drugs_at_fda"]))
    if files.get("recalls_openfda"):
        adapted.update(adapt.adapt_recalls(files["recalls_openfda"], m["recalls_openfda"], srcs["recalls_openfda"]))
    adapted.update(adapt.adapt_ashp_manual(ashp_df, m["shortages_ashp"], rules=cfg["rules"]))
    dm = srcs.get("dailymed_packaging")
    if raw_root is not None and dm and (active_areas(cfg) or not dm.get("only_when_ta_filter_active")):
        prod_in_area, _ = join.filter_areas(cfg, adapted["product"], adapted.get("shortage", pd.DataFrame()))
        d = raw_root / "dailymed_packaging"
        dm_files = sorted(d.glob("*.json")) if offline else raw.fetch_dailymed(dm, d, prod_in_area["spl_set_id"].tolist())
        adapted.update(adapt.adapt_dailymed(dm_files))
        if log is not None:
            log.append(("dailymed_packaging", "ok", len(dm_files), ""))
    joined = join.build(cfg, adapted, company_map)
    return adapted, joined


def _rebuild_previous(cfg, srcs, data_dir: Path, day: str, ashp_df, company_map):
    """Guardrail G1: rebuild a previous day from its raw files with the CURRENT config.
    Uses data/raw/<day>, or the raw-archive release if the folder is not here."""
    raw_dir = data_dir / "raw" / day
    if not (raw_dir / "ndc").exists():
        try:
            from . import archive
            archive.main(["restore", day, "--data-dir", str(data_dir)])
        except Exception:
            return None, "previous raw not found; compared with the stored snapshot"
    files = {sid: sorted((raw_dir / sid).glob("*")) for sid in srcs if (raw_dir / sid).exists()}
    _, joined_prev = _build(cfg, srcs, files, ashp_df, company_map, raw_dir, True, None, data_dir, day)
    return joined_prev, f"{day} rebuilt from raw with the current config"


def _counts(files, adapted, srcs) -> dict:
    c = {"ndc_raw_records": adapted["_ndc_audit"]["raw_records"]}
    if files.get("shortages_fda"):
        c["shortages_raw_records"] = sum(1 for _ in dq._json_records(files["shortages_fda"]))
    if files.get("orange_book"):
        c["orange_book_rows"] = len(adapted.get("application", []))
    return c


def run(data_dir: Path, offline: Path = None, use_sheets: bool = True, today: str = None):
    cfg = load()
    today = today or date.today().isoformat()
    srcs = enabled_sources(cfg)
    raw_root = offline or (data_dir / "raw" / today)
    state_file = data_dir / "state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    snap_dir = data_dir / "snapshots"
    log = []

    # Owner decision Dec 14: BigQuery is the only database. No Google Sheet read or write.
    # ---- RAW ----
    fallbacks = []
    files = _fetch(srcs, raw_root, bool(offline), state, today, log, fallbacks, data_dir / "raw_cache")

    # Owner rule (Dec 14): refresh on change. Rebuild, write BigQuery and start the AI run + dashboard export only
    # when a source (FDA or radar), the config or the engine code changed since the last complete build.
    # context sources (claims, ethics, environment; owner decision Dec 14): cached, never block the run
    ctx_log, ctx_files = [], {}
    if not offline and (cfg["rules"].get("context") or {}).get("enabled"):
        ctx_files = context.fetch(cfg, data_dir / "context", ctx_log)
        for name, status in ctx_log:
            print(f"context {name}: {status}")
    build_sig = _signature(state, files)
    if ctx_files:
        build_sig["_context"] = context.signature(ctx_files)
    ai_lookup = _ai_lookup(data_dir, offline)          # the AI run's checked name matches and text readings (Dec 15)
    build_sig["_ai"] = decision.ai_lookup_hash(ai_lookup)
    changed = sorted(k for k in build_sig if build_sig.get(k) != (state.get("_built") or {}).get(k))
    if not offline and not os.environ.get("FORCE_SOURCES", "").strip() and not changed:
        print("No change at any source, in the config or in the code since the last build: nothing to refresh.")
        _output(changed="false", changed_sources="")
        return None, None
    print("Refresh because these changed:", ", ".join(changed) or "resync on request")

    # ---- G2: column check first (BLOCK stops here) ----
    report = dq.check_columns(today, files, srcs, cfg["mappings"])
    if any(r["status"] == "BLOCK" for r in report):
        _stop(data_dir, today, pd.DataFrame(report, columns=dq.COLUMNS), pd.DataFrame(columns=dq.RECON_COLUMNS))

    # ---- ADAPTED + JOINED ----
    ashp_df = _local_ashp(data_dir)
    company_map = _local_csv(data_dir / "company_map.csv")
    adapted, joined = _build(cfg, srcs, files, ashp_df, company_map, raw_root, bool(offline), log, data_dir, today)
    _write_csvs(adapted, data_dir / "adapted")
    joined["label_facts"] = ai.fill_gaps(joined["label_facts"], cfg)
    # Context only (not a case source): news from the learning hub's radar subject, as labels.
    rsrc = next(((k, v) for k, v in srcs.items() if v["kind"] == "radar_json"), None)
    if rsrc and files.get(rsrc[0]):
        mentions = radar.link(radar.load(files[rsrc[0]]), joined["molecule_summary"], rsrc[1], today)
        ms = radar.add_to_summary(joined["molecule_summary"], mentions)
        ms = radar.add_watch_and_theme(ms, radar.load(files[rsrc[0]], "companies.json"),
                                       radar.load(files[rsrc[0]], "sectors.json"), rsrc[1])
        joined["molecule_summary"] = radar.combine(ms)
        joined["radar_mentions"] = mentions
    if ctx_files:
        try:
            ob = files.get("orange_book") or []
            joined["context_drug"] = context.build(joined["molecule_summary"], {**ctx_files, "today": today,
                                                   "ob_zip": next((f for f in ob if str(f).endswith(".zip")), None)})
        except Exception as e:  # noqa: BLE001  context never stops the run
            print(f"::warning::context sources not built: {type(e).__name__}: {e}")
    # decision engine (team proposal Dec 15): every in-scope product line, same rules, score + coverage + range
    try:
        joined["decision_lines"], joined["decision_result"] = decision.build(
            joined, joined.get("context_drug"), cfg, ctx_files.get("partb"), today,
            next((f for f in (files.get("orange_book") or []) if str(f).endswith(".zip")), None),
            cms_files={k: ctx_files.get(k) for k in ("medicaid", "partd")}, ai_lookup=ai_lookup)
        r = joined["decision_result"].iloc[0]
        print(f"decision: {r.get('decision')} | {r.get('top_line', '')} | rules {r.get('rules_hash', '')}")
    except Exception as e:  # noqa: BLE001  the decision step never stops the data run
        print(f"::warning::decision engine not run: {type(e).__name__}: {e}")

    # The AI analyst runs in its own workflow after this run (owner decision Dec 14): python -m engine.analyst_run

    # ---- G1: scope change -> rebuild previous day with current config, suppress signals ----
    scope = scope_hash(cfg)
    prev_day = signals.previous_day(snap_dir, today)
    prev = signals.load_snapshot(snap_dir, prev_day) if prev_day else {}
    prev_meta = prev.get("_meta", {})
    scope_change = bool(prev_day) and prev_meta.get("scope_hash") != scope
    compare_note = f"stored snapshot {prev_day}" if prev_day else "first run"
    if scope_change:
        rebuilt, compare_note = _rebuild_previous(cfg, srcs, data_dir, prev_day, ashp_df, company_map)
        if rebuilt is not None:
            prev = signals.snapshot_tables(rebuilt)
    sig_all = signals.detect(joined, prev if prev_day else None, prev_day or "", cfg, today)
    hold = bool(cfg["rules"]["signals"].get("hold"))   # owner hold: detect, but log nothing until approved
    held = scope_change or hold
    sig = sig_all.iloc[0:0] if held else sig_all
    suppressed = sig_all.assign(suppressed_reason="scope change" if scope_change else "held until the owner approves") if held else sig_all.iloc[0:0]

    # ---- real shortage end dates (Dec 9): first day a record is seen resolved, append-only store ----
    from . import status_change
    prev_sh = prev.get("shortage_fda") if prev_day else None
    changes = status_change.detect(prev_sh, prev_day or "", joined["shortage_fda"], today) if prev_sh is not None else pd.DataFrame(columns=status_change.COLUMNS)
    store_file = snap_dir / status_change.FILE
    store = pd.read_csv(store_file, dtype=str).fillna("") if store_file.exists() else pd.DataFrame(columns=status_change.COLUMNS)
    store = pd.concat([store, changes[~changes.record_key.isin(set(store.record_key))]], ignore_index=True)
    joined["shortage_fda"] = status_change.attach(joined["shortage_fda"], store)

    # ---- G5 reconciliation + G2 checks ----
    counts = _counts(files, adapted, srcs)
    recon = dq.reconcile(today, files, srcs, adapted, joined, bool(active_areas(cfg)))
    report += dq.run_checks(today, cfg, srcs, counts, prev_meta, scope_change, dict(adapted, _files=files), joined, recon, state)
    yday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    report += [dq._row(today, f"download fallback: {sid}", "WARN", day < yday, day, "file from today or yesterday",
                       f"fda.gov refused the runner; used the {where} file of {day}; {why}") for sid, day, why, where in fallbacks]
    report = pd.DataFrame(report, columns=dq.COLUMNS)

    metrics = run_metrics(today, adapted, joined, sig, company_map, scope_change, suppressed, compare_note)
    xsrc = next((k for k, v in srcs.items() if v.get("role") == "raw_only_excluded"), None)
    if xsrc and files.get(xsrc):
        from . import excluded
        extra = excluded.metrics(files[xsrc], adapted.get("application"), today)
        metrics = pd.concat([metrics, pd.DataFrame([{"run_date": today, "metric": k, "value": v} for k, v in extra])], ignore_index=True)
    run_info = pd.DataFrame(
        [{"run_date": today, "source": s, "status": st, "files": n, "change": c} for s, st, n, c in log]
        + [{"run_date": today, "source": "areas_active", "status": ", ".join(a["name"] for a in active_areas(cfg)) or "none (all generic injectables)", "files": "", "change": ""},
           {"run_date": today, "source": "scope_hash", "status": scope + (" (SCOPE CHANGE)" if scope_change else ""), "files": "", "change": compare_note}]
    )
    _write_csvs(dict(joined, signal_log=sig, signal_log_suppressed=suppressed, dq_report=report,
                     reconciliation=recon, run_metrics=metrics, run_info=run_info), data_dir / "joined")
    if dq.has_block(report):
        _stop(data_dir, today, report, recon)

    # ---- outputs (only when no BLOCK) ----
    meta = {"date": today, "scope_hash": scope, "counts": counts,
            "companies_raw_names": int(joined["product"].labeler_name_raw.nunique()), "scope_change": scope_change}
    signals.save_snapshot(joined, snap_dir, today, meta)
    status_change.append(snap_dir, changes)      # only after a run with no BLOCK
    _write_bq(data_dir, today, joined, report, recon, run_info, metrics, sig,
              {"ashp_manual": ashp_df, "company_map": company_map})
    state["_built"] = build_sig
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=2))
    _output(changed="true", changed_sources=",".join(changed))
    print(run_info.to_string(index=False))
    print(metrics.to_string(index=False))
    print(report[report.status != "PASS"].to_string(index=False) if (report.status != "PASS").any() else "dq_report: all PASS")
    return joined, sig


def _signature(state: dict, files: dict) -> dict:
    """What the build depends on: each fetched source's content hash, the config files, the engine code."""
    import hashlib
    sig = {sid: state[sid].get("hash", "") for sid in files if isinstance(state.get(sid), dict)}
    sig["_config"] = config_files_hash()
    h = hashlib.sha256()
    for f in sorted(Path(__file__).parent.glob("*.py")):
        h.update(f.read_bytes())
    sig["_code"] = h.hexdigest()[:12]
    hi = hashlib.sha256()                       # Dec 15: team input files (ASHP, Vizient, channel fit, approvals)
    for f in sorted((Path(__file__).resolve().parent.parent / "config" / "inputs").glob("*.csv")):
        hi.update(f.name.encode() + f.read_bytes())
    sig["_inputs"] = hi.hexdigest()[:12]
    return sig


def _output(**kv):
    """Step outputs for the workflow (changed=true starts the AI run and the dashboard export)."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def _write_bq(data_dir: Path, today: str, joined, report, recon, run_info, metrics, sig, human: dict):
    """BigQuery write (only when BQ_DATASET is set). On a failure the snapshot is already saved. It leaves data/bq_failed, and the workflow fails after the commit."""
    from . import bq
    marker = data_dir / "bq_failed"
    marker.unlink(missing_ok=True)
    if not bq.enabled():
        return
    try:
        bq.write_run(today, joined, report, recon, run_info, metrics, sig, human)
        print("BigQuery: written")
    except Exception as e:                       # noqa: BLE001 (reported, then the workflow fails)
        marker.write_text(f"{today}: {type(e).__name__}: {e}\n")
        print(f"::error::BigQuery write failed: {type(e).__name__}: {e}")


def _stop(data_dir: Path, today: str, report: pd.DataFrame, recon: pd.DataFrame):
    """A BLOCK: keep the evidence locally, write nothing to the Sheet, save no snapshot, fail the run."""
    out = data_dir / "joined"
    out.mkdir(parents=True, exist_ok=True)
    report.to_csv(out / "dq_report.csv", index=False)
    recon.to_csv(out / "reconciliation.csv", index=False)
    print(report[report.status == "BLOCK"].to_string(index=False))
    raise SystemExit(f"BLOCK in dq_report ({today}). Sheet not written, snapshot not saved.")


def _ai_lookup(data_dir: Path, offline) -> pd.DataFrame:
    """BigQuery table ai_lookup (written by the AI run), checked rows only. Local file data/ai_lookup.csv when offline."""
    from . import bq
    t = pd.DataFrame()
    try:
        if not offline and bq.enabled():
            c = bq.client()
            t = pd.DataFrame([{k: "" if v is None else str(v) for k, v in r.items()}
                              for r in c.query(f"SELECT * FROM `{bq._ds(c)}.ai_lookup`").result()])
    except Exception as e:  # noqa: BLE001  first run: no table yet
        print(f"ai_lookup not read: {type(e).__name__}")
    if not len(t) and (data_dir / "ai_lookup.csv").exists():
        t = pd.read_csv(data_dir / "ai_lookup.csv", dtype=str).fillna("")
    return t[t["checked"].str.upper() == "TRUE"] if len(t) else t


def _local_ashp(data_dir: Path) -> pd.DataFrame:
    """Dec 15: the hand-entered ASHP file lives in the repo (config/inputs), so the daily run reads it too."""
    f = Path(__file__).resolve().parent.parent / "config" / "inputs" / "ashp_manual.csv"
    if f.exists():
        return pd.read_csv(f, dtype=str, comment="#").fillna("")
    return _local_csv(data_dir / "ashp_manual.csv")


def _local_csv(f: Path) -> pd.DataFrame:
    if f.exists():
        return pd.read_csv(f, dtype=str).fillna("")
    return pd.DataFrame(columns=companies.COLUMNS) if f.name == "company_map.csv" else pd.DataFrame()


def run_metrics(today, adapted, joined, sig, company_map, scope_change=False, suppressed=None, compare_note="") -> pd.DataFrame:
    """Counts the team can check every day (run_metrics tab)."""
    pv, prod, sh = joined["package"], joined["product"], joined["shortage_fda"]
    n_sh = len(sh)
    mm = sh.match_method.value_counts() if n_sh else pd.Series(dtype=int)
    has_code = int((sh.package_ndc_642 != "").sum()) if n_sh else 0
    st = sig.signal_type.value_counts() if not sig.empty else pd.Series(dtype=int)
    audit = adapted.get("_ndc_audit", {})
    n_gi, m_gi = dq.generic_injectable_match(sh)
    m = [
        ("scope_change", int(scope_change)),
        ("ndc_raw_records", audit.get("raw_records", "")),
        ("ndc_records_in_scope", len(adapted["product"])),
        ("products_records_kept", len(prod)),
        ("product_codes_unique", prod.product_ndc_642.nunique()),
        ("packages", len(pv)),
        ("package_rows_repeated_in_same_record_removed", audit.get("exact_repeats_removed", 0)),
        ("package_codes_duplicated", int(pv.package_ndc_642.duplicated().sum())),
        ("products_with_holder", int(prod.holder_found_in_orange_book.sum())),
        ("packages_with_holder", int(pv.holder_found_in_orange_book.fillna(False).astype(bool).sum())),
        ("fda_shortage_records", n_sh),
        ("fda_shortage_with_package_code", has_code),
        ("fda_shortage_matched_by_package_code", int(mm.get("package_code", 0))),
        ("fda_shortage_matched_by_name_form", int(mm.get("name_form", 0))),
        ("fda_shortage_unmatched_package_not_in_scope", int(mm.get("none_package_not_in_scope", 0))),
        ("fda_shortage_unmatched_no_name_match", int(mm.get("none_no_name_match", 0))),
        ("packages_linked_to_fda_shortage", int((pv.fda_shortage_records > 0).sum())),
        ("generic_injectable_shortage_records", n_gi),
        ("generic_injectable_shortage_matched", m_gi),
        ("drug_groups", len(joined["molecule_summary"])),
        ("drug_groups_anti_infectives", int(joined["molecule_summary"].therapeutic_classes.str.contains("Anti-infectives").sum()) if len(joined["molecule_summary"]) else 0),
        ("products_with_drugs_at_fda_approval_date", int((prod.appl_approval_date != "").sum()) if "appl_approval_date" in prod else 0),
        ("radar_stories_linked", int(joined["radar_mentions"].story_id.nunique()) if "radar_mentions" in joined else 0),
        ("drug_groups_with_radar_label", int((joined["molecule_summary"].get("radar_label", pd.Series(dtype=str)) != "").sum())),
        ("drug_groups_with_radar_flag", int(joined["molecule_summary"].get("radar_flag", pd.Series(dtype=bool)).sum())),
        ("drug_groups_brand_only", int((joined["molecule_summary"].get("market_type", pd.Series(dtype=str)) == "brand only").sum())),
        ("drug_groups_brand_and_generic", int((joined["molecule_summary"].get("market_type", pd.Series(dtype=str)) == "brand + generic").sum())),
        ("holders_average_generic_groups", str(joined["molecule_summary"]["holders_average"].iloc[0]) if "holders_average" in joined["molecule_summary"] and len(joined["molecule_summary"]) else ""),
        ("drug_groups_trend_opening", int(joined["molecule_summary"].get("trend", pd.Series(dtype=str)).str.startswith("opening").sum())),
        ("drug_groups_with_precedent", int((joined["molecule_summary"].get("precedent_count", pd.Series(dtype=int)) > 0).sum())),
        ("drug_groups_supply_challenge", int(joined["molecule_summary"].get("supply_label", pd.Series(dtype=str)).str.startswith("supply challenge").sum())),
        ("drug_groups_supply_improving", int(joined["molecule_summary"].get("supply_label", pd.Series(dtype=str)).str.contains("improving").sum())),
        ("records_dosage_form_group_unspecified", int((prod.dosage_form_group == "unspecified").sum()) if "dosage_form_group" in prod else 0),
        ("records_resolved_from_label_title", int((prod.dosage_form_group_how == "label title").sum()) if "dosage_form_group_how" in prod else 0),
        ("drugs_on_fda_shortage_list", int(joined["molecule_summary"].on_fda_list.sum()) if len(joined["molecule_summary"]) else 0),
        ("companies_raw_names", prod.labeler_name_raw.nunique()),
        ("companies_after_cleaning_rules", prod.company_clean.nunique()),
        ("companies_after_approved_map", prod.company.nunique()),
        ("company_map_rows_approved", len(companies.approved_map(company_map))),
        ("signals_total", len(sig)),
    ] + [(f"signals_{k.lower()}", int(v)) for k, v in st.items()]
    if suppressed is not None and not suppressed.empty:
        m += [(f"signals_suppressed_{k.lower()}", int(v)) for k, v in suppressed.signal_type.value_counts().items()]
    return pd.DataFrame([{"run_date": today, "metric": k, "value": v} for k, v in m])


def _write_csvs(tables: dict, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        if isinstance(df, pd.DataFrame):
            df.to_csv(out / f"{name}.csv", index=False)


if __name__ == "__main__":
    main()
