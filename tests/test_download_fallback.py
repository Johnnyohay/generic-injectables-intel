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


def test_mirror_comes_before_the_archive(tmp_path, monkeypatch):
    """When fda.gov refuses the runner, the Mac mirror file is used first; the archive only if the mirror has none."""
    from engine import archive, mirror, run
    monkeypatch.setattr(raw, "fetch_zip", lambda src, d: (_ for _ in ()).throw(raw.NotAZip("refused")))
    calls = []

    def fake_pull(sid, d):
        calls.append("mirror")
        d.mkdir(parents=True, exist_ok=True)
        (d / "source.zip").write_bytes(b"PK\x03\x04mirror")
        return [d / "source.zip"], "2026-12-09"
    monkeypatch.setattr(mirror, "pull", fake_pull)
    monkeypatch.setattr(archive, "last_good_zip", lambda *a, **k: calls.append("archive"))
    fb, log = [], []
    files = run._fetch({"orange_book": {"kind": "zip_file", "url": "x"}}, tmp_path / "raw" / "2026-12-09", False, {}, "2026-12-09", log, fb)
    assert calls == ["mirror"]
    assert fb == [("orange_book", "2026-12-09", "refused", "Mac mirror")]
    assert "Mac mirror copy from 2026-12-09" in log[0][1] and files["orange_book"]


def test_unchanged_source_is_not_downloaded_again(tmp_path, monkeypatch):
    """Owner decision Dec 14: a source is downloaded only when it changed at the source."""
    from engine import raw, run
    calls = []

    def fake_fetch(src, d):
        calls.append(1)
        d.mkdir(parents=True, exist_ok=True)
        f = d / "page_000.json"
        f.write_text('{"results": []}')
        return [f]
    monkeypatch.setattr(raw, "fetch_openfda", fake_fetch)
    version = {"v": "openfda 2026-12-12 100"}
    monkeypatch.setattr(raw, "probe", lambda src: version["v"])
    srcs = {"ndc": {"kind": "openfda_api", "url": "u"}}
    state, cache = {}, tmp_path / "raw_cache"
    run._fetch(srcs, tmp_path / "raw" / "d1", False, state, "2026-12-13", [], [], cache)
    assert len(calls) == 1 and state["ndc"]["version"] == version["v"]
    log = []
    files = run._fetch(srcs, tmp_path / "raw" / "d2", False, state, "2026-12-14", log, [], cache)
    assert len(calls) == 1 and files["ndc"] and "no download" in log[0][1]       # stored copy used
    version["v"] = "openfda 2026-12-15 101"
    run._fetch(srcs, tmp_path / "raw" / "d3", False, state, "2026-12-15", [], [], cache)
    assert len(calls) == 2                                                          # changed: downloaded
    version["v"] = ""
    run._fetch(srcs, tmp_path / "raw" / "d4", False, state, "2026-12-16", [], [], cache)
    assert len(calls) == 3                                                          # no check possible: downloaded
