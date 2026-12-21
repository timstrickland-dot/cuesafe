from __future__ import annotations

import os
from pathlib import Path

AUDIO_EXTENSIONS = frozenset(
    {
        ".mp3",
        ".m4a",
        ".aac",
        ".wav",
        ".aiff",
        ".aif",
        ".flac",
        ".alac",
        ".ogg",
        ".opus",
        ".wma",
    }
)


def iter_audio_files(root: Path, follow_symlinks: bool = False) -> list[Path]:
    """Recursively list audio files under root."""
    root = root.resolve()
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=follow_symlinks):
        for name in filenames:
            p = Path(dirpath) / name
            if p.suffix.lower() in AUDIO_EXTENSIONS:
                try:
                    if p.is_file():
                        out.append(p.resolve())
                except OSError:
                    continue
    return out


def bucket_by_size(paths: list[Path]) -> dict[int, list[Path]]:
    buckets: dict[int, list[Path]] = {}
    for p in paths:
        try:
            st = p.stat()
        except OSError:
            continue
        sz = st.st_size
        buckets.setdefault(sz, []).append(p)
    return buckets
