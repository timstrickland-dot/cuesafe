#!/usr/bin/env python3
"""
Find Rekordbox TrackIDs that appear in playlists under a named folder but in no other playlist.

Reads rekordbox.xml (export). Optional --genre filters results by COLLECTION Genre attribute.

Use --m3u to write a playlist file you can import in Rekordbox (File → Import playlist).

Examples:
  python3 scripts/rekordbox_tracks_only_in_playlist_folder.py ~/Music/rekordbox/rekordbox.xml --folder "My Folder"
  python3 scripts/rekordbox_tracks_only_in_playlist_folder.py ~/Music/rekordbox/rekordbox.xml --folder "My Folder" --genre House
  python3 scripts/rekordbox_tracks_only_in_playlist_folder.py ~/Music/rekordbox/rekordbox.xml --folder "My Folder" --genre House \\
      --m3u output/only_my_folder_house.m3u
  python3 scripts/rekordbox_tracks_only_in_playlist_folder.py ~/Music/rekordbox/rekordbox.xml --folder "My Folder" --genre House \\
      --exclude-playlist "Some Playlist" --m3u output/only_my_folder_house_filtered.m3u
"""
from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_dedupe.safety import check_not_input, known_rekordbox_xmls  # noqa: E402


def load_collection_meta(root: ET.Element) -> dict[str, dict[str, str]]:
    """TrackID str -> Artist, Name, Genre, Location from COLLECTION."""
    col = root.find("COLLECTION")
    if col is None:
        return {}
    out: dict[str, dict[str, str]] = {}
    for t in col.findall("TRACK"):
        tid = t.get("TrackID")
        if not tid:
            continue
        out[tid] = {
            "Artist": t.get("Artist") or "",
            "Name": t.get("Name") or "",
            "Genre": t.get("Genre") or "",
            "Location": t.get("Location") or "",
        }
    return out


def location_to_path(location: str) -> Path | None:
    """Decode Rekordbox file:// URL to a local Path."""
    if not location or not location.startswith("file://"):
        return None
    u = urlparse(location)
    path = unquote(u.path or "")
    if not path:
        return None
    if path.startswith("//localhost"):
        path = path[len("//localhost") :]
    p = Path(path)
    try:
        return p if p.is_absolute() else None
    except OSError:
        return None


def collect_playlist_keys(
    node: ET.Element,
    *,
    target_name: str,
    in_target_subtree: bool,
) -> tuple[set[str], set[str]]:
    """
    (keys_in_playlists_under_target_folder, keys_in_playlists_outside_target_folder)
    """
    name = node.get("Name", "")
    typ = node.get("Type", "")
    is_folder = typ == "0"
    is_playlist = typ == "1"

    sub = in_target_subtree
    if is_folder and name == target_name:
        sub = True

    inside: set[str] = set()
    outside: set[str] = set()

    if is_playlist:
        for tr in node.findall("TRACK"):
            k = tr.get("Key")
            if not k:
                continue
            if sub:
                inside.add(k)
            else:
                outside.add(k)

    for child in node:
        if child.tag != "NODE":
            continue
        a, b = collect_playlist_keys(child, target_name=target_name, in_target_subtree=sub)
        inside |= a
        outside |= b

    return inside, outside


def collect_keys_in_playlists_named(node: ET.Element, playlist_name: str) -> set[str]:
    """All Track Keys from playlist NODEs (Type=1) whose Name matches (anywhere in tree)."""
    out: set[str] = set()
    name = node.get("Name", "")
    typ = node.get("Type", "")
    if typ == "1" and name == playlist_name:
        for tr in node.findall("TRACK"):
            k = tr.get("Key")
            if k:
                out.add(k)
    for child in node:
        if child.tag == "NODE":
            out |= collect_keys_in_playlists_named(child, playlist_name)
    return out


def genre_matches(genre: str, needle: str, *, exact: bool) -> bool:
    g, n = genre.strip(), needle.strip()
    if not n:
        return True
    if exact:
        return g == n
    return n.lower() in g.lower()


def main() -> None:
    ap = argparse.ArgumentParser(
        description="List tracks only in playlists under --folder, not in any other playlist."
    )
    ap.add_argument("xml", type=Path, help="Path to rekordbox.xml")
    ap.add_argument(
        "--folder",
        required=True,
        help="Top-level playlist folder name under ROOT, for example \"My Folder\"",
    )
    ap.add_argument(
        "--genre",
        default="",
        help="If set, only show tracks whose Genre contains this string (case-insensitive).",
    )
    ap.add_argument(
        "--genre-exact",
        action="store_true",
        help="With --genre, match Genre exactly instead of substring.",
    )
    ap.add_argument(
        "--m3u",
        type=Path,
        default=None,
        metavar="FILE",
        help="Write an M3U playlist (import in Rekordbox: File → Import playlist). "
        "An existing file is refused unless --overwrite is given.",
    )
    ap.add_argument(
        "--overwrite",
        action="store_true",
        help="With --m3u, allow replacing an existing file.",
    )
    ap.add_argument(
        "--print-tsv",
        action="store_true",
        help="With --m3u, also print the TSV lines to stdout (default: only write the file).",
    )
    ap.add_argument(
        "--skip-missing",
        action="store_true",
        help="With --m3u, omit tracks whose file path does not exist on disk.",
    )
    ap.add_argument(
        "--exclude-playlist",
        default="",
        metavar="NAME",
        help="Omit any track that appears in a playlist with this name (e.g. a playlist under the same folder).",
    )
    args = ap.parse_args()
    if args.m3u is not None:
        args.m3u = args.m3u.expanduser()
        check_not_input(args.m3u, [args.xml, *known_rekordbox_xmls()])  # even with --overwrite
        if args.m3u.exists() and not args.overwrite:
            raise SystemExit(
                f"Refusing to overwrite existing file {args.m3u}. "
                "Choose a new path, or pass --overwrite to replace it."
            )

    if not args.xml.is_file():
        print(f"File not found: {args.xml}", file=sys.stderr)
        raise SystemExit(1)

    tree = ET.parse(args.xml)
    root = tree.getroot()
    meta = load_collection_meta(root)

    playlists = root.find("PLAYLISTS")
    if playlists is None:
        print("No PLAYLISTS in XML.", file=sys.stderr)
        raise SystemExit(1)

    top = playlists.find("NODE")
    if top is None:
        print("No NODE under PLAYLISTS.", file=sys.stderr)
        raise SystemExit(1)

    inside, outside = collect_playlist_keys(
        top, target_name=args.folder, in_target_subtree=False
    )
    only_in_folder = inside - outside

    excluded_from_named = 0
    if args.exclude_playlist:
        in_named = collect_keys_in_playlists_named(top, args.exclude_playlist)
        before = len(only_in_folder)
        only_in_folder -= in_named
        excluded_from_named = before - len(only_in_folder)
        print(
            f"Excluded {excluded_from_named} track(s) also in playlist {args.exclude_playlist!r} "
            f"({len(in_named)} keys in that playlist total).",
            file=sys.stderr,
        )

    if args.genre:
        filtered: set[str] = set()
        for tid in only_in_folder:
            g = meta.get(tid, {}).get("Genre", "")
            if genre_matches(g, args.genre, exact=args.genre_exact):
                filtered.add(tid)
        only_in_folder = filtered

    ordered = sorted(only_in_folder, key=lambda x: int(x))

    print(
        f"Folder {args.folder!r}: {len(inside)} track refs in subtree playlists; "
        f"{len(outside)} unique IDs in other playlists; "
        f"{len(only_in_folder)} only-in-folder"
        + (f" (genre filter: {args.genre!r})" if args.genre else "")
        + (f" (after excluding {args.exclude_playlist!r})" if args.exclude_playlist else "")
        + ".",
        file=sys.stderr,
    )

    if args.m3u:
        lines: list[str] = ["#EXTM3U"]
        written = 0
        skipped = 0
        missing = 0
        for tid in ordered:
            m = meta.get(tid, {})
            loc = m.get("Location") or ""
            path = location_to_path(loc)
            if path is None:
                skipped += 1
                continue
            if args.skip_missing and not path.is_file():
                missing += 1
                continue
            artist = m.get("Artist", "").strip()
            title = m.get("Name", "").strip()
            label = f"{artist} — {title}" if artist or title else path.name
            lines.append(f"#EXTINF:-1,{label}")
            lines.append(str(path))
            written += 1
        args.m3u.parent.mkdir(parents=True, exist_ok=True)
        args.m3u.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(
            f"Wrote {written} path(s) to {args.m3u} ({skipped} bad/missing URL; {missing} missing on disk).",
            file=sys.stderr,
        )

    if args.m3u and not args.print_tsv:
        raise SystemExit(0)

    for tid in ordered:
        m = meta.get(tid, {})
        artist = m.get("Artist", "?")
        title = m.get("Name", "?")
        gen = m.get("Genre", "")
        print(f"{tid}\t{artist} — {title}\t{gen}")


if __name__ == "__main__":
    main()
