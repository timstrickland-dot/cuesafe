"""
Guards shared by every command that writes files or moves audio.

All of them fail closed: when in doubt they stop with a clear message instead of
writing, overwriting, moving or deleting anything.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


class UnsafeOperation(SystemExit):
    """Raised (as a SystemExit with code 2) when a guard refuses an operation."""

    def __init__(self, message: str) -> None:
        print(message, file=sys.stderr)
        super().__init__(2)
        self.message = message


def _real(p: Path) -> str:
    """Absolute, symlink-resolved path string (works for files that do not exist yet)."""
    return os.path.realpath(os.path.abspath(os.path.expanduser(str(p))))


def same_file(a: Path, b: Path) -> bool:
    """True if a and b name the same file, after relative paths, ~ and symlinks are resolved."""
    if _real(a) == _real(b):
        return True
    try:
        return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)
    except OSError:
        return False


def known_rekordbox_xmls(explicit: Path | None = None) -> list[Path]:
    """
    Every rekordbox XML this run might read: the one passed on the command line, the one in
    config.ini, and rekordbox's standard locations. Outputs may never land on any of them.
    """
    from music_dedupe import config, rekordbox

    out: list[Path] = []
    if explicit is not None:
        out.append(Path(explicit))
    configured = config.get_path("rekordbox_xml")
    if configured is not None:
        out.append(configured)
    out += [rekordbox.DEFAULT_REKORDBOX_XML, rekordbox.FALLBACK_REKORDBOX_XML]
    return out


def check_not_input(path: Path, inputs) -> None:
    """Refuse any output that resolves to an input file. --overwrite never overrides this."""
    for inp in inputs:
        if inp is not None and same_file(path, Path(inp)):
            raise UnsafeOperation(
                f"Refusing to write {path}: it is an input file ({inp}). "
                "--overwrite never replaces an input file. Choose a different output path."
            )


def check_xml_output(
    xml_in: Path, xml_out: Path, *, overwrite: bool, other_inputs=()
) -> None:
    """Refuse to write an XML over its own input or any other input, or over any existing file
    without --overwrite."""
    check_not_input(xml_out, other_inputs)
    if same_file(xml_in, xml_out):
        raise UnsafeOperation(
            f"Refusing to write {xml_out}: it is the input rekordbox XML ({xml_in}). "
            "Choose a different output path. The input XML is never overwritten."
        )
    if os.path.lexists(xml_out) and not overwrite:
        raise UnsafeOperation(
            f"Refusing to replace existing file {xml_out}. "
            "Choose a new output path, or pass --overwrite to replace it."
        )


def check_report_path(path: Path, *, explicit: bool, overwrite: bool, inputs=()) -> None:
    """Refuse any report path that is an input file (always), and an existing file at a path
    the user typed (unless --overwrite)."""
    check_not_input(path, inputs)
    if explicit and os.path.lexists(path) and not overwrite:
        raise UnsafeOperation(
            f"Refusing to overwrite existing file {path}. "
            "Choose a new path, or pass --overwrite to replace it."
        )
