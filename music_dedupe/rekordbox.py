from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from music_dedupe import config

# Set rekordbox_xml in config.ini; default is ~/Music/rekordbox/rekordbox.xml
DEFAULT_REKORDBOX_XML = config.rekordbox_xml()
FALLBACK_REKORDBOX_XML = Path.home() / "Library" / "Pioneer" / "rekordbox" / "rekordbox.xml"


def _file_url_to_fs_path(location: str) -> str | None:
    """Turn Rekordbox Location (file://...) into a filesystem path string."""
    loc = location.strip()
    if not loc:
        return None
    parsed = urlparse(loc)
    if parsed.scheme and parsed.scheme != "file":
        return None
    raw = parsed.path
    if parsed.netloc and not raw.startswith("/"):
        raw = "/" + raw
    if not raw and parsed.scheme == "file" and "file://" in loc:
        tail = loc.split("file://", 1)[-1]
        if tail.startswith("localhost"):
            tail = tail[len("localhost") :]
        raw = tail if tail.startswith("/") else "/" + tail
    path_str = unquote(raw or "")
    return path_str or None


def normalize_path(path_str: str) -> str:
    """
    Canonical path for comparisons: expanduser, abspath, then realpath.
    Used for both Rekordbox XML-derived paths and scanned filesystem paths.
    """
    expanded = os.path.expanduser((path_str or "").strip())
    try:
        return os.path.realpath(os.path.abspath(expanded))
    except OSError:
        return os.path.abspath(expanded)


def normalize_rekordbox_path(location: str) -> str | None:
    """
    Turn a Rekordbox TRACK Location (file:// URL or plain path) into the same canonical
    string used when comparing scanned files.
    """
    loc = (location or "").strip()
    if not loc:
        return None
    if loc.lower().startswith("file:"):
        raw = _file_url_to_fs_path(loc)
        if not raw:
            return None
        return normalize_path(raw)
    return normalize_path(loc)


def normalize_path_for_compare(path: Path) -> str:
    """Same normalization as stored Rekordbox paths, for scanned files."""
    try:
        try:
            resolved = path.expanduser().resolve(strict=False)
        except TypeError:
            resolved = path.expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        resolved = path.expanduser()
    return normalize_path(str(resolved))


def parse_rekordbox_tracks(xml_path: Path) -> set[str]:
    """
    Parse rekordbox XML: COLLECTION / TRACK with Location=\"file://...\".
    Returns a set of normalized absolute paths (strings).
    """
    out: set[str] = set()
    try:
        tree = ET.parse(xml_path)
    except (ET.ParseError, OSError) as e:
        print(f"Warning: could not read Rekordbox XML {xml_path}: {e}", file=sys.stderr)
        return out

    root = tree.getroot()
    for el in root.iter("TRACK"):
        loc = el.attrib.get("Location") or el.attrib.get("location")
        if not loc:
            continue
        canon = normalize_rekordbox_path(loc)
        if canon:
            out.add(canon)

    return out


def load_rekordbox_paths(xml_path: Path | None = None) -> set[str]:
    """
    Load track paths from the given XML, or from the default path if None.
    If the file is missing, returns an empty set.
    """
    p = xml_path if xml_path is not None else DEFAULT_REKORDBOX_XML
    p = p.expanduser()
    try:
        p = p.resolve()
    except OSError:
        pass
    if not p.is_file():
        return set()
    return parse_rekordbox_tracks(p)


def find_rekordbox_xml(explicit: Path | None) -> Path | None:
    """Resolve which rekordbox.xml to use: explicit path, then default, then fallback."""
    if explicit is not None:
        ep = explicit.expanduser()
        try:
            ep = ep.resolve()
        except OSError:
            pass
        return ep if ep.is_file() else None
    for candidate in (DEFAULT_REKORDBOX_XML, FALLBACK_REKORDBOX_XML):
        try:
            c = candidate.resolve()
        except OSError:
            c = candidate
        if c.is_file():
            return c
    return None


def path_in_rekordbox(path: Path, rekordbox_paths: set[str]) -> bool:
    """True if this file path matches a Rekordbox track path after normalization."""
    if not rekordbox_paths:
        return False
    try:
        key = normalize_path_for_compare(path)
    except OSError:
        return False
    return key in rekordbox_paths


def load_paths_for_cli(xml_path: Path | None) -> tuple[set[str], Path | None]:
    """
    Load Rekordbox paths for the CLI: use find_rekordbox_xml then parse.
    Returns (path set, xml file used or None).
    """
    found = find_rekordbox_xml(xml_path)
    if found is None:
        return set(), None
    return parse_rekordbox_tracks(found), found


def _normalized_path_under(normalized_path: str, ancestor: Path) -> bool:
    """True if normalized_path resolves under ancestor (e.g. ~/Downloads)."""
    try:
        Path(normalized_path).resolve().relative_to(ancestor.resolve())
        return True
    except (ValueError, OSError):
        return False


def export_rekordbox_tracks_in_downloads(
    xml_path: Path,
    *,
    downloads_root: Path | None = None,
) -> dict[str, Any]:
    """
    Read rekordbox.xml and return tracks whose normalized Location is under ~/Downloads.
    Read-only; does not modify the XML or any files.
    """
    root_dl = (downloads_root or config.downloads_dir()).expanduser().resolve()
    out_rows: list[dict[str, str]] = []

    try:
        tree = ET.parse(xml_path)
    except (ET.ParseError, OSError) as e:
        print(f"Warning: could not read Rekordbox XML {xml_path}: {e}", file=sys.stderr)
        return {"rekordbox_download_tracks": []}

    root = tree.getroot()
    for el in root.iter("TRACK"):
        loc = el.attrib.get("Location") or el.attrib.get("location")
        if not loc:
            continue
        canon = normalize_rekordbox_path(loc)
        if not canon or not _normalized_path_under(canon, root_dl):
            continue

        tid = (
            el.attrib.get("TrackID")
            or el.attrib.get("TrackId")
            or el.attrib.get("track_id")
            or ""
        )
        name = el.attrib.get("Name") or el.attrib.get("name") or ""
        artist = el.attrib.get("Artist") or el.attrib.get("artist") or ""

        out_rows.append(
            {
                "track_id": str(tid),
                "name": str(name),
                "artist": str(artist),
                "location": canon,
            }
        )

    return {"rekordbox_download_tracks": out_rows}


def export_rekordbox_missing_files(xml_path: Path) -> dict[str, Any]:
    """
    Tracks in rekordbox.xml whose normalized Location does not exist on disk.
    Read-only; does not modify the XML or any files.
    """
    out_rows: list[dict[str, str]] = []

    try:
        tree = ET.parse(xml_path)
    except (ET.ParseError, OSError) as e:
        print(f"Warning: could not read Rekordbox XML {xml_path}: {e}", file=sys.stderr)
        return {"rekordbox_missing_files": []}

    root = tree.getroot()
    for el in root.iter("TRACK"):
        loc = el.attrib.get("Location") or el.attrib.get("location")
        if not loc:
            continue
        canon = normalize_rekordbox_path(loc)
        if canon and os.path.exists(canon):
            continue

        tid = (
            el.attrib.get("TrackID")
            or el.attrib.get("TrackId")
            or el.attrib.get("track_id")
            or ""
        )
        name = el.attrib.get("Name") or el.attrib.get("name") or ""
        artist = el.attrib.get("Artist") or el.attrib.get("artist") or ""

        out_rows.append(
            {
                "track_id": str(tid),
                "name": str(name),
                "artist": str(artist),
                "location": canon if canon else loc.strip(),
                "reason": "file_not_found",
            }
        )

    return {"rekordbox_missing_files": out_rows}


def load_paths_strict(xml_path: Path | None) -> tuple[set[str], Path]:
    """
    Load Rekordbox paths for commands that move or delete audio. Fails closed: stops
    (UnsafeOperation) when the XML is missing, unreadable, or not a rekordbox collection export
    (DJ_PLAYLISTS root with COLLECTION under it),
    so files rekordbox uses can never lose their protection by accident.
    """
    from music_dedupe.safety import UnsafeOperation

    found = find_rekordbox_xml(xml_path)
    if found is None:
        where = f" at {xml_path}" if xml_path is not None else " (set rekordbox_xml in config.ini or pass --rekordbox-xml)"
        raise UnsafeOperation(
            f"Refusing to move or delete files: rekordbox XML not found{where}. "
            "Export your collection from rekordbox first."
        )
    try:
        root = ET.parse(found).getroot()
    except (ET.ParseError, OSError) as e:
        raise UnsafeOperation(
            f"Refusing to move or delete files: cannot read rekordbox XML {found}: {e}"
        ) from None
    if root.tag != "DJ_PLAYLISTS" or root.find("COLLECTION") is None:
        raise UnsafeOperation(
            f"Refusing to move or delete files: {found} is not a rekordbox collection export "
            "(expected a DJ_PLAYLISTS root with a COLLECTION inside it)."
        )
    return parse_rekordbox_tracks(found), found
