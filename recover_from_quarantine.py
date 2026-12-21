#!/usr/bin/env python3
"""
Recover audio files from the quarantine folder (quarantine_dir in config.ini) when no duplicate exists elsewhere.

Only moves files OUT of quarantine into iTunes Media Music/_Recovered/ when the content
(SHA-256) does not already exist under ~/Music outside the quarantine folder.
Does not delete anything. Dry run by default; pass --apply to move files.
Files that the rekordbox XML still points at are never moved, so rekordbox links stay
intact. --apply refuses to run without a readable rekordbox collection export.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
from pathlib import Path

from music_dedupe import config
from music_dedupe.library_consolidation import itunes_recovered_dir
from music_dedupe.rekordbox import (
    find_rekordbox_xml,
    load_paths_strict,
    parse_rekordbox_tracks,
    path_in_rekordbox,
)

CHUNK = 1024 * 1024

DEFAULT_QUARANTINE = config.quarantine_dir()
DEFAULT_MUSIC_ROOT = config.music_root()
DEFAULT_RECOVERED = itunes_recovered_dir()


def _is_under(path: Path, ancestor: Path) -> bool:
    try:
        path.resolve().relative_to(ancestor.resolve())
        return True
    except ValueError:
        return False


def sha256_file(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while True:
                b = f.read(CHUNK)
                if not b:
                    break
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


def build_hash_index_outside_quarantine(
    music_root: Path,
    quarantine_dir: Path,
) -> dict[str, list[Path]]:
    """
    Map sha256 -> list of paths under music_root that are NOT inside quarantine_dir.
    """
    index: dict[str, list[Path]] = {}
    music_root = music_root.resolve()
    quarantine_dir = quarantine_dir.resolve()
    try:
        for path in music_root.rglob("*"):
            if not path.is_file():
                continue
            if _is_under(path, quarantine_dir):
                continue
            digest = sha256_file(path)
            if digest is None:
                continue
            index.setdefault(digest, []).append(path)
    except OSError as e:
        print(f"Warning while indexing {music_root}: {e}", file=sys.stderr)
    return index


def unique_recovered_path(recovered_dir: Path, filename: str) -> Path:
    dest = recovered_dir / filename
    if not dest.exists():
        return dest
    stem = Path(filename).stem
    suf = Path(filename).suffix
    n = 1
    while True:
        candidate = recovered_dir / f"{stem}_{n}{suf}"
        if not candidate.exists():
            return candidate
        n += 1


def add_to_index(index: dict[str, list[Path]], digest: str, path: Path) -> None:
    index.setdefault(digest, []).append(path)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="Restore quarantined files when no duplicate exists elsewhere in your music "
        "folder. Dry run unless --apply is given."
    )
    ap.add_argument(
        "--quarantine",
        type=Path,
        default=DEFAULT_QUARANTINE,
        help=f"Quarantine folder (default: {DEFAULT_QUARANTINE})",
    )
    ap.add_argument(
        "--music-root",
        type=Path,
        default=DEFAULT_MUSIC_ROOT,
        help=f"Search for duplicates under this tree (default: {DEFAULT_MUSIC_ROOT})",
    )
    ap.add_argument(
        "--recovered",
        type=Path,
        default=DEFAULT_RECOVERED,
        help=f"Destination for restores (default: .../Music/_Recovered)",
    )
    ap.add_argument(
        "--rekordbox-xml",
        type=Path,
        default=None,
        help="rekordbox collection export (default: rekordbox_xml from config.ini). "
        "Required and checked with --apply.",
    )
    ap.add_argument(
        "--apply",
        action="store_true",
        help="Actually move files out of quarantine. Without it, only prints what would happen.",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Print actions only (the default; kept for compatibility).",
    )
    args = ap.parse_args(argv)
    if args.apply and args.dry_run:
        ap.error("--apply and --dry-run cannot be combined")
    dry_run = not args.apply
    if dry_run:
        print("Dry run: no files will be moved. Pass --apply to move them.", file=sys.stderr)

    quarantine_dir = args.quarantine.expanduser().resolve()
    music_root = args.music_root.expanduser().resolve()
    recovered_dir = args.recovered.expanduser().resolve()

    if not quarantine_dir.is_dir():
        print(f"Quarantine folder not found: {quarantine_dir}", file=sys.stderr)
        sys.exit(1)

    # Files rekordbox still points at stay where they are. --apply fails closed without the XML;
    # a dry run uses the XML if it can, so the preview matches what --apply would do.
    if not dry_run:
        rb_paths, rb_xml = load_paths_strict(args.rekordbox_xml)
        print(f"Rekordbox: {len(rb_paths)} track path(s) from {rb_xml}", file=sys.stderr)
    else:
        rb_xml = find_rekordbox_xml(args.rekordbox_xml)
        rb_paths = parse_rekordbox_tracks(rb_xml) if rb_xml is not None else set()
        if rb_xml is None:
            print(
                "Warning: rekordbox XML not found; this preview cannot show which files rekordbox "
                "still uses. --apply will refuse to run without it.",
                file=sys.stderr,
            )

    print(f"Indexing files under {music_root} (excluding {quarantine_dir})...", file=sys.stderr)
    index = build_hash_index_outside_quarantine(music_root, quarantine_dir)
    n_paths = sum(len(v) for v in index.values())
    print(f"Indexed {len(index)} unique hash(es), {n_paths} file path(s).", file=sys.stderr)

    quarantine_files = sorted(
        p for p in quarantine_dir.rglob("*") if p.is_file()
    )
    if not quarantine_files:
        print("No files in quarantine.", file=sys.stderr)
        return

    for src in quarantine_files:
        if path_in_rekordbox(src, rb_paths):
            print(f"Skip (rekordbox still uses this file): {src}")
            continue

        digest = sha256_file(src)
        if digest is None:
            print(f"Skip (unreadable): {src}", file=sys.stderr)
            continue

        # Index may list paths that were deleted since the index was built; require a real file on disk.
        # Copies already under _Recovered are not "library" duplicates — ignore them for skip logic.
        existing_paths = index.get(digest, [])
        valid_paths = [
            p
            for p in existing_paths
            if os.path.exists(p) and not _is_under(Path(p), recovered_dir)
        ]
        if valid_paths:
            print(f"OK (duplicate exists elsewhere): {src}")
            continue

        dest = unique_recovered_path(recovered_dir, src.name)
        stale = bool(existing_paths)
        if dry_run:
            label = "Restored (stale index)" if stale else "Restored"
            print(f"{label}: {dest}  (from {src})  [dry-run]")
            add_to_index(index, digest, dest)
            continue
        try:
            recovered_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            label = "Restored (stale index)" if stale else "Restored"
            print(f"{label}: {dest}  (from {src})")
            add_to_index(index, digest, dest)
        except OSError as e:
            print(f"ERROR moving {src}: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
