#!/usr/bin/env python3
"""
Read-only: compare inventory paths vs live Apple Music location for a sample of tracks.

If nothing is selected in Music, samples up to 10 rows from pilots CSV:
  under_media = N and path under loose_tracks_dir

Output: music_location_audit.csv in project root.
"""
from __future__ import annotations

import csv
import json
import os
import random
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_dedupe import config  # noqa: E402
from music_dedupe.safety import check_not_input, known_rekordbox_xmls  # noqa: E402

PROJECT = config.output_dir()
PILOTS = PROJECT / "phase2_path_inventory_pilots.csv"
OUT = PROJECT / "music_location_audit.csv"
for _out in (OUT,):
    check_not_input(_out, known_rekordbox_xmls())  # never write over a rekordbox XML
MEDIA_ROOT = config.media_root().resolve()
TRACKS_PREFIX = str(config.loose_tracks_dir().resolve()) + "/"
SAMPLE_SIZE = 10


def media_contains(p: str) -> bool:
    try:
        r = str(Path(p).resolve())
    except OSError:
        r = p
    m = str(MEDIA_ROOT) + os.sep
    return r == str(MEDIA_ROOT) or r.startswith(m)


def run_jxa_for_ids(ids: list[str]) -> dict[str, dict]:
    """Ask Music for current location/name/artist for these database IDs."""
    want_obj = {str(i): True for i in ids}
    id_json = json.dumps(want_obj)
    jxa = f"""
    (function () {{
      const WANT = JSON.parse('{id_json}');
      const wantKeys = Object.keys(WANT);
      const app = Application('Music');
      const tr = app.libraryPlaylists[0].tracks;
      const n = tr.length;
      const found = {{}};
      for (var i = 0; i < n; i++) {{
        var t = tr[i];
        var tid;
        try {{ tid = String(t.id()); }} catch (e) {{ continue; }}
        if (!WANT[tid]) continue;
        var loc = null;
        try {{
          if (typeof t.location === 'function') {{
            var l = t.location();
            if (l) loc = String(l);
          }}
        }} catch (e2) {{}}
        var name = '';
        var artist = '';
        try {{ name = t.name() || ''; }} catch (e) {{}}
        try {{ artist = t.artist() || ''; }} catch (e) {{}}
        found[tid] = {{ location: loc || '', name: name, artist: artist }};
        if (Object.keys(found).length === wantKeys.length) break;
      }}
      return JSON.stringify(found);
    }})();
    """
    proc = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa],
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        raise SystemExit(proc.returncode)
    return json.loads(proc.stdout.strip())


def run_jxa_selection() -> dict[str, dict]:
    """Up to 10 selected tracks in Music (file tracks with location)."""
    jxa = r"""
    (function () {
      const app = Application('Music');
      const out = {};
      var sel = [];
      try {
        if (app.browserWindows && app.browserWindows.length > 0) {
          var bw = app.browserWindows[0];
          if (bw.selection) sel = bw.selection() || [];
        }
      } catch (e) {}
      if (!sel || sel.length === 0) {
        return JSON.stringify({ _empty: true });
      }
      var max = Math.min(sel.length, 10);
      for (var j = 0; j < max; j++) {
        var t = sel[j];
        var tid;
        try { tid = String(t.id()); } catch (e) { continue; }
        var loc = null;
        try {
          if (typeof t.location === 'function') {
            var l = t.location();
            if (l) loc = String(l);
          }
        } catch (e2) {}
        if (!loc) continue;
        var name = '';
        var artist = '';
        try { name = t.name() || ''; } catch (e) {}
        try { artist = t.artist() || ''; } catch (e) {}
        out[tid] = { location: loc, name: name, artist: artist };
      }
      return JSON.stringify(out);
    })();
    """
    proc = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        raise SystemExit(proc.returncode)
    return json.loads(proc.stdout.strip())


def load_pilots_by_id() -> dict[str, dict]:
    by_id: dict[str, dict] = {}
    with PILOTS.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            tid = (row.get("id") or "").strip()
            if tid:
                by_id[tid] = row
    return by_id


def load_sample_rows() -> list[dict]:
    rows = []
    with PILOTS.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("under_media") != "N" or row.get("exists") != "Y":
                continue
            pr = (row.get("path_resolved") or row.get("path_raw") or "").strip()
            if TRACKS_PREFIX not in pr:
                continue
            rows.append(row)
    if not rows:
        raise SystemExit("no rows matching under_media=N and path under loose_tracks_dir")
    k = min(SAMPLE_SIZE, len(rows))
    random.seed(42)
    return random.sample(rows, k)


def main() -> None:
    pilots_by_id = load_pilots_by_id()
    # Default: random sample (reproducible). Set MUSIC_AUDIT_USE_SELECTION=1 to audit only selected tracks.
    use_selection = os.environ.get("MUSIC_AUDIT_USE_SELECTION", "").strip() in ("1", "true", "yes")
    sel = run_jxa_selection() if use_selection else {}
    if use_selection:
        use_selection = bool(
            sel and not sel.get("_empty") and len([k for k in sel if k != "_empty"]) > 0
        )
    else:
        sel = {}

    if use_selection:
        ids = [k for k in sel if k != "_empty"]
        live = {k: v for k, v in sel.items() if k != "_empty"}
        sample_meta = []
        for tid in ids:
            info = live.get(tid, {})
            inv = pilots_by_id.get(tid, {})
            sample_meta.append(
                {
                    "id": tid,
                    "name": info.get("name", inv.get("name", "")),
                    "artist": info.get("artist", inv.get("artist", "")),
                    "path_resolved": (inv.get("path_resolved") or inv.get("path_raw") or "").strip(),
                    "under_media": inv.get("under_media", ""),
                    "source": "music_selection",
                }
            )
    else:
        sample_meta = load_sample_rows()
        ids = [r["id"] for r in sample_meta]
        live = run_jxa_for_ids(ids)

    out_rows = []
    for row in sample_meta:
        tid = row["id"]
        inv_path = (row.get("path_resolved") or row.get("path_raw") or "").strip()
        inv_under_n = row.get("under_media") == "N"
        ext_exists = Path(inv_path).exists() if inv_path else False
        cur = (live.get(tid) or {}).get("location", "")
        cur_name = (live.get(tid) or {}).get("name", row.get("name", ""))
        cur_artist = (live.get(tid) or {}).get("artist", row.get("artist", ""))
        cur_under = media_contains(cur) if cur else False
        same_path = bool(inv_path and cur and Path(inv_path).resolve() == Path(cur).resolve())
        out_rows.append(
            {
                "track_id": tid,
                "name": cur_name or row.get("name", ""),
                "artist": cur_artist or row.get("artist", ""),
                "inventory_path_at_phase2": inv_path,
                "inventory_classified_under_media_N": "Y" if inv_under_n else "N",
                "external_inventory_path_exists_on_disk": "Y" if ext_exists else "N",
                "apple_music_current_location": cur,
                "current_location_under_media_root": "Y" if cur_under else "N",
                "current_path_same_as_inventory_path": "Y" if same_path else "N",
                "audit_mode": "selection" if use_selection else "random_sample_tracks_prefix",
            }
        )

    fieldnames = list(out_rows[0].keys()) if out_rows else []
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(out_rows)

    under_now = sum(1 for r in out_rows if r["current_location_under_media_root"] == "Y")
    print(f"Wrote {len(out_rows)} rows to {OUT}")
    print(f"audit_mode: {out_rows[0]['audit_mode'] if out_rows else 'none'}")
    print(f"current_location_under_media_root=Y: {under_now}/{len(out_rows)}")
    print(f"external_inventory_path_exists_on_disk=Y: {sum(1 for r in out_rows if r['external_inventory_path_exists_on_disk']=='Y')}/{len(out_rows)}")
    print(f"same_path_as_inventory: {sum(1 for r in out_rows if r['current_path_same_as_inventory_path']=='Y')}/{len(out_rows)}")


if __name__ == "__main__":
    main()
