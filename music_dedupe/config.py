"""
User settings, read from an INI file so no personal paths live in the code.

Where the file is looked for, first match wins:
  1. the path in the CUESAFE_CONFIG environment variable
  2. ./config.ini (the folder you run from)
  3. ~/.config/cuesafe/config.ini

Copy config.example to one of those places and fill in your own paths.
Settings left blank or missing fall back to the defaults below, where one exists.
"""
from __future__ import annotations

import configparser
import os
from pathlib import Path

_SEARCH = (
    Path("config.ini"),
    Path.home() / ".config" / "cuesafe" / "config.ini",
)

_cache: configparser.ConfigParser | None = None


def _load() -> configparser.ConfigParser:
    global _cache
    if _cache is None:
        cp = configparser.ConfigParser()
        env = os.environ.get("CUESAFE_CONFIG")
        candidates = [Path(env)] if env else list(_SEARCH)
        for c in candidates:
            c = c.expanduser()
            if c.is_file():
                cp.read(c, encoding="utf-8")
                break
        _cache = cp
    return _cache


def _raw(key: str, section: str = "paths") -> str:
    return _load().get(section, key, fallback="").strip()


def get_path(key: str, default: Path | None = None, *, required: bool = False) -> Path | None:
    """Path setting from [paths]; ~ is expanded. Raises SystemExit if required and unset."""
    raw = _raw(key)
    if raw:
        return Path(raw).expanduser()
    if default is not None:
        return default
    if required:
        raise SystemExit(
            f"Setting '{key}' is missing. Add it under [paths] in config.ini "
            "(see config.example)."
        )
    return None


def get_list(key: str, section: str = "scan") -> list[str]:
    """Comma-separated setting as a list of stripped, non-empty strings (~ expanded)."""
    raw = _raw(key, section)
    return [os.path.expanduser(s.strip()) for s in raw.split(",") if s.strip()]


# Standard macOS locations, used when the config does not override them.
def media_root() -> Path:
    """Apple Music media folder (the one holding Music/)."""
    return get_path("media_root", Path.home() / "Music" / "iTunes" / "iTunes Media")


def music_library() -> Path:
    """Apple Music managed audio folder."""
    return get_path("music_library", media_root() / "Music")


def rekordbox_xml() -> Path:
    return get_path("rekordbox_xml", Path.home() / "Music" / "rekordbox" / "rekordbox.xml")


def quarantine_dir() -> Path:
    return get_path("quarantine_dir", Path.home() / "Music" / "Dedupe_Quarantine")


def downloads_dir() -> Path:
    return get_path("downloads_dir", Path.home() / "Downloads")


def music_root() -> Path:
    return get_path("music_root", Path.home() / "Music")


def output_dir() -> Path:
    """Where scripts write their CSV/JSON/summary reports."""
    p = get_path("output_dir", Path.cwd() / "output")
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise SystemExit(f"Cannot create output_dir {p}: {e}. Check config.ini.") from e
    return p


def loose_tracks_dir() -> Path:
    """A folder of audio kept outside the Apple Music library. No default: must be set."""
    return get_path("loose_tracks_dir", required=True)
