from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from music_dedupe import config
from music_dedupe.quarantine import default_quarantine_dir, unique_quarantine_path
from music_dedupe.rekordbox import path_in_rekordbox


def _path_is_under(path: Path, ancestor: Path) -> bool:
    try:
        path.resolve().relative_to(ancestor.resolve())
        return True
    except (ValueError, OSError):
        return False


def apply_downloads_cleanup_plan_from_file(
    plan_path: Path,
    *,
    rekordbox_paths: set[str],
    quarantine_dir: Path | None = None,
    dry_run: bool,
) -> int:
    """
    Move Downloads copies listed in the plan to quarantine when safe_to_remove is true and
    runtime checks pass. Only sources under ~/Downloads are moved; destination is quarantine only.
    Returns 0 if all candidates succeeded or were skipped cleanly, 1 if JSON/load error.
    """
    if not rekordbox_paths:
        print(
            "Refusing to run: no Rekordbox track paths loaded. "
            "Load rekordbox.xml (default locations) or pass --rekordbox-xml.",
            file=sys.stderr,
        )
        return 1

    qdir = quarantine_dir if quarantine_dir is not None else default_quarantine_dir()
    qdir = qdir.expanduser().resolve()

    try:
        raw = plan_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as e:
        print(f"Cannot read plan {plan_path}: {e}", file=sys.stderr)
        return 1

    rows: list[dict[str, Any]]
    if isinstance(data, dict):
        rows = data.get("downloads_cleanup", [])
    elif isinstance(data, list):
        rows = data
    else:
        print("Invalid plan: expected object with downloads_cleanup or a list.", file=sys.stderr)
        return 1

    downloads_root = config.downloads_dir().resolve()
    occupied: set[Path] = set()
    move_failures = 0
    n_safe_rows = sum(1 for r in rows if r.get("safe_to_remove") is True)
    skipped = 0
    moved = 0

    print(
        f"Downloads cleanup apply: plan={plan_path} ({len(rows)} row(s), "
        f"{n_safe_rows} with safe_to_remove true) -> quarantine {qdir}",
        file=sys.stderr,
    )

    for row in rows:
        if row.get("safe_to_remove") is not True:
            continue

        dps = row.get("download_path")
        lvs = row.get("library_version")
        if not dps or not lvs:
            print(f"Skipped: (missing download_path or library_version) — {row!r}")
            skipped += 1
            continue

        src = Path(str(dps))
        lib = Path(str(lvs))

        if not _path_is_under(src, downloads_root):
            print(f"Skipped: {src} — path not under Downloads (refusing to move)")
            skipped += 1
            continue

        if not src.is_file():
            print(f"Skipped: {src} — file does not exist")
            skipped += 1
            continue

        if not os.path.isfile(lib):
            print(f"Skipped: {src} — library_version missing on disk ({lib})")
            skipped += 1
            continue

        if path_in_rekordbox(src, rekordbox_paths):
            print(f"Skipped: {src} — still present in Rekordbox library")
            skipped += 1
            continue

        dest = unique_quarantine_path(qdir, src, occupied=occupied)
        occupied.add(dest)

        if dry_run:
            print(f"[dry-run] Moved: {src} -> {dest}")
            moved += 1
            continue
        try:
            qdir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            print(f"Moved: {src} -> {dest}")
            moved += 1
        except OSError as e:
            print(f"Skipped: {src} — move failed: {e}", file=sys.stderr)
            move_failures += 1

    suffix = " (dry-run)" if dry_run else ""
    print(
        f"Done{suffix}: {moved} would move or moved, {skipped} skipped, "
        f"{move_failures} move error(s).",
        file=sys.stderr,
    )

    return 1 if move_failures else 0
