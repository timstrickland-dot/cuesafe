from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

from music_dedupe.quarantine import default_quarantine_dir, unique_quarantine_path
from music_dedupe.removal_validation import filter_existing_removal_paths, prepare_removal_at_execution


def apply_batch_removals(
    to_remove: list[Path],
    *,
    group_id: int,
    dry_run: bool,
    permanent_delete: bool,
    qdir: Path,
    verbose: bool = True,
) -> tuple[list[Path], list[dict[str, str]], list[dict[str, Any]]]:
    """
    Move to quarantine or delete each path in to_remove. Returns affected sources, items log, error fragments.
    If verbose is False, do not print per-file lines (for --auto-safe summary-only output).

    Immediately before any move/delete, paths are filtered to those that still exist
    (realpath-normalized, deduplicated).
    """
    to_remove = filter_existing_removal_paths(to_remove)
    if not to_remove:
        return [], [], []

    affected: list[Path] = []
    moves_or_removals: list[dict[str, str]] = []
    errors: list[dict[str, Any]] = []
    occupied_preview: set[Path] = set()
    for path in to_remove:
        if dry_run:
            if permanent_delete:
                if verbose:
                    print(f"  [DRY-RUN] would delete permanently: {path}", file=sys.stderr)
                affected.append(path)
                moves_or_removals.append({"from": str(path), "to": ""})
            else:
                dest = unique_quarantine_path(qdir, path, occupied=occupied_preview)
                occupied_preview.add(dest)
                if verbose:
                    print(
                        f"  [DRY-RUN] would move to quarantine: {path} -> {dest}",
                        file=sys.stderr,
                    )
                affected.append(path)
                moves_or_removals.append({"from": str(path), "to": str(dest)})
        elif permanent_delete:
            try:
                path.unlink()
                if verbose:
                    print(f"  Deleted permanently: {path}", file=sys.stderr)
                affected.append(path)
                moves_or_removals.append({"from": str(path), "to": ""})
            except OSError as e:
                if verbose:
                    print(f"  ERROR deleting {path}: {e}", file=sys.stderr)
                errors.append(
                    {
                        "group_id": group_id,
                        "action": "delete_error",
                        "path": str(path),
                        "error": str(e),
                    }
                )
        else:
            try:
                dest = unique_quarantine_path(qdir, path)
                qdir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(dest))
                if verbose:
                    print(f"  Moved to quarantine: {dest}", file=sys.stderr)
                affected.append(path)
                moves_or_removals.append({"from": str(path), "to": str(dest)})
            except OSError as e:
                if verbose:
                    print(f"  ERROR moving {path}: {e}", file=sys.stderr)
                errors.append(
                    {
                        "group_id": group_id,
                        "action": "move_error",
                        "path": str(path),
                        "error": str(e),
                    }
                )
    return affected, moves_or_removals, errors


def _format_file_line(i: int, entry: dict[str, Any]) -> str:
    br = entry.get("bitrate")
    fmt = entry.get("format") or "?"
    artist = (entry.get("artist") or "").strip()
    title = (entry.get("title") or "").strip()
    meta = " — ".join(x for x in (artist, title) if x)
    brs = f"{br} kbps" if br is not None else "? kbps"
    tail = f" | {meta}" if meta else ""
    return f"  [{i}] {entry['path']}  ({fmt}, {brs}){tail}"


def interactive_delete_groups(
    groups: list[dict[str, Any]],
    *,
    dry_run: bool,
    rekordbox_paths: set[str] | None = None,
    permanent_delete: bool = False,
    quarantine_dir: Path | None = None,
) -> tuple[list[Path], list[dict[str, Any]]]:
    """
    Prompt per group to remove extras (not the recommended keeper).

    By default extras are moved to the quarantine folder (use permanent_delete=True
    to unlink instead). Rekordbox-linked paths are never removed (safety net).

    Fails closed: every prompt defaults to No, end of input stops the review, and a
    permanent-delete session must first be confirmed by typing DELETE.

    Returns (affected_source_paths, session_log).
    """
    rb = rekordbox_paths or set()
    qdir = quarantine_dir if quarantine_dir is not None else default_quarantine_dir()
    log: list[dict[str, Any]] = []
    affected: list[Path] = []

    if not groups:
        print("No duplicate groups to review.", file=sys.stderr)
        return affected, log

    if not sys.stdin.isatty():
        print(
            "Interactive mode requires a terminal (stdin is not a TTY). "
            "Omit --interactive or use a real terminal.",
            file=sys.stderr,
        )
        return affected, log

    total = len(groups)
    if dry_run:
        mode = "DRY-RUN (no files will be moved or deleted)"
    elif permanent_delete:
        mode = "LIVE (approved files will be permanently deleted)"
    else:
        mode = f"LIVE (approved files will be moved to {qdir})"
    y_hint = (
        "delete extras permanently"
        if permanent_delete
        else f"move extras to quarantine ({qdir})"
    )
    print(
        f"\n{mode}\nReviewing {total} group(s). Commands: Y = {y_hint} / N = skip (default) / Q = quit\n",
        file=sys.stderr,
    )

    if permanent_delete and not dry_run:
        try:
            typed = input(
                "Files you approve will be PERMANENTLY DELETED, not quarantined. "
                "Type DELETE to continue: "
            ).strip()
        except EOFError:
            typed = ""
        if typed != "DELETE":
            print("Not confirmed; nothing was deleted.", file=sys.stderr)
            log.append({"action": "aborted", "reason": "delete_not_confirmed"})
            return affected, log

    for idx, group in enumerate(groups, start=1):
        gid = group.get("group_id", idx)
        methods = group.get("detection_methods", [])
        prep = prepare_removal_at_execution(group, rb)
        if not prep.ok:
            print(f"Skipped group {gid}: {prep.skip_reason}", file=sys.stderr)
            log.append(
                {
                    "group_id": gid,
                    "action": "validation_skip",
                    "reason": prep.skip_reason,
                }
            )
            continue

        keeper = prep.keeper
        to_remove = prep.to_remove
        blocked = prep.blocked
        assert keeper is not None

        if not to_remove:
            print(f"\n--- Group {gid}/{total} ---", file=sys.stderr)
            if group.get("group_has_rekordbox_reference"):
                print("Group: contains Rekordbox reference(s) (protected).", file=sys.stderr)
            print(
                "No deletable files (only one copy or all extras are Rekordbox-protected). Skipping.\n",
                file=sys.stderr,
            )
            log.append({"group_id": gid, "action": "skip", "reason": "nothing_to_remove"})
            continue

        print(f"\n--- Group {gid}/{total} ---", file=sys.stderr)
        print(f"Detection: {', '.join(methods)}", file=sys.stderr)
        if group.get("group_has_rekordbox_reference"):
            print("Group: contains Rekordbox reference(s) (protected).", file=sys.stderr)
        print(f"Keep (recommended): {keeper}", file=sys.stderr)
        for i, f in enumerate(group.get("files", []), start=1):
            print(_format_file_line(i, f), file=sys.stderr)
        if blocked:
            print(
                f"\n{len(blocked)} path(s) are in the Rekordbox library and will not be moved or deleted.",
                file=sys.stderr,
            )
        action_verb = "Delete permanently" if permanent_delete else "Move to quarantine"
        print(f"\n{action_verb} {len(to_remove)} file(s) not kept?", file=sys.stderr)

        while True:
            try:
                raw = input(
                    f"Y = {'delete' if permanent_delete else 'move'} extras / N = skip / Q = quit [y/N/q]: "
                ).strip().lower()
            except EOFError:
                print("\nEOF; stopping.", file=sys.stderr)
                log.append({"group_id": gid, "action": "aborted", "reason": "eof"})
                return affected, log

            if raw in ("y", "yes"):
                choice = "apply"
                break
            if raw in ("", "n", "no"):
                choice = "skip"
                break
            if raw in ("q", "quit"):
                print("Quitting review.", file=sys.stderr)
                log.append({"group_id": gid, "action": "quit"})
                return affected, log
            print("Please enter Y, N, or Q.", file=sys.stderr)

        if choice == "skip":
            log.append({"group_id": gid, "action": "skipped"})
            continue

        batch_affected, moves_or_removals, batch_errors = apply_batch_removals(
            to_remove,
            group_id=gid,
            dry_run=dry_run,
            permanent_delete=permanent_delete,
            qdir=qdir,
            verbose=True,
        )
        affected.extend(batch_affected)
        for err in batch_errors:
            log.append(err)

        if dry_run:
            log_action = "dry_run"
        elif permanent_delete:
            log_action = "deleted"
        else:
            log_action = "quarantined"
        log.append(
            {
                "group_id": gid,
                "action": log_action,
                "permanent_delete": permanent_delete,
                "quarantine_dir": str(qdir),
                "items": moves_or_removals,
                "kept": str(keeper),
            }
        )

    done_msg = "Done."
    if dry_run:
        done_msg = "No files were moved or deleted (dry-run)."
    print(f"\nFinished review. {done_msg}", file=sys.stderr)
    return affected, log
