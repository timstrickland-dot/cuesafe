#!/usr/bin/env python3
"""
Build phase3_batch_plan.csv from outside_media_basename_audit.csv (class B only).

Read-only. Does not touch Music or audio files.
"""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_dedupe import config  # noqa: E402
from music_dedupe.safety import check_not_input, known_rekordbox_xmls  # noqa: E402

PROJECT = config.output_dir()
AUDIT = PROJECT / "outside_media_basename_audit.csv"
OUT_CSV = PROJECT / "phase3_batch_plan.csv"
OUT_SUMMARY = PROJECT / "phase3_batch_plan_summary.txt"
for _out in (OUT_CSV, OUT_SUMMARY,):
    check_not_input(_out, known_rekordbox_xmls())  # never write over a rekordbox XML

TRACKS_ROOT = config.loose_tracks_dir().resolve()
MAX_BATCH = 50
HIGH_PAT = re.compile(
    r"(bootleg|wip|work in progress|edit|demo|live|unreleased|promo|white label|wl\b)",
    re.I,
)


def load_b_rows() -> list[dict]:
    rows = []
    with AUDIT.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if (row.get("class") or "").strip() != "B":
                continue
            ep = (row.get("external_path") or "").strip()
            if not ep:
                continue
            rows.append(row)
    return rows


def rel_folder_parts(external_path: str) -> tuple[str, ...]:
    """Folder parts relative to TRACKS_ROOT (no filename)."""
    p = Path(external_path).resolve()
    try:
        rel = p.relative_to(TRACKS_ROOT)
    except ValueError:
        return ()
    parts = rel.parts
    if len(parts) <= 1:
        return ()
    return tuple(parts[:-1])


def folder_root_from_key(key: tuple[str, ...]) -> str:
    if not key:
        return str(TRACKS_ROOT)
    return str(TRACKS_ROOT.joinpath(*key))


def dominant_format(rows: list[dict]) -> str:
    c = Counter()
    for r in rows:
        suf = Path(r.get("external_path", "")).suffix.lower() or "(none)"
        c[suf] += 1
    if not c:
        return ""
    top, n = c.most_common(1)[0]
    total = sum(c.values())
    pct = 100 * n // total if total else 0
    label = top.lstrip(".").lower() if top else top
    return f"{label} ({pct}%)"


def risk_level(rows: list[dict]) -> str:
    exts = [Path(r.get("external_path", "")).suffix.lower() for r in rows]
    n = len(rows)
    if n == 0:
        return "medium"
    lossless = sum(1 for e in exts if e in (".aiff", ".aif", ".wav", ".flac"))
    mp3 = sum(1 for e in exts if e == ".mp3")
    names = " ".join(Path(r.get("external_path", "")).name for r in rows)
    if lossless > 0 or HIGH_PAT.search(names):
        return "high"
    if mp3 >= 0.8 * n and not HIGH_PAT.search(names):
        uniq = len(set(exts))
        if uniq == 1:
            return "low"
    return "medium"


def notes_for_batch(rows: list[dict], split_note: str) -> str:
    parts = [split_note] if split_note else []
    if len(rows) >= 45:
        parts.append("large_batch_near_cap")
    return "; ".join(parts) if parts else "coherent_folder"


def chunk_list(rows: list[dict], size: int) -> list[list[dict]]:
    rows = sorted(rows, key=lambda r: Path(r["external_path"]).name.lower())
    return [rows[i : i + size] for i in range(0, len(rows), size)]


def split_recursive(tracks: list[dict], depth: int) -> list[tuple[list[dict], tuple[str, ...], str]]:
    """Returns (batch_rows, folder_key_tuple, split_note)."""
    if not tracks:
        return []
    if len(tracks) <= MAX_BATCH:
        keys = [rel_folder_parts(r["external_path"]) for r in tracks]
        if not keys or not keys[0]:
            key: tuple[str, ...] = ()
            note = "outside_tracks_root_tree"
        else:
            key_list = list(keys[0])
            for k in keys[1:]:
                for i, seg in enumerate(k):
                    if i >= len(key_list) or key_list[i] != seg:
                        key_list = key_list[:i]
                        break
                else:
                    key_list = key_list[: len(k)]
            key = tuple(key_list)
            note = ""
        return [(tracks, key, note)]

    groups: dict[tuple[str, ...], list[dict]] = defaultdict(list)
    max_folder_len = 0
    for r in tracks:
        folder = rel_folder_parts(r["external_path"])
        max_folder_len = max(max_folder_len, len(folder))
        if depth <= 0 or not folder:
            groups[()].append(r)
        else:
            key = folder[: min(depth, len(folder))]
            groups[key].append(r)

    out: list[tuple[list[dict], tuple[str, ...], str]] = []
    for key, sub in groups.items():
        if len(sub) <= MAX_BATCH:
            sn = f"depth_split_depth={depth}" if depth else ""
            out.append((sub, key, sn))
            continue
        if depth < max_folder_len:
            out.extend(split_recursive(sub, depth + 1))
        else:
            nchunks = (len(sub) + MAX_BATCH - 1) // MAX_BATCH
            for i, chunk in enumerate(chunk_list(sub, MAX_BATCH)):
                out.append((chunk, key, f"flat_folder_chunk_{i+1}_of_{nchunks}"))
    return out


def parent_root(folder_key: tuple[str, ...]) -> str:
    if not folder_key:
        return str(TRACKS_ROOT)
    if len(folder_key) <= 1:
        return str(TRACKS_ROOT)
    return str(TRACKS_ROOT.joinpath(*folder_key[:-1]))


def main() -> None:
    rows = load_b_rows()
    if not rows:
        raise SystemExit("no class B rows in audit CSV")

    coarse: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        parts = rel_folder_parts(r["external_path"])
        top = parts[0] if parts else "__flat__"
        coarse[top].append(r)

    all_batches: list[tuple[list[dict], tuple[str, ...], str]] = []
    for _top, bucket in sorted(coarse.items()):
        all_batches.extend(split_recursive(bucket, depth=1))

    plan_rows = []
    for idx, (batch, key, split_note) in enumerate(all_batches, start=1):
        fr = folder_root_from_key(key)
        pr = parent_root(key)
        plan_rows.append(
            {
                "batch_name": f"phase3_B_{idx:04d}",
                "folder_root": fr,
                "parent_root": pr,
                "track_count": str(len(batch)),
                "dominant_format": dominant_format(batch),
                "risk_level": risk_level(batch),
                "notes": notes_for_batch(batch, split_note),
            }
        )

    fieldnames = [
        "batch_name",
        "folder_root",
        "parent_root",
        "track_count",
        "dominant_format",
        "risk_level",
        "notes",
    ]
    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(plan_rows)

    largest = sorted(plan_rows, key=lambda r: int(r["track_count"]), reverse=True)[:10]
    low_risk = sum(1 for r in plan_rows if r["risk_level"] == "low")
    manual = [
        r
        for r in plan_rows
        if "outside_tracks" in r["notes"]
        or "chunk" in r["notes"]
        or int(r["track_count"]) >= 45
    ]

    lines = [
        "phase3 batch plan (class B only)\n",
        f"  source audit: {AUDIT}\n",
        f"  B tracks: {len(rows)}\n",
        f"  total batches: {len(plan_rows)}\n\n",
        "Largest batches (by track_count):\n",
    ]
    for r in largest:
        lines.append(
            f"  {r['batch_name']}  n={r['track_count']}  risk={r['risk_level']}  "
            f"root={r['folder_root'][:90]}\n"
        )
    lines.append(f"\nEstimated low-risk batches (risk_level=low): {low_risk} / {len(plan_rows)}\n")
    lines.append(
        f"Batches flagged for manual review (chunk/outside_tracks or n>=45): {len(manual)}\n"
    )
    lines.append(f"\nCSV: {OUT_CSV}\n")

    OUT_SUMMARY.write_text("".join(lines), encoding="utf-8")
    print("".join(lines))


if __name__ == "__main__":
    main()
