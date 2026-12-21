from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from music_dedupe.discover import iter_audio_files
from music_dedupe.hashing import hash_paths_parallel, sha256_file
from music_dedupe.library_consolidation import itunes_music_library_root
from music_dedupe.rekordbox import export_rekordbox_tracks_in_downloads


def export_rekordbox_downloads_tracks_with_library_match(
    xml_path: Path,
    *,
    workers: int,
    downloads_root: Path | None = None,
    library_root: Path | None = None,
) -> dict[str, Any]:
    """
    Rekordbox tracks under Downloads whose file content (SHA-256) also appears under the
    iTunes Media Music library folder. Read-only.
    """
    base = export_rekordbox_tracks_in_downloads(xml_path, downloads_root=downloads_root)
    tracks = base["rekordbox_download_tracks"]

    lib_root = (library_root or itunes_music_library_root()).expanduser().resolve()
    library_paths = iter_audio_files(lib_root)
    lib_hashes = hash_paths_parallel(library_paths, max_workers=workers, progress=True)

    by_digest: dict[str, list[Path]] = defaultdict(list)
    for path, dig in lib_hashes.items():
        if dig:
            by_digest[dig].append(path)

    out: list[dict[str, Any]] = []
    for row in tracks:
        p = Path(row["location"])
        if not p.is_file():
            continue
        d = sha256_file(p)
        if not d or d not in by_digest:
            continue
        out.append({**row, "has_library_match": True})

    return {"rekordbox_download_tracks_with_library_match": out}
