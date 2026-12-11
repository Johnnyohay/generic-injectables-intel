"""BigQuery writer: offline checks only (no network)."""
import pandas as pd

from engine import bq


def test_off_without_dataset(monkeypatch):
    monkeypatch.delenv("BQ_DATASET", raising=False)
    assert not bq.enabled()


def test_types_keep_codes_as_text():
    df = pd.DataFrame({"package_ndc_642": ["0591-2888-30"], "n": [3], "x": [1.5], "flag": [True], "code": ["00123"]})
    assert [bq.bq_type(df[c]) for c in df] == ["STRING", "INT64", "FLOAT64", "BOOL", "STRING"]


def test_clean_names():
    df = pd.DataFrame(columns=["a b", "1st", "ok_name", "x-y"])
    assert list(bq.clean_names(df).columns) == ["a_b", "c_1st", "ok_name", "x_y"]


def test_as_text_blanks_missing():
    df = pd.DataFrame({"a": [1, None], "b": ["x", None]})
    assert bq.as_text(df).values.tolist() == [["1.0", "x"], ["", ""]] or bq.as_text(df).values.tolist() == [["1", "x"], ["", ""]]


def test_run_marker_cleared_when_off(tmp_path, monkeypatch):
    from engine import run
    monkeypatch.delenv("BQ_DATASET", raising=False)
    (tmp_path / "bq_failed").write_text("old")
    run._write_bq(tmp_path, "2026-12-11", {}, None, None, None, None, None, {})
    assert not (tmp_path / "bq_failed").exists()
