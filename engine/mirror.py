"""FDA zip mirror (Dec 9): fda.gov refuses the zip downloads from GitHub runners, but not from a normal computer.

A daily job on the owner's Mac downloads the zip_file sources and uploads them, unchanged, to the
GitHub Release "fda-mirror" (one asset per source: <source>.zip, replaced each day). The daily
workflow takes the file from there when fda.gov refuses it. The raw archive stays the last resort.

  python -m engine.mirror push    # on the Mac (scripts/mac_fda_mirror.sh, launchd once a day)
"""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from . import raw
from .config import load, enabled_sources

RELEASE = "fda-mirror"


def _gh(*args, capture=False):
    return subprocess.run(["gh", *args], check=True, capture_output=capture, text=True)


def push(sids=None) -> list:
    srcs = {k: v for k, v in enabled_sources(load()).items() if v.get("kind") == "zip_file" and (not sids or k in sids)}
    if subprocess.run(["gh", "release", "view", RELEASE], capture_output=True).returncode != 0:
        _gh("release", "create", RELEASE, "--title", "FDA zip mirror",
            "--notes", "The FDA zip files, downloaded once a day from a normal computer because fda.gov refuses GitHub runners. Never edited.")
    done = []
    with tempfile.TemporaryDirectory() as t:
        for sid, src in srcs.items():
            d = Path(t) / sid
            f = raw.fetch_zip(src, d)[0]          # raises NotAZip if fda.gov sends no zip: nothing is uploaded
            named = Path(t) / f"{sid}.zip"
            f.rename(named)
            _gh("release", "upload", RELEASE, str(named), "--clobber")
            done.append((sid, named.stat().st_size))
    return done


def pull(sid: str, out_dir: Path):
    """The mirrored zip of sid: ([out_dir/source.zip], 'YYYY-MM-DD' of the upload) or None."""
    try:
        assets = json.loads(_gh("release", "view", RELEASE, "--json", "assets", capture=True).stdout)["assets"]
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError):
        return None
    a = next((x for x in assets if x.get("name") == f"{sid}.zip"), None)
    if not a:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        _gh("release", "download", RELEASE, "--pattern", f"{sid}.zip", "--dir", str(out_dir), "--clobber")
    except subprocess.CalledProcessError:
        return None
    got = out_dir / f"{sid}.zip"
    if not raw.is_zip(got.read_bytes()):
        got.unlink()
        return None
    target = out_dir / "source.zip"
    got.rename(target)
    return [target], str(a.get("updatedAt") or a.get("createdAt") or "")[:10]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["push"])
    ap.add_argument("sources", nargs="*")
    a = ap.parse_args(argv)
    for sid, size in push(a.sources):
        print(f"{sid}: uploaded {size} bytes to release {RELEASE}")


if __name__ == "__main__":
    main()
