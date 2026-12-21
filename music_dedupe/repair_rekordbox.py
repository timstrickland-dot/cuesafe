from __future__ import annotations

import json
import sys
from pathlib import Path

from music_dedupe.apply_rekordbox_relink import run_apply_rekordbox_relink
from music_dedupe.rekordbox_relink_export import export_rekordbox_relink_map
from music_dedupe.safety import check_not_input, check_xml_output


def run_repair_rekordbox(
    xml_path: Path,
    map_path: Path,
    out_xml: Path,
    *,
    workers: int,
    yes: bool,
    dry_run_only: bool,
    overwrite: bool = False,
) -> None:
    """
    1) Export relink map JSON. 2) Dry-run apply. 3) Optionally prompt and write rekordbox_relinked.xml.
    If dry_run_only, stop after step 2.
    """
    # Fail before the slow steps. The map is written by this flow, so it must not be the XML,
    # and the relinked XML must be neither the input XML nor the map.
    check_not_input(map_path, [xml_path])
    check_xml_output(xml_path, out_xml, overwrite=overwrite, other_inputs=[map_path])
    print("Step 1/3: Building relink map (library SHA-256 + broken TRACK entries)...", file=sys.stderr)
    payload = export_rekordbox_relink_map(xml_path, workers=workers)
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    n = len(payload["relink_map"])
    print(f"Wrote relink map ({n} suggestion(s)) to {map_path}", file=sys.stderr)
    if n == 0:
        print("No relink suggestions; nothing to apply.", file=sys.stderr)
        raise SystemExit(0)

    print("\nStep 2/3: Dry-run apply (no XML file written yet)...", file=sys.stderr)
    run_apply_rekordbox_relink(map_path, xml_path, out_xml, dry_run=True, overwrite=overwrite)

    if dry_run_only:
        print(
            "\nStopped after dry-run (--dry-run). Remove --dry-run to confirm and write the new XML, "
            "or use --yes to skip the prompt when not using --dry-run.",
            file=sys.stderr,
        )
        raise SystemExit(0)

    if not yes:
        if not sys.stdin.isatty():
            print(
                "\nNot a terminal: cannot prompt for confirmation. "
                "Re-run with --yes to write the XML without asking, or run in a real terminal.",
                file=sys.stderr,
            )
            raise SystemExit(1)
        try:
            ans = input(f"\nStep 3/3: Write updated XML to {out_xml}? [y/N]: ").strip().lower()
        except EOFError:
            print("Aborted.", file=sys.stderr)
            raise SystemExit(1) from None
        if ans not in ("y", "yes"):
            print("Aborted.", file=sys.stderr)
            raise SystemExit(0)

    print("\nApplying relink map...", file=sys.stderr)
    updated, skipped = run_apply_rekordbox_relink(
        map_path, xml_path, out_xml, dry_run=False, overwrite=overwrite
    )
    print(
        f"Done. Updated {updated} track Location(s); skipped {skipped} (target file missing on disk). "
        f"Wrote: {out_xml}",
        file=sys.stderr,
    )
