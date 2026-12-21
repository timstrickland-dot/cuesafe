"""Tests for optional multi-token CLI aliases (repair rekordbox, export relink-map)."""

from music_dedupe.__main__ import _rewrite_argv_subcommands


def test_repair_rekordbox_two_words() -> None:
    argv = ["music-dedupe", "repair", "rekordbox", "--dry-run"]
    _rewrite_argv_subcommands(argv)
    assert argv == ["music-dedupe", "--repair-rekordbox", "--dry-run"]


def test_repair_rekordbox_legacy_token() -> None:
    argv = ["music-dedupe", "repair-rekordbox"]
    _rewrite_argv_subcommands(argv)
    assert argv == ["music-dedupe", "--repair-rekordbox"]


def test_export_relink_map_no_file() -> None:
    argv = ["music-dedupe", "export", "relink-map", "--workers", "2"]
    _rewrite_argv_subcommands(argv)
    assert argv == ["music-dedupe", "--export-rekordbox-relink-map", "--workers", "2"]


def test_export_relink_map_with_outfile() -> None:
    argv = ["music-dedupe", "export", "relink-map", "custom.json"]
    _rewrite_argv_subcommands(argv)
    assert argv == ["music-dedupe", "--export-rekordbox-relink-map", "custom.json"]


def test_no_rewrite_when_unrelated() -> None:
    argv = ["music-dedupe", "--root", "/tmp"]
    _rewrite_argv_subcommands(argv)
    assert argv == ["music-dedupe", "--root", "/tmp"]
