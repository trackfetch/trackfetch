# SPDX-License-Identifier: GPL-3.0-or-later
import sys
import time
from pathlib import Path

from trackfetch import cli
from trackfetch.core import pipeline


def test_cli_output_is_unchanged(tmp_path, monkeypatch, capsys):
    workdir = tmp_path / "work"
    workdir.mkdir()
    out = tmp_path / "out"
    songs = tmp_path / "songs.txt"
    songs.write_text("A - One\nB - Two\n", encoding="utf-8")

    monkeypatch.chdir(workdir)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("TRACKFETCH_CONFIG", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(pipeline, "process_song", lambda ctx, a, t: (True, "downloaded"))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        sys,
        "argv",
        ["trackfetch", "--color", "never", "-o", str(out), str(songs)],
    )

    assert cli.main() == 0
    captured = capsys.readouterr()

    assert captured.err == ""
    assert captured.out == (
        "Found 2 songs\n"
        "Already completed: 0 (from done.txt)\n"
        f"Output: {out}\n"
        "Music sources: youtube, soundcloud\n"
        "Metadata sources: itunes\n"
        "YouTube artwork fallback: enabled\n"
        "Lyrics embedding: enabled (all formats)\n"
        "SoundCloud fallback: enabled (age-restricted YouTube only)\n"
        "SoundCloud ambiguity: ask on a terminal, otherwise skip\n"
        "\n"
        "============================================================\n"
        "[1/2]\n"
        "A - One\n"
        "\n"
        "============================================================\n"
        "[2/2]\n"
        "B - Two\n"
        "\n"
        "============================================================\n"
        "FINISHED\n"
        "SUCCESS: 2\n"
        "SKIPPED: 0\n"
        "FAILED: 0\n"
        f"DONE FILE: {out / 'done.txt'}\n"
        f"FAILED FILE: {out / 'failed.txt'}\n"
    )
