from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

from music_dedupe.safety import check_xml_output


def load_relink_map_by_track_id(map_path: Path) -> dict[str, str]:
    """Build track_id -> new_path from rekordbox_relink_map.json."""
    raw = map_path.read_text(encoding="utf-8")
    data = json.loads(raw)
    out: dict[str, str] = {}
    for row in data.get("relink_map", []):
        tid = str(row.get("track_id", "")).strip()
        np = row.get("new_path")
        if tid and np:
            out[tid] = str(np)
    return out


def fs_path_to_rekordbox_location(fs_path: str) -> str:
    """Rekordbox-style file URL (matches common file://localhost/... exports)."""
    p = os.path.realpath(os.path.expanduser(fs_path))
    return "file://localhost" + quote(p, safe="/")


def run_apply_rekordbox_relink(
    map_path: Path,
    xml_input_path: Path,
    xml_output_path: Path,
    *,
    dry_run: bool,
    overwrite: bool = False,
) -> tuple[int, int]:
    """
    Apply relink map to a copy of the XML. Never modifies xml_input_path: refuses when the
    output is the same file (relative paths and symlinks included), and refuses to replace
    any existing output file unless overwrite is True.
    Returns (updated_count, skipped_missing_target_count).
    """
    check_xml_output(xml_input_path, xml_output_path, overwrite=overwrite, other_inputs=[map_path])
    id_to_path = load_relink_map_by_track_id(map_path)
    if not id_to_path:
        print("Relink map is empty; nothing to do.", file=sys.stderr)
        return 0, 0

    try:
        tree = ET.parse(xml_input_path)
    except (ET.ParseError, OSError) as e:
        print(f"Cannot read Rekordbox XML {xml_input_path}: {e}", file=sys.stderr)
        raise SystemExit(1) from e

    root = tree.getroot()
    updated = 0
    skipped_missing = 0

    for el in root.iter("TRACK"):
        tid = str(el.attrib.get("TrackID") or el.attrib.get("TrackId") or "").strip()
        if tid not in id_to_path:
            continue
        new_path = id_to_path[tid]
        if not os.path.exists(new_path):
            skipped_missing += 1
            if dry_run:
                print(
                    f"Skip TrackID={tid}: target file not found: {new_path}",
                    file=sys.stderr,
                )
            continue

        loc_url = fs_path_to_rekordbox_location(new_path)
        old_loc = el.attrib.get("Location") or el.attrib.get("location") or ""

        if dry_run:
            print(
                f"[dry-run] TrackID={tid}\n  Location: {old_loc!r}\n  -> {loc_url!r}",
                file=sys.stderr,
            )
            updated += 1
        else:
            el.set("Location", loc_url)
            updated += 1

    if not dry_run:
        xml_output_path.parent.mkdir(parents=True, exist_ok=True)
        tree.write(xml_output_path, encoding="UTF-8", xml_declaration=True)

    return updated, skipped_missing
