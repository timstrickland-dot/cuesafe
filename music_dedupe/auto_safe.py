from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from music_dedupe.interactive_cleanup import apply_batch_removals
from music_dedupe.removal_validation import prepare_removal_at_execution
from music_dedupe.library_consolidation import itunes_music_library_root, keeper_is_inside_itunes_music
from music_dedupe.quarantine import default_quarantine_dir
from music_dedupe.rekordbox import path_in_rekordbox
from music_dedupe.safety import UnsafeOperation


def deletion_candidate_in_safe_auto_location(path: Path) -> bool:
    """
    True if the path is not under the Apple Music library folder (music_library in config.ini),
    for example a copy in Downloads or any other folder outside the library tree.
    """
    root = itunes_music_library_root()
    try:
        path.resolve().relative_to(root.resolve())
        return False
    except ValueError:
        return True
    except OSError:
        return False


def qualifies_auto_safe(
    group: dict[str, Any],
    keeper: Path,
    to_remove: list[Path],
    rb_paths: set[str],
) -> bool:
    if not to_remove:
        return False
    ghr = group.get("group_has_rekordbox_reference")
    if ghr:
        if not keeper_is_inside_itunes_music(keeper):
            return False
        for p in to_remove:
            if path_in_rekordbox(p, rb_paths):
                return False
    for p in to_remove:
        if not deletion_candidate_in_safe_auto_location(p):
            return False
    return True


def run_auto_safe(
    groups: list[dict[str, Any]],
    *,
    rekordbox_paths: set[str],
    dry_run: bool,
    permanent_delete: bool,
    quarantine_dir: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Process groups that meet --auto-safe rules without prompting.

    Auto-safe only ever quarantines. permanent_delete=True is refused here, not just in the
    CLI, so no caller can delete files without the interactive confirmation.

    Returns (session_log_entries, remaining_groups_for_interactive).
    """
    if permanent_delete:
        raise UnsafeOperation(
            "Refusing to run auto-safe with permanent delete: auto-safe only moves files to "
            "quarantine. Use --interactive --delete to delete with confirmation."
        )
    rb = rekordbox_paths or set()
    qdir = quarantine_dir if quarantine_dir is not None else default_quarantine_dir()
    log: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []

    for idx, group in enumerate(groups, start=1):
        gid = group.get("group_id", idx)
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
            remaining.append(group)
            continue

        keeper = prep.keeper
        to_remove = prep.to_remove
        assert keeper is not None

        if not qualifies_auto_safe(group, keeper, to_remove, rb):
            remaining.append(group)
            continue

        _affected, moves_or_removals, errors = apply_batch_removals(
            to_remove,
            group_id=gid,
            dry_run=dry_run,
            permanent_delete=False,  # never delete from auto-safe
            qdir=qdir,
            verbose=False,
        )
        for err in errors:
            log.append(err)

        n = len(moves_or_removals)
        if permanent_delete:
            action_word = "deleted permanently" if not dry_run else "would delete"
        else:
            action_word = "moved" if not dry_run else "would move"
        print(
            f"Auto-cleaned group {gid} ({n} file(s) {action_word})",
            file=sys.stderr,
        )

        if dry_run:
            log_action = "auto_safe_dry_run"
        elif permanent_delete:
            log_action = "auto_safe_deleted"
        else:
            log_action = "auto_safe_quarantined"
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

    return log, remaining
