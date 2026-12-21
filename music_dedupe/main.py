from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from tqdm import tqdm

from music_dedupe import config
from music_dedupe.safety import check_not_input, known_rekordbox_xmls
from music_dedupe.discover import bucket_by_size, iter_audio_files
from music_dedupe.fingerprint import fpcalc_available, fingerprint_paths_parallel
from music_dedupe.hashing import hash_paths_parallel
from music_dedupe.metadata import read_metadata
from music_dedupe.library_consolidation import consolidation_annotation, keeper_is_inside_itunes_music
from music_dedupe.rekordbox import path_in_rekordbox
from music_dedupe.quality import (
    choose_keeper_with_rekordbox,
    needs_relink_for_file,
    pick_best,
)
from music_dedupe.union_find import UnionFind


def _hash_clusters(paths: list[Path], hashes: dict[Path, str | None]) -> list[list[Path]]:
    by_h: dict[str, list[Path]] = defaultdict(list)
    for p in paths:
        d = hashes.get(p)
        if d:
            by_h[d].append(p)
    return [v for v in by_h.values() if len(v) > 1]


def _fp_clusters(
    paths: list[Path], fp_map: dict[Path, tuple[str | None, float | None]]
) -> list[list[Path]]:
    by_fp: dict[str, list[Path]] = defaultdict(list)
    for p in paths:
        fp, _ = fp_map.get(p, (None, None))
        if fp:
            by_fp[fp].append(p)
    return [v for v in by_fp.values() if len(v) > 1]


def run_scan(
    root: Path,
    output_json: Path,
    skip_acoustic: bool,
    workers: int,
    rekordbox_paths: set[str] | None = None,
) -> list[dict[str, Any]]:
    rb_paths = rekordbox_paths or set()
    check_not_input(output_json, known_rekordbox_xmls())

    root = root.resolve()
    all_paths = iter_audio_files(root)
    all_paths.sort(key=lambda p: str(p))
    n = len(all_paths)
    if n == 0:
        report: list[dict[str, Any]] = []
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report

    path_to_i = {p: i for i, p in enumerate(all_paths)}
    uf = UnionFind(n)

    buckets = bucket_by_size(all_paths)
    to_hash = [p for size, ps in buckets.items() if len(ps) > 1 for p in ps]
    hashes: dict[Path, str | None] = {}
    if to_hash:
        hashes = hash_paths_parallel(to_hash, max_workers=workers, progress=True)
    for p in all_paths:
        if p not in hashes:
            hashes[p] = None

    for cluster in _hash_clusters(all_paths, hashes):
        base = path_to_i[cluster[0]]
        for i in range(1, len(cluster)):
            uf.union(base, path_to_i[cluster[i]])

    fp_map: dict[Path, tuple[str | None, float | None]] = {}
    if not skip_acoustic and fpcalc_available():
        fp_map = fingerprint_paths_parallel(all_paths, max_workers=workers, progress=True)
    elif not skip_acoustic and not fpcalc_available():
        print(
            "Chromaprint (fpcalc) not available; skipping acoustic fingerprinting. "
            "Install chromaprint and ensure fpcalc is on PATH.",
            file=sys.stderr,
        )

    for cluster in _fp_clusters(all_paths, fp_map):
        base = path_to_i[cluster[0]]
        for i in range(1, len(cluster)):
            uf.union(base, path_to_i[cluster[i]])

    components = uf.components()
    dup_components = [idxs for idxs in components.values() if len(idxs) > 1]
    dup_components.sort(key=lambda xs: min(xs))

    paths_in_dup_groups: list[Path] = list(
        {all_paths[i] for comp in dup_components for i in comp}
    )
    missing_hash = [p for p in paths_in_dup_groups if not hashes.get(p)]
    if missing_hash:
        extra = hash_paths_parallel(missing_hash, max_workers=workers, progress=True)
        hashes.update(extra)

    metas: dict[Path, dict[str, Any]] = {}
    for comp in tqdm(dup_components, desc="Metadata", unit="group"):
        for idx in comp:
            p = all_paths[idx]
            if p not in metas:
                metas[p] = read_metadata(p)

    report: list[dict[str, Any]] = []
    gid = 0
    for comp in dup_components:
        gid += 1
        paths_in = [all_paths[i] for i in sorted(comp)]

        methods: list[str] = []
        hc: dict[str, int] = defaultdict(int)
        for p in paths_in:
            h = hashes.get(p)
            if h:
                hc[h] += 1
        if any(c > 1 for c in hc.values()):
            methods.append("sha256")
        fc: dict[str, int] = defaultdict(int)
        for p in paths_in:
            fp = fp_map.get(p, (None, None))[0] if fp_map else None
            if fp:
                fc[fp] += 1
        if any(c > 1 for c in fc.values()):
            methods.append("chromaprint")
        if not methods:
            methods.append("unknown")

        group_has_rekordbox_reference = any(
            path_in_rekordbox(p, rb_paths) for p in paths_in
        )
        if group_has_rekordbox_reference:
            best, reason = choose_keeper_with_rekordbox(paths_in, metas, rb_paths)
        else:
            best = pick_best(paths_in, metas)
            reason = (
                "No Rekordbox reference in this group; selected highest overall quality "
                "(lossless, then bitrate, then file size)."
            )

        files_out: list[dict[str, Any]] = []
        for p in paths_in:
            m = metas[p]
            hv = hashes.get(p)
            fp = fp_map.get(p, (None, None))[0] if fp_map else None
            in_rb = path_in_rekordbox(p, rb_paths)
            files_out.append(
                {
                    "path": str(p),
                    "bitrate": m.get("bitrate"),
                    "format": m.get("format"),
                    "artist": m.get("artist"),
                    "album": m.get("album"),
                    "title": m.get("title"),
                    "sha256": hv,
                    "fingerprint_prefix": (fp[:24] + "…") if fp and len(fp) > 24 else fp,
                    "in_rekordbox": in_rb,
                    "needs_relink": needs_relink_for_file(p, best, in_rb),
                }
            )

        needs_move, target_lib = consolidation_annotation(
            best, metas.get(best, {})
        )
        report.append(
            {
                "group_id": gid,
                "detection_methods": methods,
                "group_has_rekordbox_reference": group_has_rekordbox_reference,
                "reason": reason,
                "files": files_out,
                "recommended_to_keep": str(best),
                "needs_move_to_library": needs_move,
                "target_library_path": target_lib,
            }
        )

    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def build_cleanup_candidates_report(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Rows for files that need a library move (group-level) or relink (per file).
    """
    rows: list[dict[str, Any]] = []
    for g in groups:
        needs_move = g.get("needs_move_to_library") is True
        rec = g.get("recommended_to_keep")
        tgt = g.get("target_library_path")
        for f in g.get("files", []):
            needs_rl = f.get("needs_relink") is True
            if not needs_move and not needs_rl:
                continue
            rows.append(
                {
                    "current_path": f.get("path"),
                    "recommended_to_keep": rec,
                    "target_library_path": tgt,
                    "in_rekordbox": f.get("in_rekordbox"),
                    "needs_relink": f.get("needs_relink"),
                }
            )
    return rows


def _path_is_under(path: Path, ancestor: Path) -> bool:
    try:
        path.resolve().relative_to(ancestor.resolve())
        return True
    except (ValueError, OSError):
        return False


def build_downloads_cleanup_plan(
    groups: list[dict[str, Any]],
    rekordbox_paths: set[str],
) -> dict[str, Any]:
    """
    Groups where at least one file is under ~/Downloads and the keeper lives under
    iTunes Media Music: one row per Downloads copy paired with the library keeper path.
    """
    downloads_root = config.downloads_dir().resolve()
    rows: list[dict[str, Any]] = []

    for g in groups:
        keep_str = g.get("recommended_to_keep")
        if not keep_str:
            continue
        keeper = Path(str(keep_str))
        if not keeper_is_inside_itunes_music(keeper):
            continue

        files = g.get("files", [])
        if not any(_path_is_under(Path(str(f.get("path", ""))), downloads_root) for f in files):
            continue

        library_exists = os.path.exists(keeper)
        try:
            library_version = str(keeper.resolve()) if library_exists else str(keeper)
        except OSError:
            library_version = str(keeper)

        for f in files:
            fp = Path(str(f.get("path", "")))
            if not _path_is_under(fp, downloads_root):
                continue
            download_not_in_rb = not path_in_rekordbox(fp, rekordbox_paths)
            safe_to_remove = download_not_in_rb and library_exists
            rows.append(
                {
                    "download_path": f.get("path"),
                    "library_version": library_version,
                    "in_rekordbox": f.get("in_rekordbox"),
                    "needs_relink": f.get("needs_relink"),
                    "safe_to_remove": safe_to_remove,
                }
            )

    return {"downloads_cleanup": rows}
