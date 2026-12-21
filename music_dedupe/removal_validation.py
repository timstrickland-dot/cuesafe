from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from music_dedupe.rekordbox import path_in_rekordbox

SKIP_INSUFFICIENT = "insufficient real duplicates"
SKIP_KEEPER_MISSING = "keeper missing"


@dataclass
class RemovalPrep:
    """Result of execution-time validation before any move/delete."""

    ok: bool
    group_id: int
    keeper: Path | None = None
    to_remove: list[Path] = field(default_factory=list)
    blocked: list[Path] = field(default_factory=list)
    skip_reason: str | None = None


def _realpath_existing(path: Path) -> Path | None:
    if not os.path.exists(path):
        return None
    return Path(os.path.realpath(path))


def prepare_removal_at_execution(
    group: dict[str, Any],
    rekordbox_paths: set[str],
) -> RemovalPrep:
    """
    Rebuild the real file set at execution time: existing paths only, realpath-normalized,
    deduplicated. Enforce at least two unique files, keeper in set, and Rekordbox rules for
    deletion candidates.
    """
    gid = int(group.get("group_id", 0))
    rb = rekordbox_paths or set()

    valid: set[Path] = set()
    entry_by_real: dict[Path, dict[str, Any]] = {}

    for f in group.get("files", []):
        p = Path(f["path"])
        rp = _realpath_existing(p)
        if rp is None:
            continue
        valid.add(rp)
        if rp not in entry_by_real:
            entry_by_real[rp] = dict(f)
        else:
            old = entry_by_real[rp]
            merged = dict(old)
            merged.update(f)
            merged["in_rekordbox"] = bool(old.get("in_rekordbox")) or bool(f.get("in_rekordbox"))
            entry_by_real[rp] = merged

    if len(valid) < 2:
        return RemovalPrep(False, gid, skip_reason=SKIP_INSUFFICIENT)

    keep_str = group.get("recommended_to_keep")
    if not keep_str:
        return RemovalPrep(False, gid, skip_reason=SKIP_KEEPER_MISSING)

    keeper_path = Path(str(keep_str))
    keeper = _realpath_existing(keeper_path)
    if keeper is None or keeper not in valid:
        return RemovalPrep(False, gid, skip_reason=SKIP_KEEPER_MISSING)

    others = valid - {keeper}
    if not others:
        return RemovalPrep(False, gid, skip_reason=SKIP_INSUFFICIENT)

    to_remove: list[Path] = []
    blocked: list[Path] = []
    for p in sorted(others):
        ent = entry_by_real.get(p, {})
        if ent.get("in_rekordbox") is True or path_in_rekordbox(p, rb):
            blocked.append(p)
        else:
            to_remove.append(p)

    return RemovalPrep(
        True,
        gid,
        keeper=keeper,
        to_remove=to_remove,
        blocked=blocked,
        skip_reason=None,
    )


def filter_existing_removal_paths(paths: list[Path]) -> list[Path]:
    """Final belt-and-suspenders: realpath + exists + dedupe."""
    out: list[Path] = []
    seen: set[Path] = set()
    for p in paths:
        if not os.path.exists(p):
            continue
        rp = Path(os.path.realpath(p))
        if rp in seen:
            continue
        seen.add(rp)
        out.append(rp)
    return out
