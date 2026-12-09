"""fda.gov can refuse a cloud server: never save an error page as a zip; use the newest good archived file."""
import io
import tarfile
import zipfile

import pytest

from engine import archive, raw


def _zip_bytes():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("products.txt", "x")
    return b.getvalue()


class _R:
    def __init__(self, code, content):
        self.status_code, self.content = code, content


def test_error_page_is_never_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(raw.requests, "get", lambda *a, **k: _R(404, b"Not found"))
    monkeypatch.setattr(raw.time, "sleep", lambda s: None)
    with pytest.raises(raw.NotAZip):
        raw.fetch_zip({"url": "https://example.test/x"}, tmp_path / "ob")
    assert not (tmp_path / "ob" / "source.zip").exists()


def test_browser_headers_are_the_second_try(tmp_path, monkeypatch):
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append(headers)
        return _R(200, _zip_bytes()) if headers is raw.BROWSER else _R(404, b"Not found")
    monkeypatch.setattr(raw.requests, "get", get)
    monkeypatch.setattr(raw.time, "sleep", lambda s: None)
    f = raw.fetch_zip({"url": "https://example.test/x"}, tmp_path / "ob")
    assert len(calls) == 2 and raw.is_zip(f[0].read_bytes())


def test_last_good_zip_skips_bad_and_newer_days(tmp_path):
    raw_dir = tmp_path / "raw"
    for day, data in (("2026-12-07", _zip_bytes()), ("2026-12-08", b"Not found"), ("2026-12-10", _zip_bytes())):
        (raw_dir / day / "orange_book").mkdir(parents=True)
        (raw_dir / day / "orange_book" / "source.zip").write_bytes(data)
    got = archive.last_good_zip("orange_book", "2026-12-09", raw_dir / "2026-12-09" / "orange_book", tmp_path)
    assert got[1] == "2026-12-07" and raw.is_zip(got[0][0].read_bytes())


def test_zip_inside_archive(tmp_path):
    d = tmp_path / "2026-12-08" / "drugs_at_fda"
    d.mkdir(parents=True)
    (d / "source.zip").write_bytes(_zip_bytes())
    t = archive.pack(tmp_path / "2026-12-08", tmp_path / "a")
    assert raw.is_zip(archive._zip_in(t, "drugs_at_fda"))
    assert archive._zip_in(t, "orange_book") is None
