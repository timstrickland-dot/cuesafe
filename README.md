# CueSafe

Scripts that keep a DJ's music library clean and gig-ready, and the plan for turning them into a Mac app.

## The problem

DJs juggle several apps: Beatport, Apple Music, Mixed In Key, rekordbox and USB keys. Over time they drift out of sync, and a library builds up broken file paths, duplicates, bad or missing tags and lost cue points. Cleaning that up by hand is slow, confusing and risky. My own library had 332 broken tracks and 510 duplicate library entries before I started.

## What the cleanup did for my library

These numbers come from cleaning up my own library. Some of that work used the scripts in this repo, and some used one-off scripts that are not included here.

- Consolidated about 1,000 tracks
- Fixed 293 broken links
- Merged 510 duplicate entries, shrinking the library by 17%
- Deleted no audio file without verifying it as a duplicate and approving it first

Every change followed the same steps: survey, plan, approve, back up, change, then verify.

## How it works

- **Duplicates are proven, not guessed:** files are matched by an exact content hash (SHA-256) and by acoustic fingerprint (Chromaprint), not just by title or file name. Acoustic matching only groups files whose fingerprints are identical, so it will not merge different edits or mixes, and it will not catch the same song encoded differently.
- **Never touches rekordbox's database:** the code reads rekordbox's XML export and, when it changes anything, writes a new XML file for rekordbox to import. It never writes over the input XML, and it refuses to replace an existing output file unless you pass `--overwrite`. The planned app will work the same way, so rekordbox makes every write.
- **Files rekordbox uses are protected:** every command that moves or deletes audio refuses to run without a readable rekordbox XML export, and never touches a file listed in it.
- **Files are quarantined, not deleted:** duplicate cleanup moves extra copies to a quarantine folder. Permanent deletion needs `--interactive --delete`, typing DELETE once, and a yes for each group. Every prompt defaults to No.
- **Local only:** your files never leave your computer.
- **No AI needed:** the core is ordinary code.

## Setup

Requires macOS and Python 3.9 or newer. From the repo folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
brew install chromaprint          # provides fpcalc, for acoustic fingerprints
cp config.example config.ini      # then edit the paths in config.ini
```

`config.ini` holds your own paths (Apple Music media folder, rekordbox XML export, quarantine folder, report folder). It is read from the folder you run from, from `~/.config/cuesafe/config.ini`, or from the path in the `CUESAFE_CONFIG` environment variable. It is kept out of git.

`loose_tracks_dir` (a folder of audio kept outside the Apple Music library) is required by the library scans in `scripts/`. They stop with a clear message if it is not set.

Run `source .venv/bin/activate` again in each new terminal before using the tools.

Export your collection from rekordbox first (File > Export Collection in xml format) and point `rekordbox_xml` at that file.

## Scripts

Run everything from the repo folder. Reports go to `output_dir` from your config (default `./output`). When you type an output path yourself (a report, the relinked XML or an `--m3u` playlist), the tools refuse to replace an existing file there unless you add `--overwrite`, and never replace an input file, even with `--overwrite`. This only covers files the tools write themselves, not shell redirects such as the `>` in the Apple Music step below.

**What each command can change**

| Can change | Commands |
|---|---|
| Only reads (writes reports) | `--dry-run` scans, every `--export-*` option, all of `scripts/` |
| Writes a new XML | `--apply-rekordbox-relink-map`, `--repair-rekordbox` |
| Moves audio to quarantine | `--interactive`, `--auto-safe`, `--apply-downloads-cleanup-plan --apply` |
| Moves audio out of quarantine | `recover_from_quarantine.py --apply` (skips files rekordbox uses) |
| Can delete audio | `--interactive --delete` only |

`--apply-downloads-cleanup-plan` and `recover_from_quarantine.py` are dry runs unless you add `--apply`.

**Duplicate finder (`music_dedupe` package)**

- `python3 -m music_dedupe --root ~/Music --dry-run`: scans a folder for duplicates and reports how many extra copies could be removed, without changing anything.
- `python3 -m music_dedupe --root ~/Music --interactive`: reviews each duplicate group and moves the extras you approve to quarantine.
- `python3 -m music_dedupe --root ~/Music --auto-safe`: moves extras to quarantine without asking, only for groups where every extra copy is outside the Apple Music library and none is used by rekordbox.
- `python3 -m music_dedupe --export-rekordbox-relink-map`: finds rekordbox tracks whose files are missing and suggests where each file is now (JSON).
- `python3 -m music_dedupe --repair-rekordbox`: builds that relink map, shows a dry run, then asks before writing a new, relinked copy of your rekordbox XML to import.
- `python3 -m music_dedupe --help`: lists all options, including Downloads cleanup plans and other exports.

**Recovery**

- `python3 recover_from_quarantine.py`: shows which quarantined files have no copy anywhere else in your music folder. Add `--apply` to move them back. `--apply` needs a readable rekordbox XML export and never moves a file rekordbox still points at. Never deletes.

**Library scans (`scripts/`)**

These only read your library and write reports to `output_dir`. Run them in this order:

- `python3 scripts/rekordbox_stabilization_scan.py`: checks rekordbox's XML for broken paths in your loose tracks folder and proposes relink targets in the Apple Music library.
- `python3 scripts/rekordbox_tracks_only_in_playlist_folder.py <rekordbox.xml> --folder "My Folder"`: lists tracks that appear only in playlists under one folder; add `--genre House` to filter or `--m3u output/my_folder.m3u` to save a playlist file for rekordbox.

The Apple Music path audit is a chain. The first step needs `output_dir` to exist; use the same folder you set in `config.ini` (here the default `./output`). The `>` redirect replaces any existing `phase2_music_path_inventory.jsonl` without asking; that is intended, since each run takes a fresh snapshot:

```bash
mkdir -p output
osascript -l JavaScript scripts/phase2_music_path_inventory.jxa > output/phase2_music_path_inventory.jsonl
```

- The two commands above dump the file path of every track in Apple Music.
- `python3 scripts/phase2_summarize_paths.py`: sorts that dump into inside the library, outside it, or in odd places such as Downloads or the Desktop.
- `python3 scripts/sync_pilots_from_classified.py`: turns that sorted list into the working list the next scripts read, keeping any batch notes from a previous run (the old list is backed up first).
- `python3 scripts/outside_media_full_basename_audit.py`: for tracks stored outside the Apple Music library, checks whether a copy also exists inside it.
- `python3 scripts/music_location_audit.py`: spot-checks a sample of those tracks against where Apple Music says they are.
- `python3 scripts/build_phase3_batch_plan.py`: turns the audit results into batches of up to 50 tracks to move into the library.

Tests: `python3 -m pytest tests`

## Status

These scripts are a working proof of concept, built for my own library. Back up your library and test on a copy before you run anything.

The planned next step is a native Mac app built in small stages, read-only features first:

- **Health scan:** finds missing files, duplicates, untagged tracks and unused files.
- **Review screen:** shows each problem in plain language for you to approve.
- **Fixes:** corrects tags, rebuilds playlists, and guides relinking and duplicate merging.
- **New-track intake:** takes a Beatport download through a duplicate check, Apple Music, Mixed In Key and rekordbox with cues intact.
- **Safety:** a backup before every change, undo, and checks afterward.

## How this was built

I built this with AI tools, with clear roles. I set the goals and the safety rules (work only through rekordbox's XML, fail closed when in doubt, quarantine instead of delete) and made every decision. Claude Code wrote and edited the code. A separate Claude planning assistant drafted the step-by-step plan and the prompts for each step. ChatGPT (Codex CLI) did independent review rounds.

Work went one step at a time, and I reviewed each result before the next step started. The code was copied from the scripts I used on my own library and scrubbed of personal data. Scripts that wrote to the rekordbox database were left out.

The reviews found real problems, each fixed with tests:

- With `--overwrite`, a report or playlist path could point at the input rekordbox XML and replace it. Outputs now can never land on an input file.
- Blocking permanent delete in auto-safe mode only worked in the command line. The block now lives inside the helper too.
- Restoring files from quarantine did not check the rekordbox XML, so it could move a file rekordbox still used. It now requires the XML and skips those files.
- Interactive prompts defaulted to Yes. They now default to No.

The test suite grew to 62 tests. The tests for the last fix were confirmed to fail with the guard switched off, so they test the guard itself.

## License

GPL-3.0-or-later. Copyright (C) 2026 Tim Strickland. See [LICENSE](LICENSE) for the full text. You can use, change and share this code, but if you distribute it or anything built from it, you must do so under the same license and make the source available.

That covers the code in this repo. It uses these separately licensed tools and libraries, which you install yourself:

- **Mutagen** (reads audio tags): GPL-2.0 or later
- **Chromaprint / fpcalc** (acoustic fingerprints): LGPL-2.1
- **FFmpeg** (GPL or LGPL, depending on the build): not required by this code, but pyacoustid can decode audio through it (via audioread) when Chromaprint's library and audioread are installed
- **tqdm** (progress bars): MPL-2.0 and MIT
- **pyacoustid**: MIT

All of these are compatible with GPL-3.0-or-later. Anyone who bundles them into a distributed app must also follow their licenses.

## Disclaimer

Not affiliated with or endorsed by Pioneer DJ or AlphaTheta. rekordbox is a trademark of its owner.
