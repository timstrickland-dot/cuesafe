#!/usr/bin/env python3
"""Build CSV + summary from phase2 JSONL. Read-only; no Music calls."""
from __future__ import annotations

import csv
import json
import os
from collections import Counter
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_dedupe import config  # noqa: E402
from music_dedupe.safety import check_not_input, known_rekordbox_xmls  # noqa: E402

MEDIA_ROOT = config.media_root()
_OUT = config.output_dir()
JSONL = _OUT / "phase2_music_path_inventory.jsonl"
OUT_CSV = _OUT / "phase2_path_inventory_classified.csv"
OUT_SUM = _OUT / "phase2_path_inventory_summary.txt"
for _out in (OUT_CSV, OUT_SUM, _OUT / "phase2_path_inventory_classified.json",):
    check_not_input(_out, known_rekordbox_xmls())  # never write over a rekordbox XML
HOME = Path.home().resolve()
HOME_S = str(HOME)


def resolve_path(p: str) -> str | None:
    try:
        return str(Path(p).resolve())
    except (OSError, ValueError):
        return None


def media_resolved() -> str:
    return str(MEDIA_ROOT.resolve())


def is_under_media(rp: str) -> bool:
    if not rp:
        return False
    try:
        r = str(Path(rp).resolve())
    except OSError:
        r = rp
    mroot = media_resolved()
    return r == mroot or r.startswith(mroot + os.sep)


def bucket_for(
    raw: str, rp: str | None, exists: bool, under: bool
) -> tuple[str, str]:
    if not rp:
        return "uncertain", "unresolvable_path"
    if not exists:
        return "uncertain", "file_missing"
    if under:
        return "internal", "under_Media"
    s = str(Path(rp).resolve())
    sl = s.lower()
    if sl.startswith("/volumes/"):
        return "intentional", "external_volume"
    if s.startswith(HOME_S) or s == HOME_S:
        rel = s[len(HOME_S) :].lstrip("/")
        rll = rel.lower()
        if rll.startswith("downloads/") or rll == "downloads":
            return "accidental", "path_in_Downloads"
        if rll.startswith("desktop/") or rll == "desktop":
            return "accidental", "path_on_Desktop"
    # remaining: e.g. loose_tracks_dir, or other
    mroot = media_resolved().lower()
    if sl.startswith(mroot):
        return "internal", "under_Media"
    return "uncertain", "other_local_or_unknown"


def main() -> None:
    out = []
    for line in JSONL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        raw = row["path"]
        rp = resolve_path(raw)
        exists = bool(rp and Path(rp).exists())
        umedia = "Y" if (rp and exists and is_under_media(rp)) else "N"
        bkt, note = bucket_for(raw, rp, exists, umedia == "Y")
        out.append(
            {
                "id": row.get("id", ""),
                "name": row.get("name", ""),
                "artist": row.get("artist", ""),
                "path_raw": raw,
                "path_resolved": rp or "",
                "exists": "Y" if exists else "N",
                "under_media": umedia,
                "bucket": bkt,
                "note": note,
            }
        )

    total = len(out)
    u_count = sum(1 for o in out if o["under_media"] == "Y")
    o_count = sum(1 for o in out if o["under_media"] == "N" and o["exists"] == "Y")
    miss = sum(1 for o in out if o["exists"] == "N")

    with OUT_CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "id",
                "name",
                "artist",
                "path_raw",
                "path_resolved",
                "exists",
                "under_media",
                "bucket",
                "note",
            ],
        )
        w.writeheader()
        w.writerows(out)

    lines = [
        "PHASE 2 PATH INVENTORY (read-only)\n",
        f"  Source: Music.app via JXA (file tracks with location); NOT stale 2020 XML\n",
        f"  JSONL: {JSONL}\n",
        f"MEDIA_ROOT: {media_resolved()}\n",
        f"\nTotal file tracks (local path): {total}\n",
        f"  Under MEDIA_ROOT: {u_count}\n",
        f"  Outside MEDIA, file exists: {o_count}\n",
        f"  Missing on disk (in library): {miss}\n",
    ]
    if total:
        lines.append("Bucket (exists=Y only):\n")
        for k, c in sorted(Counter(o["bucket"] for o in out if o["exists"] == "Y").items()):
            lines.append(f"  {k}: {c}\n")
    lines.append("\nFully centralized? ")
    if o_count == 0 and miss == 0:
        lines.append("YES (all on-disk file paths under MEDIA)\n")
    else:
        lines.append(f"NO — {o_count} on-disk file(s) outside media root; {miss} path(s) broken\n")
    lines.append(f"\nClassified rows: {OUT_CSV}\n")
    s = "".join(lines)
    OUT_SUM.write_text(s, encoding="utf-8")
    print(s, end="")

    out_json = _OUT / "phase2_path_inventory_classified.json"
    out_json.write_text(
        json.dumps(
            {
                "media_root": media_resolved(),
                "source": "JXA",
                "totals": {
                    "file_tracks_with_path": total,
                    "under_media": u_count,
                    "outside_media_file_exists": o_count,
                    "missing_file": miss,
                },
                "fully_centralized": o_count == 0,
                "tracks": out,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
