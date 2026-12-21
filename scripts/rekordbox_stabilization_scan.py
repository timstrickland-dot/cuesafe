#!/usr/bin/env python3
"""
Read-only Rekordbox stabilization scan.

Produces (in output_dir from config.ini):
  rekordbox_tracks_cohort_relink.csv  — broken loose_tracks_dir paths -> candidates
  rekordbox_stabilization_summary.txt

Does NOT modify rekordbox.xml, Music, or move/delete files.

Usage:
  python3 scripts/rekordbox_stabilization_scan.py
  python3 scripts/rekordbox_stabilization_scan.py --rekordbox-xml /path/to/rekordbox.xml
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_dedupe import config  # noqa: E402
from music_dedupe.safety import check_not_input, known_rekordbox_xmls  # noqa: E402

PROJECT = config.output_dir()
DEFAULT_RB = config.rekordbox_xml()
ITUNES = config.media_root().resolve()
TRACKS = config.loose_tracks_dir().resolve()

OUT_TRACKS = PROJECT / "rekordbox_tracks_cohort_relink.csv"
OUT_SUM = PROJECT / "rekordbox_stabilization_summary.txt"

# Folders to leave out of the scan (set skip_prefixes under [scan] in config.ini)
OUT_OF_SCOPE_PREFIXES = tuple(config.get_list("skip_prefixes"))


def loc_to_path(location: str) -> Path | None:
    if not location or not location.startswith("file://"):
        return None
    p = unquote(urlparse(location).path or "")
    if p.startswith("//localhost"):
        p = p[len("//localhost") :]
    try:
        return Path(p).resolve() if p else None
    except OSError:
        return None


def path_exists(p: Path | None) -> bool:
    return bool(p and p.is_file())


def build_basename_index(root: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not root.is_dir():
        return out
    for dirpath, _, files in os.walk(root):
        for fn in files:
            out.setdefault(fn.lower(), []).append(str(Path(dirpath) / fn))
    return out


def load_collection(rb_xml: Path) -> list[dict]:
    root = ET.parse(rb_xml).getroot()
    col = root.find("COLLECTION")
    if col is None:
        return []
    rows = []
    for t in col.findall("TRACK"):
        tid = t.get("TrackID") or ""
        loc = t.get("Location") or ""
        p = loc_to_path(loc)
        rows.append(
            {
                "track_id": tid,
                "artist": t.get("Artist") or "",
                "name": t.get("Name") or "",
                "location": loc,
                "path": str(p) if p else "",
                "exists": path_exists(p),
            }
        )
    return rows


def tracks_cohort_scan(collection: list[dict], itunes_index: dict[str, list[str]]) -> list[dict]:
    out = []
    for c in collection:
        ps = c["path"]
        if not ps.startswith(str(TRACKS)):
            continue
        if any(ps.startswith(p) for p in OUT_OF_SCOPE_PREFIXES):
            continue

        if "/tracks/iTunes/iTunes Media" in ps or ps.startswith(str(TRACKS / "iTunes")):
            cohort = "tracks_nested_itunes"
        else:
            cohort = "tracks_direct"

        exists = c["exists"]
        bn = Path(ps).name.lower() if ps else ""
        candidates = itunes_index.get(bn, []) if bn else []
        suggested = ""
        if not exists and candidates:
            # prefer path under real ITUNES not under tracks/
            real = [p for p in candidates if str(ITUNES) in p and "/tracks/" not in p]
            suggested = real[0] if real else candidates[0]

        if exists:
            action = "none"
        elif suggested:
            action = "relink_candidate"
        else:
            action = "manual_review"

        out.append(
            {
                "track_id": c["track_id"],
                "artist": c["artist"],
                "name": c["name"],
                "cohort": cohort,
                "current_path": ps,
                "current_exists": "Y" if exists else "N",
                "suggested_relink_path": suggested,
                "suggested_exists": "Y" if suggested and Path(suggested).is_file() else "N",
                "rekordbox_action": action,
            }
        )
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Read-only Rekordbox stabilization scan")
    ap.add_argument("--rekordbox-xml", type=Path, default=DEFAULT_RB)
    args = ap.parse_args()
    rb = args.rekordbox_xml.expanduser().resolve()
    prop_path = PROJECT / "rekordbox_stabilization_relink_proposal.json"
    for out in (OUT_TRACKS, OUT_SUM, prop_path):
        check_not_input(out, [rb, *known_rekordbox_xmls()])
    if not rb.is_file():
        raise SystemExit(f"rekordbox.xml not found: {rb}")

    print(f"Reading {rb} ...")
    collection = load_collection(rb)
    print(f"  collection tracks: {len(collection)}")
    print("Indexing iTunes Media basenames ...")
    itunes_index = build_basename_index(ITUNES)

    tracks_out = tracks_cohort_scan(collection, itunes_index)

    if tracks_out:
        with OUT_TRACKS.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(tracks_out[0].keys()))
            w.writeheader()
            w.writerows(tracks_out)

    # Summary stats
    nested = [r for r in tracks_out if r["cohort"] == "tracks_nested_itunes"]
    direct = [r for r in tracks_out if r["cohort"] == "tracks_direct"]
    relink_cand = [r for r in tracks_out if r["rekordbox_action"] == "relink_candidate"]

    lines = [
        "Rekordbox stabilization scan (read-only)\n",
        f"  rekordbox.xml: {rb}\n",
        f"  collection size: {len(collection)}\n\n",
    ]

    lines.append("tracks/ cohort (excludes skip_prefixes)\n")
    lines.append(f"  nested tracks/iTunes/iTunes Media entries: {len(nested)}\n")
    lines.append(f"    relink candidates (missing + basename in iTunes): "
                 f"{sum(1 for r in nested if r['rekordbox_action']=='relink_candidate')}\n")
    lines.append(f"  direct under tracks/ (genre tree): {len(direct)}\n")
    lines.append(f"    relink candidates: {sum(1 for r in direct if r['rekordbox_action']=='relink_candidate')}\n")
    lines.append(f"  total relink_candidate rows: {len(relink_cand)}\n")
    lines.append(f"  CSV: {OUT_TRACKS}\n\n")

    lines.append(
        "Next step (operator confirms): build rekordbox relink JSON from broken_track_ids\n"
        "  + suggested paths; dry-run apply to NEW xml (never overwrite source).\n"
    )

    # Proposal JSON for tracks cohort relink candidates only (read-only artifact)
    proposal = {
        "source": "rekordbox_stabilization_scan.py",
        "rekordbox_xml": str(rb),
        "note": "DRY RUN ONLY until operator approves apply to a new XML output path",
        "relink_map": [
            {
                "track_id": r["track_id"],
                "old_path": r["current_path"],
                "new_path": r["suggested_relink_path"],
                "match_type": "basename_itunes_media",
            }
            for r in relink_cand
            if r.get("suggested_relink_path")
        ],
    }
    prop_path.write_text(json.dumps(proposal, indent=2) + "\n", encoding="utf-8")
    lines.append(f"\nProposed relink map ({len(proposal['relink_map'])} track_ids): {prop_path}\n")

    OUT_SUM.write_text("".join(lines), encoding="utf-8")
    print("".join(lines))


if __name__ == "__main__":
    main()
