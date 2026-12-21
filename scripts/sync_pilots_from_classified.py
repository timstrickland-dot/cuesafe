"""
Rebuild phase2_path_inventory_pilots.csv from the refreshed
phase2_path_inventory_classified.csv, carrying over any batch/notes
annotations from the old pilots file.

Join key: path_raw (IDs drift between snapshots; path is stable).

Reads and writes in output_dir from config.ini.
Output: phase2_path_inventory_pilots.csv (overwritten in place).
Old file, if any, backed up to phase2_path_inventory_pilots.csv.bak before write.
"""

import csv
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_dedupe import config  # noqa: E402
from music_dedupe.safety import check_not_input, known_rekordbox_xmls  # noqa: E402

PROJECT = config.output_dir()
CLASSIFIED = PROJECT / "phase2_path_inventory_classified.csv"
PILOTS = PROJECT / "phase2_path_inventory_pilots.csv"
BACKUP = PROJECT / "phase2_path_inventory_pilots.csv.bak"
for _out in (PILOTS, BACKUP,):
    check_not_input(_out, known_rekordbox_xmls())  # never write over a rekordbox XML

# Load old pilots annotations (path_raw -> {batch, notes})
old_annotations: dict[str, dict] = {}
if PILOTS.exists():
    with open(PILOTS, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            batch = row.get("batch", "").strip()
            notes = row.get("notes", "").strip()
            if batch or notes:
                old_annotations[row["path_raw"]] = {"batch": batch, "notes": notes}

print(f"Loaded {len(old_annotations)} annotated rows from old pilots file.")

# Read new classified rows
with open(CLASSIFIED, newline="", encoding="utf-8") as f:
    classified_rows = list(csv.DictReader(f))

print(f"Classified rows (new snapshot): {len(classified_rows)}")

# Build output rows: classified columns + batch + notes
fieldnames = list(classified_rows[0].keys()) + ["batch", "notes"]

carried = 0
output_rows = []
for row in classified_rows:
    annotation = old_annotations.get(row["path_raw"], {})
    row["batch"] = annotation.get("batch", "")
    row["notes"] = annotation.get("notes", "")
    if annotation:
        carried += 1
    output_rows.append(row)

print(f"Annotations carried over: {carried} / {len(old_annotations)} "
      f"({'matched' if carried == len(old_annotations) else 'SOME UNMATCHED — see below'})")

unmatched = set(old_annotations) - {r["path_raw"] for r in classified_rows}
if unmatched:
    print(f"\nWARNING: {len(unmatched)} annotated path(s) from old pilots not found in new classified:")
    for p in sorted(unmatched):
        print(f"  {p}")
    print("These tracks may have been removed from Music or their path changed.")
    print("Review manually before proceeding to baseline audit.\n")

# Backup then write
if PILOTS.exists():
    shutil.copy2(PILOTS, BACKUP)
    print(f"Backup written: {BACKUP}")

with open(PILOTS, "w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(output_rows)

print(f"pilots.csv updated: {len(output_rows)} rows -> {PILOTS}")
print("\nNext steps:")
print("  python3 scripts/outside_media_full_basename_audit.py")
print("  python3 scripts/build_phase3_batch_plan.py")
