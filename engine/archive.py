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


def _zip_in(tar_path: Path, sid: str):
    with tarfile.open(tar_path, "r:gz") as tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if m.isfile() and len(parts) == 3 and parts[1] == sid and parts[2] == "source.zip":
                data = tar.extractfile(m).read()
                return data if data[:4] == b"PK\x03\x04" else None
    return None


def last_good_zip(sid: str, today: str, out_dir: Path, data_dir: Path = DATA_DIR, max_days: int = 60):
    """Newest earlier day whose <sid>/source.zip is a real zip: first in data/raw, then in the
    raw-archive release. Copies it to out_dir/source.zip. Returns ([file], day) or None."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "source.zip"
    local = sorted((p for p in (data_dir / "raw").glob(f"*/{sid}/source.zip") if p.parts[-3] < today), reverse=True)
    for p in local[:max_days]:
        data = p.read_bytes()
        if data[:4] == b"PK\x03\x04":
            target.write_bytes(data)
            return [target], p.parts[-3]
    try:
        names = subprocess.run(["gh", "release", "view", RELEASE, "--json", "assets", "--jq", ".assets[].name"],
                               capture_output=True, text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return None
    days = sorted((n[4:14] for n in names if n.startswith("raw-") and n.endswith(".tar.gz") and n[4:14] < today), reverse=True)
    arch_dir = data_dir / "archive"
    arch_dir.mkdir(parents=True, exist_ok=True)
    for day in days[:max_days]:
        f = arch_dir / archive_name(day)
        if not f.exists():
            try:
                _gh("release", "download", RELEASE, "--pattern", archive_name(day), "--dir", str(arch_dir), "--clobber")
            except subprocess.CalledProcessError:
                continue
        data = _zip_in(f, sid)
        if data:
            target.write_bytes(data)
            return [target], day
    return None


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
