from __future__ import annotations

import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

from tqdm import tqdm

from music_dedupe.discover import iter_audio_files
from music_dedupe.hashing import hash_paths_parallel
from music_dedupe.library_consolidation import itunes_music_library_root
from music_dedupe.metadata import read_metadata
from music_dedupe.rekordbox import normalize_rekordbox_path


def _normalize_filename_key(filename: str) -> str:
    """Match base names like 'Track 2.mp3' to 'Track.mp3' (trailing space + digits before extension)."""
    p = Path(filename)
    stem = p.stem
    stem = re.sub(r" \d+$", "", stem)
    return f"{stem}{p.suffix}".lower()


def _meta_key(artist: str, title: str) -> tuple[str, str]:
    return (artist.strip().lower(), title.strip().lower())


def _xml_sha256_digest(el: ET.Element) -> str | None:
    """If Rekordbox stores a 64-char hex SHA-256, return it (matches our library hash index)."""
    for k, v in el.attrib.items():
        if not v:
            continue
        kl = k.lower()
        if "hash" not in kl and "sha" not in kl:
            continue
        s = str(v).strip().lower()
        if len(s) == 64 and all(c in "0123456789abcdef" for c in s):
            return s
    return None


def export_rekordbox_relink_map(
    xml_path: Path,
    *,
    workers: int,
    library_root: Path | None = None,
) -> dict[str, Any]:
    """
    For TRACK entries whose Location does not exist, suggest a path under the iTunes library
    using SHA-256 (from XML if present), normalized filename, or artist+title metadata.
    Read-only.
    """
    lib_root = (library_root or itunes_music_library_root()).expanduser().resolve()
    library_paths = iter_audio_files(lib_root)

    print(f"SHA-256 index: {len(library_paths)} file(s) under {lib_root}", file=sys.stderr)
    lib_hashes = hash_paths_parallel(library_paths, max_workers=workers, progress=True)

    by_hash: dict[str, list[Path]] = defaultdict(list)
    for path, dig in lib_hashes.items():
        if dig:
            by_hash[dig].append(path)

    by_fname: dict[str, list[Path]] = defaultdict(list)
    meta_index: dict[tuple[str, str], list[Path]] = defaultdict(list)
    meta_cache: dict[Path, tuple[str, str]] = {}

    for path in tqdm(library_paths, desc="Metadata index", unit="file"):
        by_fname[_normalize_filename_key(path.name)].append(path)
        m = read_metadata(path)
        mk = _meta_key(m.get("artist") or "", m.get("title") or "")
        meta_cache[path] = mk
        meta_index[mk].append(path)

    try:
        tree = ET.parse(xml_path)
    except (ET.ParseError, OSError) as e:
        print(f"Warning: could not read Rekordbox XML {xml_path}: {e}", file=sys.stderr)
        return {"relink_map": []}

    xml_root = tree.getroot()
    relink_map: list[dict[str, str]] = []

    for el in xml_root.iter("TRACK"):
        loc = el.attrib.get("Location") or el.attrib.get("location")
        if not loc:
            continue
        canon = normalize_rekordbox_path(loc)
        old_path_str = canon if canon else loc.strip()
        if canon and os.path.exists(canon):
            continue

        tid = str(el.attrib.get("TrackID") or el.attrib.get("TrackId") or "")
        name = el.attrib.get("Name") or ""
        artist = el.attrib.get("Artist") or ""
        mx = _meta_key(artist, name)

        new_path: Path | None = None
        match_type: str | None = None

        digest = _xml_sha256_digest(el)
        if digest and digest in by_hash:
            cands = by_hash[digest]
            if len(cands) == 1:
                new_path = cands[0]
                match_type = "hash"
            elif len(cands) > 1:
                narrowed = [p for p in cands if meta_cache.get(p) == mx]
                if len(narrowed) == 1:
                    new_path = narrowed[0]
                    match_type = "hash"

        if new_path is None:
            fk = _normalize_filename_key(Path(old_path_str).name)
            cands = list(by_fname.get(fk, []))
            if len(cands) == 1:
                new_path = cands[0]
                match_type = "filename"
            elif len(cands) > 1:
                narrowed = [p for p in cands if meta_cache.get(p) == mx]
                if len(narrowed) == 1:
                    new_path = narrowed[0]
                    match_type = "filename"

        if new_path is None and mx != ("", ""):
            cands = meta_index.get(mx, [])
            if len(cands) == 1:
                new_path = cands[0]
                match_type = "metadata"

        if new_path is not None and match_type:
            try:
                new_str = str(new_path.resolve())
            except OSError:
                new_str = str(new_path)
            if new_str != old_path_str:
                relink_map.append(
                    {
                        "track_id": tid,
                        "old_path": old_path_str,
                        "new_path": new_str,
                        "match_type": match_type,
                    }
                )

    return {"relink_map": relink_map}
