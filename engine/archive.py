"""Permanent raw storage (decision Dec 4): one compressed file per day in the
GitHub Release "raw-archive". Adapted and joined layers can always be rebuilt
from these files with --offline.

  python -m engine.archive pack 2026-12-04       # data/raw/2026-12-04 -> data/archive/raw-2026-12-04.tar.gz
  python -m engine.archive upload 2026-12-04     # needs gh and a token (the daily workflow does this)
  python -m engine.archive restore 2026-12-04    # download from the release and unpack to data/raw/2026-12-04
  python -m engine.run --offline data/raw/2026-12-04 --no-sheets   # rebuild that day
"""
import argparse
import subprocess
import tarfile
from pathlib import Path

from .config import DATA_DIR

RELEASE = "raw-archive"


def archive_name(day: str) -> str:
    return f"raw-{day}.tar.gz"


def pack(raw_day_dir: Path, out_dir: Path) -> Path:
    raw_day_dir = Path(raw_day_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / archive_name(raw_day_dir.name)
    with tarfile.open(out, "w:gz") as tar:
        tar.add(raw_day_dir, arcname=raw_day_dir.name)
    return out


def unpack(archive: Path, raw_root: Path) -> Path:
    """Unpack into raw_root/<day>. Only plain files and folders under <day>/ are accepted."""
    raw_root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        day = members[0].name.split("/")[0]
        for m in members:
            if not (m.isfile() or m.isdir()) or m.name.split("/")[0] != day or ".." in Path(m.name).parts:
                raise ValueError(f"unexpected entry in archive: {m.name}")
        tar.extractall(raw_root, members=members, filter="data")
    return raw_root / day


def _gh(*args):
    subprocess.run(["gh", *args], check=True)


def upload(file: Path):
    if subprocess.run(["gh", "release", "view", RELEASE], capture_output=True).returncode != 0:
        _gh("release", "create", RELEASE, "--title", "Raw archive",
            "--notes", "One file per day: the raw source files exactly as published. Never edited.")
    _gh("release", "upload", RELEASE, str(file), "--clobber")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["pack", "upload", "restore"])
    ap.add_argument("day")
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR)
    a = ap.parse_args(argv)
    arch_dir = a.data_dir / "archive"
    f = arch_dir / archive_name(a.day)
    if a.action == "pack":
        f = pack(a.data_dir / "raw" / a.day, arch_dir)
        print(f, f.stat().st_size, "bytes")
    elif a.action == "upload":
        upload(f)
    else:
        arch_dir.mkdir(parents=True, exist_ok=True)
        _gh("release", "download", RELEASE, "--pattern", archive_name(a.day), "--dir", str(arch_dir), "--clobber")
        print(unpack(f, a.data_dir / "raw"))


if __name__ == "__main__":
    main()
