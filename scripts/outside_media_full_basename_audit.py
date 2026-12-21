#!/usr/bin/env python3
"""
Read-only: classify ALL pilots CSV rows with under_media=N, exists=Y (outside SSoT).

- One Music JXA full-library pass keyed by basename set (no Phase2 id for Music lookup).
- One Python walk of iTunes Media building basename -> paths (batch disk index).
- Output JSON + CSV + summary txt.

Does not modify Music, files, or Rekordbox.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_dedupe import config  # noqa: E402
from music_dedupe.safety import check_not_input, known_rekordbox_xmls  # noqa: E402

PROJECT = config.output_dir()
PILOTS = PROJECT / "phase2_path_inventory_pilots.csv"
MEDIA = config.media_root().resolve()
MEDIA_S = str(MEDIA) + os.sep
TRACKS = str(config.loose_tracks_dir().resolve()) + "/"
OUT_JSON = PROJECT / "outside_media_basename_audit.json"
OUT_CSV = PROJECT / "outside_media_basename_audit.csv"
OUT_TXT = PROJECT / "outside_media_basename_audit_summary.txt"
for _out in (OUT_JSON, OUT_CSV, OUT_TXT,):
    check_not_input(_out, known_rekordbox_xmls())  # never write over a rekordbox XML

AUDIO_EXT = {".mp3", ".m4a", ".aiff", ".aif", ".wav", ".flac", ".m4p", ".aac"}


def load_outside_rows() -> list[dict]:
    rows = []
    with PILOTS.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("under_media") != "N" or row.get("exists") != "Y":
                continue
            pr = (row.get("path_resolved") or row.get("path_raw") or "").strip()
            if not pr:
                continue
            rows.append(row)
    return rows


def build_managed_index() -> dict[str, list[str]]:
    """Single walk of iTunes Media: basename -> list of full paths."""
    out: dict[str, list[str]] = {}
    if not MEDIA.is_dir():
        return out
    for root, _dirs, files in os.walk(MEDIA):
        for fn in files:
            suf = Path(fn).suffix.lower()
            if suf not in AUDIO_EXT:
                continue
            p = Path(root) / fn
            try:
                rp = str(p.resolve())
            except OSError:
                rp = str(p)
            bn = p.name
            out.setdefault(bn, []).append(rp)
    return out


def jxa_hits_by_basename(basenames: list[str]) -> dict[str, list[dict]]:
    """Single full-library scan."""
    bn_path = Path(tempfile.gettempdir()) / "outside_media_basenames.json"
    bn_path.write_text(json.dumps(basenames), encoding="utf-8")

    jxa_tpl = r"""
ObjC.import("Foundation");
(function () {
  const p = $.NSString.stringWithUTF8String("__BNPATH__");
  const data = $.NSFileManager.defaultManager.contentsAtPath(p);
  if (!data) return JSON.stringify({ error: "cannot read basenames file" });
  const s = $.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding).js;
  const BASENAMES = JSON.parse(s);
  const set = {};
  for (var i = 0; i < BASENAMES.length; i++) set[BASENAMES[i]] = true;
  const app = Application("Music");
  const tr = app.libraryPlaylists[0].tracks;
  const n = tr.length;
  const out = {};
  for (var i = 0; i < n; i++) {
    var t = tr[i];
    var loc = "";
    try {
      if (typeof t.location === "function") {
        var l = t.location();
        if (l) loc = String(l);
      }
    } catch (e) {}
    if (!loc) continue;
    var bn = loc.split("/").pop();
    if (!set[bn]) continue;
    if (!out[bn]) out[bn] = [];
    out[bn].push({ id: String(t.id()), location: loc });
  }
  return JSON.stringify(out);
})();
"""
    jxa_path = Path(tempfile.gettempdir()) / "outside_media_basename_audit.jxa"
    jxa_path.write_text(
        jxa_tpl.replace("__BNPATH__", str(bn_path).replace("\\", "\\\\")),
        encoding="utf-8",
    )

    proc = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", str(jxa_path)],
        capture_output=True,
        text=True,
        timeout=900,
    )
    try:
        bn_path.unlink()
    except OSError:
        pass
    try:
        jxa_path.unlink()
    except OSError:
        pass

    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        raise SystemExit(proc.returncode)
    raw = proc.stdout.strip()
    data = json.loads(raw)
    if isinstance(data, dict) and data.get("error"):
        raise SystemExit(data["error"])
    return data


def classify(*, hits: list[dict]) -> str:
    has_managed_loc = any(
        (h.get("location") or "").startswith(MEDIA_S)
        or (h.get("location") or "").startswith(str(MEDIA))
        for h in hits
    )
    has_ext_loc = any(TRACKS in (h.get("location") or "") for h in hits)
    if not hits:
        return "D"
    if has_managed_loc and has_ext_loc:
        return "C"
    if has_managed_loc and not has_ext_loc:
        return "A"
    if has_ext_loc and not has_managed_loc:
        return "B"
    return "D"


def main() -> None:
    rows = load_outside_rows()
    if not rows:
        raise SystemExit("no under_media=N exists=Y rows in pilots CSV")

    by_bn: dict[str, list[dict]] = {}
    for r in rows:
        pr = (r.get("path_resolved") or r.get("path_raw") or "").strip()
        bn = Path(pr).name
        by_bn.setdefault(bn, []).append(r)

    basenames = sorted(by_bn.keys())
    print(f"Outside-media rows: {len(rows)}", file=sys.stderr)
    print(f"Unique basenames: {len(basenames)}", file=sys.stderr)

    print("Building iTunes Media basename index (one walk)...", file=sys.stderr)
    managed_index = build_managed_index()

    print("Running single Music JXA scan...", file=sys.stderr)
    hits_map = jxa_hits_by_basename(basenames)

    out_rows: list[dict] = []
    for r in rows:
        pr = (r.get("path_resolved") or r.get("path_raw") or "").strip()
        bn = Path(pr).name
        hits = hits_map.get(bn, [])
        managed_disk = managed_index.get(bn, [])
        cat = classify(hits=hits)
        out_rows.append(
            {
                "phase2_track_id": r.get("id", ""),
                "name": r.get("name", ""),
                "artist": r.get("artist", ""),
                "basename": bn,
                "external_path": pr,
                "external_exists": Path(pr).exists(),
                "managed_copy_on_disk_count": len(managed_disk),
                "managed_copy_example": managed_disk[0] if managed_disk else "",
                "music_hits_count": len(hits),
                "music_ids": ";".join(h.get("id", "") for h in hits),
                "music_locations": " | ".join(h.get("location", "") for h in hits),
                "class": cat,
            }
        )

    counts = Counter(r["class"] for r in out_rows)

    summary = {
        "total_rows": len(out_rows),
        "unique_basenames": len(basenames),
        "counts": dict(counts),
        "note": "A=Music refs only under iTunes Media; B=only tracks/; C=both ref types; D=no Music row matched basename in location",
    }

    OUT_JSON.write_text(
        json.dumps({"summary": summary, "rows": out_rows}, indent=2),
        encoding="utf-8",
    )

    fieldnames = list(out_rows[0].keys()) if out_rows else []
    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(out_rows)

    lines = [
        "outside_media basename audit (read-only)\n",
        f"  source: {PILOTS}\n",
        f"  filter: under_media=N AND exists=Y\n",
        f"  rows: {len(out_rows)}\n",
        f"  unique basenames: {len(basenames)}\n",
        "  scans: 1x os.walk(iTunes Media) + 1x Music JXA full library\n\n",
        "Counts A/B/C/D:\n",
    ]
    for k in ("A", "B", "C", "D"):
        lines.append(f"  {k}: {counts.get(k, 0)}\n")
    lines.append(f"\nCSV: {OUT_CSV}\nJSON: {OUT_JSON}\n")

    for cat in ("A", "B", "C", "D"):
        ex = next((x for x in out_rows if x["class"] == cat), None)
        if ex:
            lines.append(
                f"\nexample [{cat}]: {ex['basename']}\n  external: {ex['external_path'][:90]}...\n  music_hits: {ex['music_hits_count']} managed_disk: {ex['managed_copy_on_disk_count']}\n"
            )

    OUT_TXT.write_text("".join(lines), encoding="utf-8")
    print("".join(lines))


if __name__ == "__main__":
    main()
