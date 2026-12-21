from __future__ import annotations

from pathlib import Path
from typing import Any

from mutagen import File as mutagen_file


def read_metadata(path: Path) -> dict[str, Any]:
    """Read artist, title, bitrate, length, format name from mutagen."""
    out: dict[str, Any] = {
        "artist": None,
        "album": None,
        "title": None,
        "bitrate": None,
        "length_seconds": None,
        "format": None,
    }
    try:
        audio = mutagen_file(path, easy=True)
    except Exception:
        return out
    if audio is None:
        return out
    try:
        if audio.tags:
            t = audio.tags
            if "artist" in t:
                out["artist"] = _first_tag(t["artist"])
            elif "TPE1" in t:
                out["artist"] = _first_tag(t["TPE1"])
            if "album" in t:
                out["album"] = _first_tag(t["album"])
            elif "TALB" in t:
                out["album"] = _first_tag(t["TALB"])
            if "title" in t:
                out["title"] = _first_tag(t["title"])
            elif "TIT2" in t:
                out["title"] = _first_tag(t["TIT2"])
        info = audio.info
        if info is not None:
            out["length_seconds"] = getattr(info, "length", None)
            br = getattr(info, "bitrate", None)
            if br is not None:
                out["bitrate"] = int(br // 1000) if br > 1000 else int(br)
        out["format"] = type(audio).__name__.replace("Mutagen", "").strip() or path.suffix.upper().lstrip(".")
    except Exception:
        pass
    return out


def _first_tag(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, list):
        return str(val[0]) if val else None
    return str(val)
