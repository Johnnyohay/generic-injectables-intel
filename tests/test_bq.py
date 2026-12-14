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


def test_renew_steps_down_when_the_sandbox_refuses(monkeypatch):
    from engine import bq

    class T:
        expires = None

    class C:
        def __init__(self):
            self.tried = []

        def get_table(self, name):
            return T()

        def update_table(self, t, fields):
            if t.expires is None:
                raise Exception("billing")
            days = round((t.expires - bq.dt.datetime.now(bq.dt.timezone.utc)).total_seconds() / 86400)
            self.tried.append(days)
            if days > 55:
                raise Exception("Table expiration time must be less than 60 days while in sandbox mode.")
    c = C()
    bq._renew(c, "p.intel.x")
    assert c.tried == [bq.RENEW_DAYS, 55]
