from __future__ import annotations

import os
from pathlib import Path

import pytest

from music_dedupe.rekordbox import (
    normalize_path,
    normalize_path_for_compare,
    normalize_rekordbox_path,
)
from music_dedupe.rekordbox_relink_export import _normalize_filename_key
from music_dedupe.removal_validation import (
    SKIP_INSUFFICIENT,
    prepare_removal_at_execution,
)


def test_normalize_rekordbox_path_file_url_localhost(tmp_path: Path) -> None:
    f = tmp_path / "test.mp3"
    f.write_bytes(b"\x00")
    url = f"file://localhost{f}"
    got = normalize_rekordbox_path(url)
    assert got == normalize_path(str(f))


def test_normalize_path_for_compare_symlink_same_as_target(tmp_path: Path) -> None:
    target = tmp_path / "target.mp3"
    target.write_bytes(b"a")
    link = tmp_path / "link.mp3"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("cannot create symlink in this environment")
    assert normalize_path_for_compare(link) == normalize_path_for_compare(target)


def test_normalize_path_for_compare_dotdot_segments(tmp_path: Path) -> None:
    f = tmp_path / "f.mp3"
    f.write_bytes(b"b")
    sub = tmp_path / "sub"
    sub.mkdir()
    via_dotdot = sub / ".." / "f.mp3"
    assert normalize_path_for_compare(via_dotdot) == normalize_path_for_compare(f)


def test_normalize_filename_key_strips_duplicate_number_suffix() -> None:
    assert _normalize_filename_key("Track Name 2.mp3") == _normalize_filename_key("Track Name.mp3")
    assert _normalize_filename_key("Song 3.m4a") == _normalize_filename_key("Song.m4a")


def test_prepare_removal_at_execution_one_file_skips(tmp_path: Path) -> None:
    only = tmp_path / "only.mp3"
    only.write_bytes(b"x")
    group = {
        "group_id": 7,
        "recommended_to_keep": str(only),
        "files": [{"path": str(only), "in_rekordbox": False}],
    }
    prep = prepare_removal_at_execution(group, set())
    assert prep.ok is False
    assert prep.skip_reason == SKIP_INSUFFICIENT


def test_prepare_removal_at_execution_two_files_proceeds(tmp_path: Path) -> None:
    keeper = tmp_path / "keep.mp3"
    extra = tmp_path / "extra.mp3"
    keeper.write_bytes(b"a")
    extra.write_bytes(b"b")
    group = {
        "group_id": 8,
        "recommended_to_keep": str(keeper),
        "files": [
            {"path": str(keeper), "in_rekordbox": False},
            {"path": str(extra), "in_rekordbox": False},
        ],
    }
    prep = prepare_removal_at_execution(group, set())
    assert prep.ok is True
    assert prep.keeper == Path(os.path.realpath(keeper))
    assert prep.to_remove == [Path(os.path.realpath(extra))]
    assert prep.blocked == []
