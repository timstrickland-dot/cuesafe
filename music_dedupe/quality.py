from __future__ import annotations

from pathlib import Path
from typing import Any

from music_dedupe.rekordbox import path_in_rekordbox

LOSSLESS_EXT = frozenset({".flac", ".wav", ".aiff", ".aif", ".alac"})
LOSSLESS_HINT = ("FLAC", "WavPack", "APE", "ALAC")


def _file_size_bytes(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def quality_key(path: Path, meta: dict[str, Any]) -> tuple[int, int, int, str]:
    """
    Higher is better. Order: lossless > bitrate > file size > path (stable tie-break).
    Tier: 3 = lossless, 1 = lossy.
    """
    ext = path.suffix.lower()
    br = meta.get("bitrate")
    b = int(br) if isinstance(br, int) else 0
    fmt = (meta.get("format") or "") or ""
    sz = _file_size_bytes(path)

    if ext in LOSSLESS_EXT:
        return (3, b, sz, str(path))
    if ext == ".m4a" and "alac" in fmt.lower():
        return (3, b, sz, str(path))
    if any(h in fmt for h in LOSSLESS_HINT):
        return (3, b, sz, str(path))

    return (1, b, sz, str(path))


def pick_best(paths: list[Path], metas: dict[Path, dict[str, Any]]) -> Path:
    """Prefer lossless, then bitrate, then larger file, then path order."""
    best = paths[0]
    best_key = quality_key(best, metas.get(best, {}))
    for p in paths[1:]:
        k = quality_key(p, metas.get(p, {}))
        if k > best_key:
            best, best_key = p, k
    return best


def choose_keeper_with_rekordbox(
    paths: list[Path],
    metas: dict[Path, dict[str, Any]],
    rekordbox_paths: set[str],
) -> tuple[Path, str]:
    """
    If the group has Rekordbox references: keep the Rekordbox-linked file only when its
    quality is equal to or better than the best overall duplicate; otherwise keep the
    global best and plan to relink Rekordbox.
    """
    global_best = pick_best(paths, metas)
    rb_in = [p for p in paths if path_in_rekordbox(p, rekordbox_paths)]
    if not rb_in:
        return (
            global_best,
            "No Rekordbox reference in this group; selected highest overall quality "
            "(lossless, then bitrate, then file size).",
        )

    rb_best = pick_best(rb_in, metas)
    k_rb = quality_key(rb_best, metas.get(rb_best, {}))
    k_g = quality_key(global_best, metas.get(global_best, {}))

    if k_rb > k_g:
        return (
            rb_best,
            "Rekordbox-linked copy is higher quality than other duplicates on this ranking; keeping that file.",
        )
    if k_rb == k_g:
        return (
            rb_best,
            "Rekordbox-linked copy matches the best overall quality; preferring that path for consistency.",
        )
    return (
        global_best,
        "A duplicate outside the Rekordbox reference is higher quality (lossless > bitrate > file size). "
        "Keeping the best file overall; relink Rekordbox entries flagged with needs_relink.",
    )


def needs_relink_for_file(path: Path, keeper: Path, in_rekordbox: bool) -> bool:
    """True if Rekordbox still points here but we chose a different keeper."""
    if not in_rekordbox:
        return False
    try:
        return path.resolve() != keeper.resolve()
    except OSError:
        return str(path) != str(keeper)
