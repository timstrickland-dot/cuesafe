from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from textwrap import dedent

from music_dedupe.apply_downloads_cleanup import apply_downloads_cleanup_plan_from_file
from music_dedupe.auto_safe import run_auto_safe
from music_dedupe.interactive_cleanup import interactive_delete_groups
from music_dedupe.main import (
    build_cleanup_candidates_report,
    build_downloads_cleanup_plan,
    run_scan,
)
from music_dedupe.quarantine import default_quarantine_dir
from music_dedupe.rekordbox import (
    export_rekordbox_missing_files,
    export_rekordbox_tracks_in_downloads,
    find_rekordbox_xml,
    load_paths_strict,
)
from music_dedupe.rekordbox_library_match_export import (
    export_rekordbox_downloads_tracks_with_library_match,
)
from music_dedupe.rekordbox_relink_export import export_rekordbox_relink_map
from music_dedupe.apply_rekordbox_relink import run_apply_rekordbox_relink
from music_dedupe.repair_rekordbox import run_repair_rekordbox
from music_dedupe import __version__
from music_dedupe import config
from music_dedupe.safety import (
    check_not_input,
    check_report_path,
    check_xml_output,
    known_rekordbox_xmls,
)

_CLI_EPILOG = dedent(
    """
    Command categories:
      SAFE (read-only)     Flags named export-* only read files and write reports; they do not
                             change your library audio files or overwrite rekordbox.xml.
      MOVES AUDIO          --interactive and --auto-safe move extras to quarantine.
                             --apply-downloads-cleanup-plan is a dry run unless --apply is given.
      WRITES NEW XML       --apply-rekordbox-relink-map and --repair-rekordbox write a new XML file;
                             they never write over the input XML or an existing file (unless --overwrite).
      CAN DELETE AUDIO     --interactive --delete, after a typed confirmation and a yes per group.
                             --auto-safe --delete is not allowed.

    Every command that moves or deletes audio needs a readable rekordbox XML export,
    so files rekordbox uses are never touched. Reports go to output_dir from config.ini;
    a report path you type is never overwritten unless you pass --overwrite.

    Guided workflow:
      repair rekordbox | repair-rekordbox | --repair-rekordbox
                             Same flow: export relink map, dry-run apply, then prompt (or --yes) to write
                             rekordbox_relinked.xml. Use --dry-run to stop after the dry-run step.
      export relink-map [FILE]
                             Shorthand for --export-rekordbox-relink-map (optional JSON path; default if omitted).
    """
).strip()


class _Default:
    """Marks a report file name chosen by the program (not typed by the user)."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name


def _rewrite_argv_subcommands(argv: list[str]) -> None:
    """
    Accept optional multi-token forms before argparse runs, e.g.:
      repair rekordbox  ->  --repair-rekordbox
      export relink-map [OUT.json]  ->  --export-rekordbox-relink-map [OUT.json]
    Legacy: repair-rekordbox  ->  --repair-rekordbox
    """
    if len(argv) < 2:
        return
    if len(argv) >= 3 and argv[1] == "repair" and argv[2] == "rekordbox":
        tail = argv[3:]
        argv[1:] = ["--repair-rekordbox", *tail]
        return
    if len(argv) >= 3 and argv[1] == "export" and argv[2] == "relink-map":
        tail = argv[3:]
        new = ["--export-rekordbox-relink-map"]
        if tail and not tail[0].startswith("-"):
            new.append(tail[0])
            tail = tail[1:]
        argv[1:] = new + tail
        return
    if argv[1] == "repair-rekordbox":
        argv[1] = "--repair-rekordbox"


def main() -> None:
    _rewrite_argv_subcommands(sys.argv)

    qdir = config.quarantine_dir()
    p = argparse.ArgumentParser(
        prog="cuesafe",
        description="Find duplicate audio files (SHA-256 + Chromaprint). "
        f"With --interactive, extras are moved to {qdir} by default, "
        "or deleted permanently if --delete is passed (after a typed confirmation). "
        "Use --auto-safe to auto-process qualifying groups without prompts.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_CLI_EPILOG,
    )
    p.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    p.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Directory to scan recursively (required unless using --apply-downloads-cleanup-plan only)",
    )
    p.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output JSON path (default: duplicate_report.json in output_dir)",
    )
    p.add_argument(
        "--skip-acoustic",
        action="store_true",
        help="Skip Chromaprint / fpcalc (exact duplicates only)",
    )
    p.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Parallel workers (default: min(CPU count, 8))",
    )
    p.add_argument(
        "--interactive",
        action="store_true",
        help="After the scan, review each group and choose whether to delete extras (keep recommended).",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="With --interactive: show what would be deleted but do not remove files. "
        "Without --interactive: print how many redundant files could be removed (one keeper per group). "
        "--apply-downloads-cleanup-plan is always a dry run unless --apply is given. "
        "With --apply-rekordbox-relink-map: show Location updates without writing XML. "
        "With --repair-rekordbox: stop after export + dry-run apply (no XML written, no prompt).",
    )
    p.add_argument(
        "--cleanup-log",
        type=Path,
        default=None,
        help="Optional JSON path for the interactive session log (actions per group).",
    )
    p.add_argument(
        "--rekordbox-xml",
        type=Path,
        default=None,
        help="Path to rekordbox.xml (default: try ~/Music/rekordbox/rekordbox.xml, then ~/Library/Pioneer/rekordbox/rekordbox.xml).",
    )
    p.add_argument(
        "--no-rekordbox",
        action="store_true",
        help="Do not load Rekordbox XML (scan and reports only). Not allowed with any mode "
        "that moves or deletes audio.",
    )
    p.add_argument(
        "--delete",
        action="store_true",
        help=f"With --interactive: permanently delete extras, after typing DELETE once and a yes "
        f"per group. Default is to move them to {qdir}. Not allowed with --auto-safe.",
    )
    p.add_argument(
        "--auto-safe",
        action="store_true",
        help="Without prompting, move extras to quarantine for groups that are safe. A group is "
        "safe when every extra copy is outside the Apple Music library folder, and, if rekordbox "
        "uses any file in the group, the copy kept is inside that folder and no extra copy is "
        "one rekordbox uses. Other groups are skipped. Respects --dry-run; cannot be combined with --delete. "
        "Combine with --interactive to process the rest manually.",
    )
    p.add_argument(
        "--export-cleanup-candidates",
        nargs="?",
        type=Path,
        const=_Default("cleanup_candidates.json"),
        default=None,
        metavar="FILE",
        help="After the scan, write JSON listing files with needs_move_to_library or needs_relink "
        "(default file: cleanup_candidates.json).",
    )
    p.add_argument(
        "--export-downloads-cleanup-plan",
        nargs="?",
        type=Path,
        const=_Default("downloads_cleanup_plan.json"),
        default=None,
        metavar="FILE",
        help="After the scan, write JSON of Downloads duplicates that match a keeper under "
        "iTunes Media Music (default: downloads_cleanup_plan.json). Does not move or delete files.",
    )
    p.add_argument(
        "--apply-downloads-cleanup-plan",
        nargs="?",
        type=Path,
        const=_Default("downloads_cleanup_plan.json"),
        default=None,
        metavar="FILE",
        help=f"Read plan JSON (default: downloads_cleanup_plan.json in output_dir) and show which "
        f"Downloads copies with safe_to_remove true would move to {qdir}. Dry run unless --apply "
        "is given. Requires a readable rekordbox XML. Does not run a scan.",
    )
    p.add_argument(
        "--export-rekordbox-downloads-tracks",
        nargs="?",
        type=Path,
        const=_Default("rekordbox_download_tracks.json"),
        default=None,
        metavar="FILE",
        help="Export TRACK entries from rekordbox.xml whose normalized path is under ~/Downloads "
        "(default file: rekordbox_download_tracks.json). Read-only.",
    )
    p.add_argument(
        "--export-rekordbox-downloads-tracks-with-library-match",
        nargs="?",
        type=Path,
        const=_Default("rekordbox_download_tracks_with_library_match.json"),
        default=None,
        metavar="FILE",
        help="Like --export-rekordbox-downloads-tracks but only entries whose SHA-256 matches a "
        "file under iTunes Media Music (default: rekordbox_download_tracks_with_library_match.json). "
        "Read-only.",
    )
    p.add_argument(
        "--export-rekordbox-missing-files",
        nargs="?",
        type=Path,
        const=_Default("rekordbox_missing_files.json"),
        default=None,
        metavar="FILE",
        help="Export TRACK entries whose normalized path does not exist on disk "
        "(default: rekordbox_missing_files.json). Read-only.",
    )
    p.add_argument(
        "--export-rekordbox-relink-map",
        nargs="?",
        type=Path,
        const=_Default("rekordbox_relink_map.json"),
        default=None,
        metavar="FILE",
        help="Suggest new paths for missing Rekordbox tracks using hash / filename / metadata "
        "(default: rekordbox_relink_map.json). Read-only; does not change rekordbox.xml. "
        "Equivalent: cuesafe export relink-map",
    )
    p.add_argument(
        "--apply-rekordbox-relink-map",
        nargs="?",
        type=Path,
        const=_Default("rekordbox_relink_map.json"),
        default=None,
        dest="apply_rekordbox_relink_map_file",
        metavar="MAP_FILE",
        help="Apply relink_map JSON to a copy of rekordbox.xml (default map: rekordbox_relink_map.json). "
        "Writes --relinked-xml-output (default: rekordbox_relinked.xml); never overwrites the source XML.",
    )
    p.add_argument(
        "--relinked-xml-output",
        type=Path,
        default=None,
        help="Output path for --apply-rekordbox-relink-map / --repair-rekordbox (default: "
        "rekordbox_relinked.xml in output_dir). Never the input XML; an existing file is only "
        "replaced with --overwrite.",
    )
    p.add_argument(
        "--repair-rekordbox",
        action="store_true",
        help="Guided workflow: export relink map, dry-run apply, then prompt (or --yes) to write "
        "the relinked XML. Writes the relink map to rekordbox_relink_map.json in output_dir. "
        "Equivalent: cuesafe repair rekordbox (or repair-rekordbox).",
    )
    p.add_argument(
        "--yes",
        action="store_true",
        help="With --repair-rekordbox: write rekordbox_relinked.xml without confirmation after the dry-run.",
    )
    p.add_argument(
        "--apply",
        action="store_true",
        help="With --apply-downloads-cleanup-plan: actually move the files (otherwise a dry run).",
    )
    p.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow replacing an existing file at an output path you typed, or an existing "
        "relinked XML. The input rekordbox XML is never overwritten.",
    )
    args = p.parse_args()
    if args.yes and not args.repair_rekordbox:
        p.error("--yes is only valid with --repair-rekordbox")
    if args.auto_safe and args.delete:
        p.error("--auto-safe cannot be combined with --delete; use --interactive --delete instead")
    if args.apply and args.apply_downloads_cleanup_plan is None:
        p.error("--apply is only valid with --apply-downloads-cleanup-plan")
    if args.apply and args.dry_run:
        p.error("--apply and --dry-run cannot be combined")
    moves_audio = args.interactive or args.auto_safe or args.apply_downloads_cleanup_plan is not None
    if moves_audio and args.no_rekordbox:
        p.error(
            "--no-rekordbox is not allowed with --interactive, --auto-safe or "
            "--apply-downloads-cleanup-plan: files rekordbox uses must be protected"
        )

    def _input_files() -> list[Path]:
        """Every file this run reads: all candidate rekordbox XMLs, plus a relink map or
        cleanup plan given as input. No output may resolve to any of them."""
        inputs = list(known_rekordbox_xmls(args.rekordbox_xml))
        if args.apply_rekordbox_relink_map_file is not None:
            inputs.append(_input_file(args.apply_rekordbox_relink_map_file, "rekordbox_relink_map.json"))
        if args.apply_downloads_cleanup_plan is not None:
            inputs.append(_input_file(args.apply_downloads_cleanup_plan, "downloads_cleanup_plan.json"))
        return inputs

    def _report(value: object, default_name: str) -> Path:
        """Report path: program defaults go to output_dir; typed paths are never overwritten;
        no report may land on an input file, even with --overwrite."""
        if value is None or isinstance(value, _Default):
            name = value.name if isinstance(value, _Default) else default_name
            path = config.output_dir() / name
            check_report_path(path, explicit=False, overwrite=True, inputs=_input_files())
            return path
        path = Path(value).expanduser()
        check_report_path(path, explicit=True, overwrite=args.overwrite, inputs=_input_files())
        return path

    def _input_file(value: object, default_name: str) -> Path:
        """Input file the program reads: defaults are looked up in output_dir."""
        if value is None or isinstance(value, _Default):
            name = value.name if isinstance(value, _Default) else default_name
            return config.output_dir() / name
        return Path(value).expanduser()
    workers = args.workers
    if workers <= 0:
        import os

        workers = min(os.cpu_count() or 4, 8)

    def _other_mode_besides_repair() -> bool:
        return (
            args.export_rekordbox_missing_files is not None
            or args.export_rekordbox_relink_map is not None
            or args.export_rekordbox_downloads_tracks is not None
            or args.export_rekordbox_downloads_tracks_with_library_match is not None
            or args.apply_rekordbox_relink_map_file is not None
            or args.apply_downloads_cleanup_plan is not None
            or args.export_cleanup_candidates is not None
            or args.export_downloads_cleanup_plan is not None
            or args.interactive
            or args.auto_safe
        )

    if args.repair_rekordbox:
        if _other_mode_besides_repair():
            p.error("--repair-rekordbox cannot be combined with other export/apply/scan modes")
        if args.no_rekordbox:
            p.error("--repair-rekordbox requires Rekordbox XML (omit --no-rekordbox)")
        if args.root is not None:
            print("Note: --root is ignored when using --repair-rekordbox.", file=sys.stderr)
        xml_in = find_rekordbox_xml(args.rekordbox_xml)
        if xml_in is None:
            print(
                "Rekordbox XML not found (use --rekordbox-xml or default locations).",
                file=sys.stderr,
            )
            sys.exit(1)
        out_xml = _input_file(args.relinked_xml_output, "rekordbox_relinked.xml").resolve()
        check_xml_output(xml_in, out_xml, overwrite=args.overwrite, other_inputs=_input_files())
        map_path = (config.output_dir() / "rekordbox_relink_map.json").resolve()
        check_not_input(map_path, _input_files())
        run_repair_rekordbox(
            xml_in,
            map_path,
            out_xml,
            workers=workers,
            yes=args.yes,
            dry_run_only=args.dry_run,
            overwrite=args.overwrite,
        )
        raise SystemExit(0)

    def _standalone_rekordbox_export_conflicts(which: str) -> None:
        if args.apply_downloads_cleanup_plan is not None:
            p.error(f"cannot combine {which} with --apply-downloads-cleanup-plan")
        if args.apply_rekordbox_relink_map_file is not None:
            p.error(f"cannot combine {which} with --apply-rekordbox-relink-map")
        if args.repair_rekordbox:
            p.error(f"cannot combine {which} with --repair-rekordbox")
        if args.interactive or args.auto_safe:
            p.error(f"cannot combine {which} with --interactive or --auto-safe")
        if args.export_cleanup_candidates is not None or args.export_downloads_cleanup_plan is not None:
            p.error(f"cannot combine {which} with other export flags; run separately")
        if args.no_rekordbox:
            p.error(f"{which} requires Rekordbox XML (omit --no-rekordbox)")

    if args.export_rekordbox_missing_files is not None:
        if args.export_rekordbox_downloads_tracks is not None:
            p.error(
                "cannot combine --export-rekordbox-missing-files with --export-rekordbox-downloads-tracks"
            )
        if args.export_rekordbox_downloads_tracks_with_library_match is not None:
            p.error(
                "cannot combine --export-rekordbox-missing-files with "
                "--export-rekordbox-downloads-tracks-with-library-match"
            )
        if args.export_rekordbox_relink_map is not None:
            p.error(
                "cannot combine --export-rekordbox-missing-files with --export-rekordbox-relink-map"
            )
        _standalone_rekordbox_export_conflicts("--export-rekordbox-missing-files")
        if args.root is not None:
            print(
                "Note: --root is ignored when using --export-rekordbox-missing-files.",
                file=sys.stderr,
            )
        xml = find_rekordbox_xml(args.rekordbox_xml)
        if xml is None:
            print(
                "Rekordbox XML not found (use --rekordbox-xml or default locations).",
                file=sys.stderr,
            )
            sys.exit(1)
        out_path = _report(args.export_rekordbox_missing_files, "").resolve()
        payload = export_rekordbox_missing_files(xml)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        n = len(payload["rekordbox_missing_files"])
        print(f"Wrote {n} missing file(s) to {out_path}", file=sys.stderr)
        raise SystemExit(0)

    if args.export_rekordbox_relink_map is not None:
        if args.export_rekordbox_downloads_tracks is not None:
            p.error(
                "cannot combine --export-rekordbox-relink-map with --export-rekordbox-downloads-tracks"
            )
        if args.export_rekordbox_downloads_tracks_with_library_match is not None:
            p.error(
                "cannot combine --export-rekordbox-relink-map with "
                "--export-rekordbox-downloads-tracks-with-library-match"
            )
        _standalone_rekordbox_export_conflicts("--export-rekordbox-relink-map")
        if args.root is not None:
            print(
                "Note: --root is ignored when using --export-rekordbox-relink-map.",
                file=sys.stderr,
            )
        xml = find_rekordbox_xml(args.rekordbox_xml)
        if xml is None:
            print(
                "Rekordbox XML not found (use --rekordbox-xml or default locations).",
                file=sys.stderr,
            )
            sys.exit(1)
        out_path = _report(args.export_rekordbox_relink_map, "").resolve()
        print("Building relink map (library index + broken TRACK entries)...", file=sys.stderr)
        payload = export_rekordbox_relink_map(xml, workers=workers)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        n = len(payload["relink_map"])
        print(f"Wrote {n} relink suggestion(s) to {out_path}", file=sys.stderr)
        raise SystemExit(0)

    if args.export_rekordbox_downloads_tracks_with_library_match is not None:
        if args.apply_rekordbox_relink_map_file is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks-with-library-match "
                "with --apply-rekordbox-relink-map"
            )
        if args.export_rekordbox_relink_map is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks-with-library-match "
                "with --export-rekordbox-relink-map"
            )
        if args.export_rekordbox_downloads_tracks is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks-with-library-match "
                "with --export-rekordbox-downloads-tracks"
            )
        if args.apply_downloads_cleanup_plan is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks-with-library-match "
                "with --apply-downloads-cleanup-plan"
            )
        if args.interactive or args.auto_safe:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks-with-library-match "
                "with --interactive or --auto-safe"
            )
        if args.export_cleanup_candidates is not None or args.export_downloads_cleanup_plan is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks-with-library-match "
                "with other export flags; run separately"
            )
        if args.no_rekordbox:
            p.error(
                "--export-rekordbox-downloads-tracks-with-library-match requires Rekordbox XML "
                "(omit --no-rekordbox)"
            )
        if args.root is not None:
            print(
                "Note: --root is ignored when using --export-rekordbox-downloads-tracks-with-library-match.",
                file=sys.stderr,
            )
        xml = find_rekordbox_xml(args.rekordbox_xml)
        if xml is None:
            print(
                "Rekordbox XML not found (use --rekordbox-xml or default locations).",
                file=sys.stderr,
            )
            sys.exit(1)
        out_path = _report(args.export_rekordbox_downloads_tracks_with_library_match, "").resolve()
        print("Indexing iTunes Media Music (SHA-256)...", file=sys.stderr)
        payload = export_rekordbox_downloads_tracks_with_library_match(
            xml,
            workers=workers,
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        n = len(payload["rekordbox_download_tracks_with_library_match"])
        print(
            f"Wrote {n} Rekordbox track(s) in Downloads with a library SHA-256 match to {out_path}",
            file=sys.stderr,
        )
        raise SystemExit(0)

    if args.export_rekordbox_downloads_tracks is not None:
        if args.apply_rekordbox_relink_map_file is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks with --apply-rekordbox-relink-map"
            )
        if args.export_rekordbox_relink_map is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks with --export-rekordbox-relink-map"
            )
        if args.apply_downloads_cleanup_plan is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks with --apply-downloads-cleanup-plan"
            )
        if args.interactive or args.auto_safe:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks with --interactive or --auto-safe"
            )
        if args.export_cleanup_candidates is not None or args.export_downloads_cleanup_plan is not None:
            p.error(
                "cannot combine --export-rekordbox-downloads-tracks with other export flags; run separately"
            )
        if args.no_rekordbox:
            p.error("--export-rekordbox-downloads-tracks requires Rekordbox XML (omit --no-rekordbox)")
        if args.root is not None:
            print(
                "Note: --root is ignored when using --export-rekordbox-downloads-tracks.",
                file=sys.stderr,
            )
        xml = find_rekordbox_xml(args.rekordbox_xml)
        if xml is None:
            print(
                "Rekordbox XML not found (use --rekordbox-xml or default locations).",
                file=sys.stderr,
            )
            sys.exit(1)
        out_path = _report(args.export_rekordbox_downloads_tracks, "").resolve()
        payload = export_rekordbox_tracks_in_downloads(xml)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        n = len(payload["rekordbox_download_tracks"])
        print(f"Wrote {n} Rekordbox track(s) in Downloads to {out_path}", file=sys.stderr)
        raise SystemExit(0)

    if args.apply_rekordbox_relink_map_file is not None:
        if args.apply_downloads_cleanup_plan is not None:
            p.error(
                "cannot combine --apply-rekordbox-relink-map with --apply-downloads-cleanup-plan"
            )
        if args.export_rekordbox_missing_files is not None:
            p.error(
                "cannot combine --apply-rekordbox-relink-map with --export-rekordbox-missing-files"
            )
        if args.export_rekordbox_relink_map is not None:
            p.error(
                "cannot combine --apply-rekordbox-relink-map with --export-rekordbox-relink-map"
            )
        if args.export_rekordbox_downloads_tracks is not None:
            p.error(
                "cannot combine --apply-rekordbox-relink-map with --export-rekordbox-downloads-tracks"
            )
        if args.export_rekordbox_downloads_tracks_with_library_match is not None:
            p.error(
                "cannot combine --apply-rekordbox-relink-map with "
                "--export-rekordbox-downloads-tracks-with-library-match"
            )
        if args.interactive or args.auto_safe:
            p.error(
                "cannot combine --apply-rekordbox-relink-map with --interactive or --auto-safe"
            )
        if args.export_cleanup_candidates is not None or args.export_downloads_cleanup_plan is not None:
            p.error(
                "cannot combine --apply-rekordbox-relink-map with scan export flags; run separately"
            )
        if args.root is not None:
            print(
                "Note: --root is ignored when using --apply-rekordbox-relink-map.",
                file=sys.stderr,
            )
        xml_in = find_rekordbox_xml(args.rekordbox_xml)
        if xml_in is None:
            print(
                "Rekordbox XML not found (use --rekordbox-xml or default locations).",
                file=sys.stderr,
            )
            sys.exit(1)
        map_path = _input_file(args.apply_rekordbox_relink_map_file, "rekordbox_relink_map.json").resolve()
        if not map_path.is_file():
            print(
                f"Relink map not found: {map_path}\n"
                "Create it first, for example:\n"
                "  python3 -m music_dedupe --export-rekordbox-relink-map\n"
                "If you installed the console script:\n"
                "  cuesafe --export-rekordbox-relink-map",
                file=sys.stderr,
            )
            sys.exit(1)
        out_xml = _input_file(args.relinked_xml_output, "rekordbox_relinked.xml").resolve()
        check_xml_output(xml_in, out_xml, overwrite=args.overwrite, other_inputs=_input_files())

        updated, skipped = run_apply_rekordbox_relink(
            map_path,
            xml_in,
            out_xml,
            dry_run=args.dry_run,
            overwrite=args.overwrite,
        )
        mode = "Dry-run: " if args.dry_run else ""
        print(
            f"{mode}Updated {updated} track Location(s); skipped {skipped} (target file missing on disk).",
            file=sys.stderr,
        )
        if not args.dry_run and updated > 0:
            print(f"Wrote {out_xml}", file=sys.stderr)
        raise SystemExit(0)

    if args.apply_downloads_cleanup_plan is not None:
        if args.apply_rekordbox_relink_map_file is not None:
            p.error(
                "cannot combine --apply-downloads-cleanup-plan with --apply-rekordbox-relink-map"
            )
        if args.root is not None:
            print(
                "Note: --root is ignored when using --apply-downloads-cleanup-plan.",
                file=sys.stderr,
            )
        if args.interactive or args.auto_safe:
            p.error("cannot combine --apply-downloads-cleanup-plan with --interactive or --auto-safe")
        if args.export_cleanup_candidates is not None or args.export_downloads_cleanup_plan is not None:
            p.error(
                "cannot combine --apply-downloads-cleanup-plan with export flags; run apply separately"
            )
        rb_paths, rb_xml = load_paths_strict(args.rekordbox_xml)
        print(f"Rekordbox: {len(rb_paths)} track path(s) from {rb_xml}", file=sys.stderr)
        if not args.apply:
            print("Dry run: no files will be moved. Pass --apply to move them.", file=sys.stderr)

        plan_path = _input_file(args.apply_downloads_cleanup_plan, "downloads_cleanup_plan.json").resolve()
        code = apply_downloads_cleanup_plan_from_file(
            plan_path,
            rekordbox_paths=rb_paths,
            dry_run=not args.apply,
        )
        raise SystemExit(code)

    if args.root is None:
        p.error("the following arguments are required: --root")

    if not args.root.is_dir():
        print(f"Not a directory: {args.root}", file=sys.stderr)
        sys.exit(1)

    rb_paths: set[str] = set()
    if moves_audio:
        # Fail closed: no readable rekordbox XML, no moves or deletes.
        rb_paths, rb_xml = load_paths_strict(args.rekordbox_xml)
        print(f"Rekordbox: {len(rb_paths)} track path(s) from {rb_xml}", file=sys.stderr)
    elif not args.no_rekordbox:
        xml_found = find_rekordbox_xml(args.rekordbox_xml)
        if xml_found is not None:
            from music_dedupe.rekordbox import parse_rekordbox_tracks

            rb_paths = parse_rekordbox_tracks(xml_found)
            print(f"Rekordbox: {len(rb_paths)} track path(s) from {xml_found}", file=sys.stderr)
        elif args.rekordbox_xml is not None:
            print(
                f"Warning: Rekordbox XML not found at {args.rekordbox_xml}",
                file=sys.stderr,
            )

    # Resolve every output path before the scan, so a refusal costs nothing.
    output_json = _report(args.output, "duplicate_report.json")
    out_cc = (
        _report(args.export_cleanup_candidates, "")
        if args.export_cleanup_candidates is not None
        else None
    )
    out_dcp = (
        _report(args.export_downloads_cleanup_plan, "")
        if args.export_downloads_cleanup_plan is not None
        else None
    )
    cleanup_log = (
        _report(args.cleanup_log, "") if args.cleanup_log is not None else None
    )

    groups = run_scan(
        root=args.root,
        output_json=output_json,
        skip_acoustic=args.skip_acoustic,
        workers=workers,
        rekordbox_paths=rb_paths,
    )
    print(f"Wrote {len(groups)} duplicate group(s) to {output_json}", file=sys.stderr)

    if out_cc is not None:
        candidates = build_cleanup_candidates_report(groups)
        out_cc.parent.mkdir(parents=True, exist_ok=True)
        out_cc.write_text(
            json.dumps(candidates, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(
            f"Wrote {len(candidates)} cleanup candidate row(s) to {out_cc}",
            file=sys.stderr,
        )

    if out_dcp is not None:
        plan = build_downloads_cleanup_plan(groups, rb_paths)
        out_dcp.parent.mkdir(parents=True, exist_ok=True)
        out_dcp.write_text(
            json.dumps(plan, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        n = len(plan.get("downloads_cleanup", []))
        print(f"Wrote downloads cleanup plan ({n} row(s)) to {out_dcp}", file=sys.stderr)

    if args.dry_run and not args.interactive and not args.auto_safe:
        redundant = sum(max(0, len(g.get("files", [])) - 1) for g in groups)
        print(
            f"Dry-run summary: {len(groups)} group(s); up to {redundant} file(s) could be removed "
            f"(keeping one per group). Run with --interactive --dry-run to review each group.",
            file=sys.stderr,
        )

    session: list = []
    groups_after_auto = groups
    if args.auto_safe:
        auto_log, groups_after_auto = run_auto_safe(
            groups,
            rekordbox_paths=rb_paths,
            dry_run=args.dry_run,
            permanent_delete=False,
        )
        session.extend(auto_log)

    if args.interactive:
        _, inter_log = interactive_delete_groups(
            groups_after_auto,
            dry_run=args.dry_run,
            rekordbox_paths=rb_paths,
            permanent_delete=args.delete,
        )
        session.extend(inter_log)

    if cleanup_log is not None and (args.auto_safe or args.interactive):
        cleanup_log.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "dry_run": args.dry_run,
            "permanent_delete": args.delete,
            "auto_safe": args.auto_safe,
            "quarantine_dir": str(default_quarantine_dir()),
            "output_report": str(output_json),
            "root": str(args.root.resolve()),
            "actions": session,
        }
        cleanup_log.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote cleanup session log to {cleanup_log}", file=sys.stderr)


if __name__ == "__main__":
    main()
