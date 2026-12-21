from __future__ import annotations

from pathlib import Path
from typing import AbstractSet

from music_dedupe import config


def default_quarantine_dir() -> Path:
    return config.quarantine_dir()


def unique_quarantine_path(
    quarantine_dir: Path,
    source_file: Path,
    *,
    occupied: AbstractSet[Path] | None = None,
) -> Path:
    """
    Destination path under quarantine, preserving basename.
    If that name exists (on disk or in ``occupied``), use stem_1.suffix, stem_2.suffix, ...
    Does not create the folder, so dry runs leave the disk untouched; callers create it
    right before a real move.
    """
    occupied = occupied or frozenset()

    def taken(p: Path) -> bool:
        return p in occupied or p.exists()

    name = source_file.name
    dest = quarantine_dir / name
    if not taken(dest):
        return dest
    stem = source_file.stem
    suf = source_file.suffix
    n = 1
    while True:
        candidate = quarantine_dir / f"{stem}_{n}{suf}"
        if not taken(candidate):
            return candidate
        n += 1
