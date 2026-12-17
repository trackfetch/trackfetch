# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sys
import time

import pytest

from trackfetch import bridge
from trackfetch.cli import build_parser
from trackfetch.config_pkg.constants import METADATA_PROVIDERS
from trackfetch.core import pipeline


@pytest.fixture
def stub_process(monkeypatch):
    state = {"statuses": {}, "calls": [], "sleeps": []}

    def fake_process_song(ctx, artist, title):
        state["calls"].append((artist, title))
        print("pipeline stdout noise")
        print("pipeline stderr noise", file=sys.stderr)
        return state["statuses"].get((artist, title), (True, "downloaded"))

    monkeypatch.setattr(pipeline, "process_song", fake_process_song)
    monkeypatch.setattr(time, "sleep", state["sleeps"].append)
    return state


def test_event_order_statuses_and_logs(tmp_path, stub_process):
    out = tmp_path / "out"
    out.mkdir()
    (out / "done.txt").write_text("Done - Track\n", encoding="utf-8")
    stub_process["statuses"].update(
        {
            ("Skip", "Exists"): (True, "exists"),
            ("Good", "One"): (True, "downloaded"),
            ("Bad", "One"): (False, "yt-dlp download failed"),
        }
    )
    events = []

    result = bridge.run(
        {
            "output": str(out),
            "delay": 0,
            "lyrics_enabled": False,
            "cache_enabled": False,
            "metadata_sources": "none",
        },
        [
            "Done - Track",
            "Skip - Exists",
            "Good - One",
            "Bad - One",
        ],
        events.append,
    )

    assert [event["type"] for event in events[:1]] == ["started"]
    assert events[0] == {"type": "started", "total": 4}

    track_events = [event for event in events if event["type"].startswith("track_")]
    assert [event["type"] for event in track_events] == [
        "track_started",
        "track_finished",
        "track_started",
        "track_finished",
        "track_started",
        "track_finished",
        "track_started",
        "track_finished",
    ]
    assert [
        (e["index"], e["status"], e["reason"])
        for e in track_events
        if e["type"] == "track_finished"
    ] == [
        (1, "skipped", "already_done"),
        (2, "skipped", "exists"),
        (3, "success", "downloaded"),
        (4, "failed", "yt-dlp download failed"),
    ]
    assert track_events[0] == {
        "type": "track_started",
        "index": 1,
        "total": 4,
        "artist": "Done",
        "title": "Track",
        "song": "Done - Track",
    }
    assert events[-1] == {
        "type": "finished",
        "success": 1,
        "skipped": 2,
        "failed": 1,
        "total": 4,
        "done_file": str(out / "done.txt"),
        "failed_file": str(out / "failed.txt"),
        "cancelled": False,
    }
    assert result == {
        "success": 1,
        "skipped": 2,
        "failed": 1,
        "total": 4,
        "done_file": str(out / "done.txt"),
        "failed_file": str(out / "failed.txt"),
        "cancelled": False,
    }
    assert stub_process["calls"] == [
        ("Skip", "Exists"),
        ("Good", "One"),
        ("Bad", "One"),
    ]
    assert (out / "done.txt").read_text(encoding="utf-8").splitlines() == [
        "Done - Track",
        "Skip - Exists",
        "Good - One",
    ]
    assert (out / "failed.txt").read_text(encoding="utf-8") == (
        "Bad - One | yt-dlp download failed\n"
    )


def test_pairs_and_objects_are_accepted(tmp_path, stub_process):
    result = bridge.run(
        {"output": str(tmp_path / "o"), "lyrics_enabled": False, "metadata_sources": "none"},
        ["A - One", ("B", "Two"), {"artist": "C", "title": "Three"}, {"song": "D - Four"}],
        None,
    )

    assert result["success"] == 4
    assert stub_process["calls"] == [("A", "One"), ("B", "Two"), ("C", "Three"), ("D", "Four")]


def test_no_logs_ignores_and_skips_done_files(tmp_path, stub_process):
    out = tmp_path / "out"
    out.mkdir()
    done = out / "done.txt"
    done.write_text("A - One\n", encoding="utf-8")
    events = []

    result = bridge.run(
        {
            "output": str(out),
            "no_logs": True,
            "lyrics_enabled": False,
            "metadata_sources": "none",
        },
        ["A - One"],
        events.append,
    )

    assert result["success"] == 1
    assert result["done_file"] is None
    assert result["failed_file"] is None
    assert done.read_text(encoding="utf-8") == "A - One\n"
    assert not (out / "failed.txt").exists()
    assert stub_process["calls"] == [("A", "One")]
    assert events[-1]["done_file"] is None


def test_cancel_between_tracks_sets_counter_and_skips_remaining(tmp_path, stub_process):
    import threading

    cancel = threading.Event()
    events = []

    def emit(event):
        events.append(event)

        if event["type"] == "track_finished" and event["index"] == 2:
            cancel.set()

    result = bridge.run(
        {
            "output": str(tmp_path / "o"),
            "delay": 5,
            "lyrics_enabled": False,
            "metadata_sources": "none",
        },
        ["A - 1", "A - 2", "A - 3", "A - 4"],
        emit,
        cancel=cancel,
    )

    assert result["cancelled"] is True
    assert result["success"] == 2
    assert result["skipped"] == 0
    assert result["failed"] == 0
    assert result["total"] == 4
    assert stub_process["calls"] == [("A", "1"), ("A", "2")]
    assert len([e for e in events if e["type"] == "track_started"]) == 2
    assert events[-1]["type"] == "finished"
    assert events[-1]["cancelled"] is True
    assert stub_process["sleeps"] == [5]


def test_cancel_before_start_runs_no_tracks(tmp_path, stub_process):
    import threading

    cancel = threading.Event()
    cancel.set()
    events = []

    result = bridge.run(
        {"output": str(tmp_path / "o"), "lyrics_enabled": False, "metadata_sources": "none"},
        ["A - 1"],
        events.append,
        cancel=cancel,
    )

    assert result["cancelled"] is True
    assert result["success"] == 0
    assert stub_process["calls"] == []
    assert [event["type"] for event in events] == ["started", "finished"]


def test_internal_stdout_and_stderr_are_suppressed(tmp_path, stub_process, capsys):
    bridge.run(
        {
            "output": str(tmp_path / "o"),
            "lyrics_enabled": False,
            "metadata_sources": "none",
        },
        ["A - One"],
        lambda event: None,
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_config_schema_covers_every_config_key():
    parser = build_parser()
    excluded = {
        "help",
        "version",
        "config",
        "inputs",
        "track",
        "list_sources",
        "update_yt_dlp",
    }
    expected = {action.dest for action in parser._actions if action.dest not in excluded}
    expected.add("input")

    for name in METADATA_PROVIDERS:
        expected.add(f"{name}_enabled")
        expected.add(f"{name}_min_interval")

    expected.add("itunes_country")

    schema = bridge.config_schema()
    assert set(schema["keys"]) == expected

    for key, descriptor in schema["keys"].items():
        assert key
        assert {"type", "default", "group", "description"} <= set(descriptor)
        json.dumps(descriptor)


def test_schema_marks_secret_and_validates_unknown_and_bad_values():
    schema = bridge.config_schema()["keys"]
    assert schema["spotify_client_secret"]["secret"] is True

    with pytest.raises(ValueError, match="Unknown config key"):
        bridge.validate_config({"nope": 1})

    with pytest.raises(ValueError, match="Unknown value for 'format'"):
        bridge.validate_config({"format": "flac"})

    with pytest.raises(ValueError, match="audio_quality"):
        bridge.validate_config({"audio_quality": 10})

    with pytest.raises(ValueError, match="Unknown music source"):
        bridge.validate_config({"music_sources": "nope"})


def test_config_values_are_validated_and_normalised():
    normalized = bridge.validate_config(
        {
            "format": "OPUS",
            "audio_quality": "3",
            "title_only": "true",
            "delay": "0.5",
            "provider_opt": ["itunes.country=ua"],
        }
    )

    assert normalized["format"] == "opus"
    assert normalized["audio_quality"] == 3
    assert normalized["title_only"] is True
    assert normalized["delay"] == 0.5
    assert normalized["provider_opt"] == ["itunes.country=ua"]
