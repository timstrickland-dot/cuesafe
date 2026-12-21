"""
Safety tests from the pre-commit reviews. Every test uses temporary folders and a
temporary config.ini, so nothing outside pytest's tmp_path is read or written.
"""
from __future__ import annotations

import builtins
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from music_dedupe import config
from music_dedupe import __main__ as cli
from music_dedupe import rekordbox
from music_dedupe.apply_rekordbox_relink import run_apply_rekordbox_relink

import recover_from_quarantine

AUDIO = b"ID3" + bytes(range(256)) * 64  # same bytes = exact duplicate


def _xml(tracks: list[Path]) -> str:
    rows = "".join(
        f'<TRACK TrackID="{i}" Name="t{i}" Artist="a" Location="file://localhost{p}"/>'
        for i, p in enumerate(tracks, start=1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><DJ_PLAYLISTS Version="1.0.0">'
        f'<COLLECTION Entries="{len(tracks)}">{rows}</COLLECTION></DJ_PLAYLISTS>'
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Temporary library, quarantine, output folder, rekordbox XML and config.ini."""
    media = tmp_path / "media"
    library = media / "Music"
    library.mkdir(parents=True)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    out = tmp_path / "out"
    quarantine = tmp_path / "quarantine"

    scan = tmp_path / "scan"
    (scan / "a").mkdir(parents=True)
    (scan / "b").mkdir(parents=True)
    keep = scan / "a" / "song.mp3"
    extra = scan / "b" / "song.mp3"
    keep.write_bytes(AUDIO)
    extra.write_bytes(AUDIO)

    unrelated = library / "other.mp3"
    unrelated.write_bytes(b"other")
    xml = tmp_path / "rekordbox.xml"
    xml.write_text(_xml([unrelated]), encoding="utf-8")

    ini = tmp_path / "config.ini"
    ini.write_text(
        "[paths]\n"
        f"media_root = {media}\n"
        f"output_dir = {out}\n"
        f"quarantine_dir = {quarantine}\n"
        f"downloads_dir = {downloads}\n"
        f"rekordbox_xml = {tmp_path / 'not_there.xml'}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CUESAFE_CONFIG", str(ini))
    monkeypatch.setattr(config, "_cache", None)
    # Never fall back to a real rekordbox export on this machine.
    monkeypatch.setattr(rekordbox, "DEFAULT_REKORDBOX_XML", tmp_path / "not_there.xml")
    monkeypatch.setattr(rekordbox, "FALLBACK_REKORDBOX_XML", tmp_path / "not_there_either.xml")
    monkeypatch.chdir(tmp_path)
    return SimpleNamespace(
        tmp=tmp_path, scan=scan, keep=keep, extra=extra, xml=xml, out=out,
        quarantine=quarantine, downloads=downloads, library=library,
    )


def run_cli(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["cuesafe", *args])
    try:
        cli.main()
    except SystemExit as e:
        return int(e.code or 0)
    return 0


def feed_input(monkeypatch, answers: list[str]) -> None:
    """Answer input() prompts in order; EOFError once the answers run out."""
    it = iter(answers)

    def fake_input(prompt: str = "") -> str:
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(builtins, "input", fake_input)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)


def untouched(e) -> bool:
    return e.keep.read_bytes() == AUDIO and e.extra.read_bytes() == AUDIO and not e.quarantine.exists()


# 1. Missing, unreadable or switched-off rekordbox XML refuses every mode that moves audio
def _downloads_plan(e) -> Path:
    src = e.downloads / "song.mp3"
    src.write_bytes(AUDIO)
    plan = e.tmp / "plan.json"
    plan.write_text(json.dumps({"downloads_cleanup": [
        {"download_path": str(src), "library_version": str(e.keep), "safe_to_remove": True}
    ]}), encoding="utf-8")
    return plan


@pytest.mark.parametrize("problem", ["missing", "unreadable", "not_rekordbox", "no_rekordbox_flag"])
@pytest.mark.parametrize("mode", ["interactive", "auto_safe", "downloads_apply"])
def test_moves_refused_without_readable_rekordbox_xml(env, monkeypatch, problem, mode):
    feed_input(monkeypatch, ["DELETE", "y", "y"])
    if problem == "missing":
        xml_args = ["--rekordbox-xml", str(env.tmp / "nope.xml")]
    elif problem == "unreadable":
        bad = env.tmp / "bad.xml"
        bad.write_text("<DJ_PLAYLISTS><COLLECTION>", encoding="utf-8")
        xml_args = ["--rekordbox-xml", str(bad)]
    elif problem == "not_rekordbox":
        other = env.tmp / "other.xml"
        other.write_text("<plist><dict/></plist>", encoding="utf-8")
        xml_args = ["--rekordbox-xml", str(other)]
    else:
        xml_args = ["--no-rekordbox"]

    if mode == "downloads_apply":
        plan = _downloads_plan(env)
        code = run_cli(monkeypatch, "--apply-downloads-cleanup-plan", str(plan), "--apply", *xml_args)
        assert (env.downloads / "song.mp3").read_bytes() == AUDIO
    else:
        flag = "--interactive" if mode == "interactive" else "--auto-safe"
        code = run_cli(monkeypatch, "--root", str(env.scan), "--skip-acoustic", flag, *xml_args)
    assert code != 0
    assert untouched(env)


# 2. --auto-safe --delete fails before any scanning
def test_auto_safe_delete_fails_before_scan(env, monkeypatch):
    def boom(**kwargs):
        raise AssertionError("scan must not run")

    monkeypatch.setattr(cli, "run_scan", boom)
    code = run_cli(monkeypatch, "--root", str(env.scan), "--auto-safe", "--delete",
                   "--rekordbox-xml", str(env.xml))
    assert code == 2
    assert untouched(env)
    assert not env.out.exists()


# 3. A blank answer or "n" changes nothing
@pytest.mark.parametrize("answer", ["", "n"])
@pytest.mark.parametrize("delete", [False, True])
def test_blank_or_n_changes_nothing(env, monkeypatch, answer, delete):
    answers = (["DELETE"] if delete else []) + [answer]
    feed_input(monkeypatch, answers)
    args = ["--root", str(env.scan), "--skip-acoustic", "--interactive", "--rekordbox-xml", str(env.xml)]
    if delete:
        args.append("--delete")
    assert run_cli(monkeypatch, *args) == 0
    assert untouched(env)


# 4. Interactive mode fails closed
def test_interactive_fails_closed(env, monkeypatch):
    base = ["--root", str(env.scan), "--skip-acoustic", "--interactive", "--rekordbox-xml", str(env.xml)]

    # End of input on the first prompt: nothing happens.
    feed_input(monkeypatch, [])
    run_cli(monkeypatch, *base)
    assert untouched(env)

    # Delete session not confirmed with the exact word DELETE: nothing happens, even with a yes.
    for word in ["", "yes", "delete", "y"]:
        feed_input(monkeypatch, [word, "y"])
        run_cli(monkeypatch, *base, "--delete", "--overwrite")
        assert untouched(env)

    # No terminal: nothing happens.
    feed_input(monkeypatch, ["DELETE", "y"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    run_cli(monkeypatch, *base, "--delete", "--overwrite")
    assert untouched(env)

    # Control: typed DELETE plus a per-group yes does delete exactly one extra copy.
    feed_input(monkeypatch, ["DELETE", "y"])
    run_cli(monkeypatch, *base, "--delete", "--overwrite")
    remaining = [p for p in (env.keep, env.extra) if p.exists()]
    assert len(remaining) == 1 and remaining[0].read_bytes() == AUDIO
    assert not env.quarantine.exists()


# Relink fixtures: a broken track and a map pointing at a real file
def _relink_setup(e) -> tuple[Path, Path, bytes]:
    broken = e.tmp / "gone" / "song.mp3"
    e.xml.write_text(_xml([broken]), encoding="utf-8")
    relink_map = e.tmp / "map.json"
    relink_map.write_text(json.dumps({"relink_map": [{"track_id": "1", "new_path": str(e.keep)}]}),
                          encoding="utf-8")
    return e.xml, relink_map, e.xml.read_bytes()


# 5. Output = input is refused in the CLI and the helper, including relative paths and symlinks
def test_same_path_refused_cli_and_helper(env, monkeypatch):
    xml, relink_map, original = _relink_setup(env)
    link = env.tmp / "link.xml"
    link.symlink_to(xml)

    for out in [xml, Path("rekordbox.xml"), link]:  # absolute, relative (cwd is tmp), symlink
        code = run_cli(monkeypatch, "--apply-rekordbox-relink-map", str(relink_map),
                       "--rekordbox-xml", str(xml), "--relinked-xml-output", str(out), "--overwrite")
        assert code != 0
        with pytest.raises(SystemExit):
            run_apply_rekordbox_relink(relink_map, xml, out, dry_run=False, overwrite=True)
        with pytest.raises(SystemExit):
            run_apply_rekordbox_relink(relink_map, link, Path("rekordbox.xml"), dry_run=False, overwrite=True)
        assert xml.read_bytes() == original

    code = run_cli(monkeypatch, "--repair-rekordbox", "--yes", "--rekordbox-xml", str(xml),
                   "--relinked-xml-output", str(link), "--overwrite")
    assert code != 0
    assert xml.read_bytes() == original


# 6. An existing output is refused without --overwrite; with it, only the output changes
def test_existing_output_needs_overwrite(env, monkeypatch, capsys):
    xml, relink_map, original = _relink_setup(env)
    out = env.tmp / "relinked.xml"
    out.write_text("keep me", encoding="utf-8")

    code = run_cli(monkeypatch, "--apply-rekordbox-relink-map", str(relink_map),
                   "--rekordbox-xml", str(xml), "--relinked-xml-output", str(out))
    assert code != 0
    assert "--overwrite" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_apply_rekordbox_relink(relink_map, xml, out, dry_run=False)
    assert out.read_text(encoding="utf-8") == "keep me"

    code = run_cli(monkeypatch, "--apply-rekordbox-relink-map", str(relink_map),
                   "--rekordbox-xml", str(xml), "--relinked-xml-output", str(out), "--overwrite")
    assert code == 0
    assert "file://localhost" + str(env.keep) in out.read_text(encoding="utf-8")
    assert xml.read_bytes() == original


# 7. Report paths you type are never overwritten without --overwrite; defaults go to output_dir
def test_explicit_report_paths_preserved(env, monkeypatch):
    report = env.tmp / "my_report.json"
    report.write_text("mine", encoding="utf-8")
    missing = env.tmp / "my_missing.json"
    missing.write_text("mine too", encoding="utf-8")

    assert run_cli(monkeypatch, "--root", str(env.scan), "--skip-acoustic", "--no-rekordbox",
                   "--output", str(report)) != 0
    assert report.read_text(encoding="utf-8") == "mine"
    assert run_cli(monkeypatch, "--export-rekordbox-missing-files", str(missing),
                   "--rekordbox-xml", str(env.xml)) != 0
    assert missing.read_text(encoding="utf-8") == "mine too"

    # Default report lands in output_dir, not the current folder.
    assert run_cli(monkeypatch, "--root", str(env.scan), "--skip-acoustic", "--no-rekordbox") == 0
    assert (env.out / "duplicate_report.json").is_file()
    assert not (env.tmp / "duplicate_report.json").exists()

    # With --overwrite the typed path is replaced.
    assert run_cli(monkeypatch, "--root", str(env.scan), "--skip-acoustic", "--no-rekordbox",
                   "--output", str(report), "--overwrite") == 0
    assert report.read_text(encoding="utf-8") != "mine"


# 8. Dry runs change nothing
def test_dry_runs_change_nothing(env, monkeypatch):
    feed_input(monkeypatch, ["y"])
    # Interactive and auto-safe dry runs.
    run_cli(monkeypatch, "--root", str(env.scan), "--skip-acoustic", "--interactive", "--dry-run",
            "--rekordbox-xml", str(env.xml))
    run_cli(monkeypatch, "--root", str(env.scan), "--skip-acoustic", "--auto-safe", "--dry-run",
            "--rekordbox-xml", str(env.xml), "--overwrite")
    assert untouched(env)

    # Downloads cleanup without --apply.
    plan = _downloads_plan(env)
    assert run_cli(monkeypatch, "--apply-downloads-cleanup-plan", str(plan),
                   "--rekordbox-xml", str(env.xml)) == 0
    assert (env.downloads / "song.mp3").read_bytes() == AUDIO
    assert not env.quarantine.exists()

    # Recovery without --apply.
    env.quarantine.mkdir()
    lost = env.quarantine / "lost.mp3"
    lost.write_bytes(b"only copy")
    recovered = env.tmp / "recovered"
    recover_from_quarantine.main(["--quarantine", str(env.quarantine), "--music-root", str(env.library),
                                  "--recovered", str(recovered)])
    assert lost.read_bytes() == b"only copy"
    assert not recovered.exists()

    # Relink apply and repair in dry-run mode write no XML.
    xml, relink_map, original = _relink_setup(env)
    out = env.tmp / "relinked.xml"
    run_cli(monkeypatch, "--apply-rekordbox-relink-map", str(relink_map), "--rekordbox-xml", str(xml),
            "--relinked-xml-output", str(out), "--dry-run")
    assert not out.exists()
    assert xml.read_bytes() == original


# Re-review 1: the strict loader needs a DJ_PLAYLISTS root, not just any COLLECTION
def test_strict_loader_requires_dj_playlists_root(env, monkeypatch):
    fake = env.tmp / "fake.xml"
    fake.write_text(
        '<?xml version="1.0"?><NOT_REKORDBOX><COLLECTION>'
        f'<TRACK TrackID="1" Location="file://localhost{env.library / "other.mp3"}"/>'
        "</COLLECTION></NOT_REKORDBOX>",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        rekordbox.load_paths_strict(fake)
    feed_input(monkeypatch, ["y"])
    code = run_cli(monkeypatch, "--root", str(env.scan), "--skip-acoustic", "--auto-safe",
                   "--rekordbox-xml", str(fake))
    assert code != 0
    assert untouched(env)
    # The real export still loads.
    paths, found = rekordbox.load_paths_strict(env.xml)
    assert found == env.xml.resolve() and len(paths) == 1


# Re-review 2: recovery --apply needs the XML and never moves a file rekordbox still uses
def test_recover_apply_skips_rekordbox_files(env, monkeypatch):
    env.quarantine.mkdir()
    used = env.quarantine / "used.mp3"
    used.write_bytes(b"rekordbox points here")
    lost = env.quarantine / "lost.mp3"
    lost.write_bytes(b"only copy")
    env.xml.write_text(_xml([used]), encoding="utf-8")
    recovered = env.tmp / "recovered"
    base = ["--quarantine", str(env.quarantine), "--music-root", str(env.library),
            "--recovered", str(recovered)]

    # --apply without a readable XML refuses and moves nothing.
    with pytest.raises(SystemExit):
        recover_from_quarantine.main(base + ["--apply", "--rekordbox-xml", str(env.tmp / "nope.xml")])
    assert used.is_file() and lost.is_file() and not recovered.exists()

    # With the XML: the referenced file stays, the other one is restored.
    recover_from_quarantine.main(base + ["--apply", "--rekordbox-xml", str(env.xml)])
    assert used.read_bytes() == b"rekordbox points here"
    assert not lost.exists()
    assert (recovered / "lost.mp3").read_bytes() == b"only copy"


# Re-review 3: run_auto_safe itself refuses permanent delete, whatever the caller
def test_run_auto_safe_refuses_permanent_delete(env):
    from music_dedupe.auto_safe import run_auto_safe
    from music_dedupe.main import run_scan

    groups = run_scan(root=env.scan, output_json=env.tmp / "r.json", skip_acoustic=True,
                      workers=1, rekordbox_paths=set())
    assert groups, "fixture should contain a duplicate group"
    for dry in (False, True):
        with pytest.raises(SystemExit):
            run_auto_safe(groups, rekordbox_paths={"/unrelated"}, dry_run=dry, permanent_delete=True)
        assert untouched(env)
    # Control: without permanent_delete the same groups are quarantined, not deleted.
    run_auto_safe(groups, rekordbox_paths={"/unrelated"}, dry_run=False, permanent_delete=False)
    assert sum(p.exists() for p in (env.keep, env.extra)) == 1
    assert len(list(env.quarantine.iterdir())) == 1


# Re-review 4: --m3u never replaces an existing file without --overwrite
def test_m3u_refuses_existing_file(env, monkeypatch):
    import runpy

    env.xml.write_text(
        '<?xml version="1.0"?><DJ_PLAYLISTS><COLLECTION>'
        f'<TRACK TrackID="1" Name="t" Artist="a" Location="file://localhost{env.keep}"/>'
        '</COLLECTION><PLAYLISTS><NODE Type="0" Name="ROOT"><NODE Type="0" Name="My Folder">'
        '<NODE Type="1" Name="P" KeyType="0"><TRACK Key="1"/></NODE></NODE></NODE></PLAYLISTS>'
        "</DJ_PLAYLISTS>",
        encoding="utf-8",
    )
    m3u = env.tmp / "mine.m3u"
    m3u.write_text("my playlist", encoding="utf-8")
    script = str(Path(__file__).resolve().parents[1] / "scripts" / "rekordbox_tracks_only_in_playlist_folder.py")

    monkeypatch.setattr(sys, "argv", ["x", str(env.xml), "--folder", "My Folder", "--m3u", str(m3u)])
    with pytest.raises(SystemExit) as e:
        runpy.run_path(script, run_name="__main__")
    assert e.value.code not in (0, None)
    assert m3u.read_text(encoding="utf-8") == "my playlist"

    monkeypatch.setattr(sys, "argv", ["x", str(env.xml), "--folder", "My Folder", "--m3u", str(m3u),
                                      "--overwrite"])
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as ex:
        assert ex.code in (0, None)
    assert str(env.keep) in m3u.read_text(encoding="utf-8")


# Final gap: no output may resolve to an input XML, even with --overwrite
@pytest.mark.parametrize("flag", [
    "--export-rekordbox-missing-files",
    "--export-rekordbox-relink-map",
    "--export-rekordbox-downloads-tracks",
    "--export-rekordbox-downloads-tracks-with-library-match",
    "--output",
    "--export-cleanup-candidates",
    "--export-downloads-cleanup-plan",
])
@pytest.mark.parametrize("via", ["same_path", "symlink", "configured_xml"])
def test_report_never_replaces_input_xml(env, monkeypatch, flag, via):
    original = env.xml.read_bytes()
    target = env.xml
    if via == "symlink":
        target = env.tmp / "alias.xml"
        target.symlink_to(env.xml)
    if via == "configured_xml":
        # The report path is the XML from config.ini, while a different XML is passed in.
        other = env.tmp / "other_export.xml"
        other.write_text(_xml([env.keep]), encoding="utf-8")
        ini = env.tmp / "config.ini"
        ini.write_text(ini.read_text(encoding="utf-8").replace(
            str(env.tmp / "not_there.xml"), str(env.xml)), encoding="utf-8")
        monkeypatch.setattr(config, "_cache", None)
        xml_arg = other
    else:
        xml_arg = env.xml

    if flag in ("--output", "--export-cleanup-candidates", "--export-downloads-cleanup-plan"):
        args = ["--root", str(env.scan), "--skip-acoustic", "--rekordbox-xml", str(xml_arg), flag, str(target)]
    else:
        args = [flag, str(target), "--rekordbox-xml", str(xml_arg)]
    code = run_cli(monkeypatch, *args, "--overwrite")
    assert code != 0
    assert env.xml.read_bytes() == original


def test_relinked_xml_and_map_never_replace_inputs(env, monkeypatch):
    xml, relink_map, original = _relink_setup(env)
    map_bytes = relink_map.read_bytes()
    # Relinked XML onto the relink map it reads.
    assert run_cli(monkeypatch, "--apply-rekordbox-relink-map", str(relink_map), "--rekordbox-xml", str(xml),
                   "--relinked-xml-output", str(relink_map), "--overwrite") != 0
    with pytest.raises(SystemExit):
        run_apply_rekordbox_relink(relink_map, xml, relink_map, dry_run=False, overwrite=True)
    assert relink_map.read_bytes() == map_bytes and xml.read_bytes() == original
    # Repair's relink map onto the input XML (helper level).
    from music_dedupe.repair_rekordbox import run_repair_rekordbox
    with pytest.raises(SystemExit):
        run_repair_rekordbox(xml, xml, env.tmp / "new.xml", workers=1, yes=True,
                             dry_run_only=False, overwrite=True)
    assert xml.read_bytes() == original


@pytest.mark.parametrize("via", ["same_path", "symlink", "configured_xml"])
def test_m3u_never_replaces_input_xml(env, monkeypatch, via):
    import runpy

    env.xml.write_text(
        '<?xml version="1.0"?><DJ_PLAYLISTS><COLLECTION>'
        f'<TRACK TrackID="1" Name="t" Artist="a" Location="file://localhost{env.keep}"/>'
        '</COLLECTION><PLAYLISTS><NODE Type="0" Name="ROOT"><NODE Type="0" Name="My Folder">'
        '<NODE Type="1" Name="P" KeyType="0"><TRACK Key="1"/></NODE></NODE></NODE></PLAYLISTS>'
        "</DJ_PLAYLISTS>",
        encoding="utf-8",
    )
    original = env.xml.read_bytes()
    xml_arg, target = env.xml, env.xml
    if via == "symlink":
        target = env.tmp / "alias.xml"
        target.symlink_to(env.xml)
    if via == "configured_xml":
        xml_arg = env.tmp / "copy.xml"
        xml_arg.write_bytes(original)
        ini = env.tmp / "config.ini"
        ini.write_text(ini.read_text(encoding="utf-8").replace(
            str(env.tmp / "not_there.xml"), str(env.xml)), encoding="utf-8")
        monkeypatch.setattr(config, "_cache", None)
    script = str(Path(__file__).resolve().parents[1] / "scripts" / "rekordbox_tracks_only_in_playlist_folder.py")
    monkeypatch.setattr(sys, "argv", ["x", str(xml_arg), "--folder", "My Folder", "--m3u", str(target),
                                      "--overwrite"])
    with pytest.raises(SystemExit) as e:
        runpy.run_path(script, run_name="__main__")
    assert e.value.code not in (0, None)
    assert env.xml.read_bytes() == original
