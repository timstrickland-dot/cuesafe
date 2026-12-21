from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from music_dedupe import config


def itunes_music_library_root() -> Path:
    """
    Apple Music managed audio folder (set music_library in config.ini).
    Use this everywhere the iTunes-managed audio library tree is meant.
    """
    return config.music_library()


def itunes_recovered_dir() -> Path:
    """Default restore folder: iTunes Media Music/_Recovered (same tree as ``itunes_music_library_root``)."""
    return itunes_music_library_root() / "_Recovered"


def _sanitize_dir_component(name: str, fallback: str) -> str:
    name = (name or "").strip()
    if not name:
        return fallback
    for ch in ":/\\":
        name = name.replace(ch, "-")
    name = re.sub(r"[\x00-\x1f]", "", name)
    name = name.strip(". ")
    return name[:200] if name else fallback


def keeper_is_inside_itunes_music(keeper: Path, root: Path | None = None) -> bool:
    """True if keeper path is under the iTunes Media Music folder."""
    root = root or itunes_music_library_root()
    try:
        keeper_res = keeper.resolve()
        root_res = root.resolve()
        keeper_res.relative_to(root_res)
        return True
    except (ValueError, OSError):
        return False


def target_library_path_for_keeper(
    keeper: Path,
    meta: dict[str, Any],
    root: Path | None = None,
) -> Path:
    """
    Expected destination under iTunes Media Music: Artist/Album/filename when possible.
    If artist and album are both missing from tags, use _Unsorted/filename.
    """
    root = root or itunes_music_library_root()
    filename = keeper.name or "track"
    raw_artist = str(meta.get("artist") or "").strip()
    raw_album = str(meta.get("album") or "").strip()
    if not raw_artist and not raw_album:
        return root / "_Unsorted" / filename
    artist = _sanitize_dir_component(raw_artist, "Unknown Artist")
    album = _sanitize_dir_component(raw_album, "Unknown Album")
    return root / artist / album / filename


def consolidation_annotation(
    keeper: Path,
    meta: dict[str, Any],
    root: Path | None = None,
) -> tuple[bool, str]:
    """
    needs_move_to_library: True if keeper is not already under the iTunes Music library tree.
    target_library_path: where the keeper should live after consolidation (annotation only).
    """
    root = root or itunes_music_library_root()
    inside = keeper_is_inside_itunes_music(keeper, root)
    target = target_library_path_for_keeper(keeper, meta, root)
    if inside:
        try:
            dest_str = str(keeper.resolve())
        except OSError:
            dest_str = str(keeper)
        return False, dest_str
    return True, str(target)
