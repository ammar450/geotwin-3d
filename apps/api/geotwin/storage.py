"""Local filesystem storage with strict path containment and guarded archive extraction.

Layout: <root>/<project>/<dataset>/v<n>/{raw,normalized,render}
        <root>/<project>/{results,attachments,reports,uploads}
"""

import hashlib
import re
import shutil
import stat
import zipfile
from pathlib import Path
from uuid import UUID

from .config import get_settings


class StorageError(ValueError):
    pass


def root() -> Path:
    return get_settings().storage_root.resolve()


def project_dir(project_id: UUID) -> Path:
    return root() / str(project_id)


def version_dir(project_id: UUID, dataset_id: UUID, number: int) -> Path:
    return project_dir(project_id) / str(dataset_id) / f"v{number}"


def resolve_inside(base: Path, relative: str) -> Path:
    """Resolve an untrusted relative path, refusing anything that leaves `base`."""
    if "\x00" in relative:
        raise StorageError("Invalid path")
    base = base.resolve()
    target = (base / relative).resolve()
    if target != base and base not in target.parents:
        raise StorageError("Path escapes its storage area")
    return target


def safe_filename(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^\w.\- ()]", "_", name, flags=re.UNICODE).strip(". ")
    return name[-200:] or "file"


def sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def reset_dir(path: Path) -> Path:
    """Empty directory, so a retried job never mixes with leftovers of a failed attempt."""
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def extract_zip(archive: Path, dest: Path) -> list[Path]:
    """Extract with limits on count, size and ratio; rejects traversal and symlinks."""
    s = get_settings()
    out: list[Path] = []
    with zipfile.ZipFile(archive) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > s.max_archive_files:
            raise StorageError(f"Archive has more than {s.max_archive_files} files")
        total = sum(i.file_size for i in infos)
        if total > s.max_archive_bytes:
            raise StorageError("Archive is too large when extracted")
        packed = max(1, archive.stat().st_size)
        if total > 10 * 1024**2 and total / packed > s.max_archive_ratio:
            raise StorageError("Archive compression ratio is suspiciously high")
        written = 0
        for info in infos:
            if stat.S_ISLNK(info.external_attr >> 16):
                raise StorageError("Archive contains symbolic links")
            if info.filename.startswith("/") or re.match(r"^[A-Za-z]:", info.filename):
                raise StorageError("Archive contains absolute paths")
            target = resolve_inside(dest, info.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst:
                # Count real bytes: the sizes in the header can lie.
                while block := src.read(1024 * 1024):
                    written += len(block)
                    if written > s.max_archive_bytes:
                        raise StorageError("Archive is too large when extracted")
                    dst.write(block)
            out.append(target)
    return out
