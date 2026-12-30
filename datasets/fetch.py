"""Downloads registered public datasets and verifies them.

    python datasets/fetch.py list
    python datasets/fetch.py get dresden-dgm1 dresden-lod2
    python datasets/fetch.py get --demo change

Files go to datasets/downloads/<key>/. Checksums are kept in checksums.json. A file whose
checksum differs is deleted: publishers do update tiles, so look at the change first and then
use --accept-new to record the new checksum.
"""

import argparse
import fnmatch
import hashlib
import json
import sys
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

import yaml

HERE = Path(__file__).resolve().parent
OUT = HERE / "downloads"
SUMS = HERE / "checksums.json"
LIMIT = 600 * 1024**2


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def download(url, target):
    part = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "dataset-fetch/1.0"})
    with urllib.request.urlopen(request, timeout=60) as r, part.open("wb") as f:
        size = 0
        while b := r.read(1 << 20):
            size += len(b)
            if size > LIMIT:
                raise SystemExit(f"{url} is larger than expected")
            f.write(b)
    part.replace(target)


def unpack(path, pattern):
    """Extracts matching files by their bare names, so an archive cannot write elsewhere."""
    with zipfile.ZipFile(path) as z:
        for i in z.infolist():
            name = PurePosixPath(i.filename.replace("\\", "/")).name
            if i.is_dir() or not fnmatch.fnmatch(name.lower(), pattern):
                continue
            if i.file_size > 4 * 1024**3:
                raise SystemExit(f"{name} in {path.name} is too large")
            with z.open(i) as src, (path.parent / name).open("wb") as dst:
                while b := src.read(1 << 20):
                    dst.write(b)
            print(f"  unpacked {name}")


def get(key, entry, accept_new):
    known = json.loads(SUMS.read_text()) if SUMS.exists() else {}
    folder = OUT / key
    folder.mkdir(parents=True, exist_ok=True)
    print(f"{key}: {entry['title']}\n  license: {entry['license']}, credit: {entry['attribution']}")
    for f in entry["files"]:
        path, name = folder / f["save"], f"{key}/{f['save']}"
        if not path.exists():
            print(f"  downloading {f['url']}")
            download(f["url"], path)
        found = digest(path)
        if known.get(name, found) != found and not accept_new:
            path.unlink()
            raise SystemExit(f"  {name}: checksum {found} differs from the recorded one")
        if name not in known and not accept_new:
            print("  note: no checksum was recorded for this file")
        if accept_new:
            known[name] = found
            SUMS.write_text(json.dumps(known, indent=1, sort_keys=True) + "\n")
        print(f"  {f['save']}: {path.stat().st_size / 1e6:.1f} MB, checksum ok")
        if f.get("unpack"):
            unpack(path, f["unpack"])


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    a.add_argument("command", choices=["list", "get"])
    a.add_argument("keys", nargs="*")
    a.add_argument("--demo", choices=["dresden", "bridge", "change"])
    a.add_argument("--accept-new", action="store_true")
    a = a.parse_args()
    entries = yaml.safe_load((HERE / "registry.yaml").read_text(encoding="utf-8"))["datasets"]
    if a.command == "list":
        for k, e in entries.items():
            print(f"{k:14} {e['license'][:28]:30} {e['title']}")
        return
    keys = a.keys or [k for k, e in entries.items() if a.demo and e.get("demo") == a.demo]
    if not keys or set(keys) - set(entries):
        sys.exit(f"Unknown or missing dataset. Known: {', '.join(entries)}")
    for k in keys:
        get(k, entries[k], a.accept_new)


if __name__ == "__main__":
    main()
