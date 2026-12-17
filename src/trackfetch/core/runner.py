# SPDX-License-Identifier: GPL-3.0-or-later
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from ..config_pkg.config import build_source_config, format_source_list
from ..config_pkg.constants import (
    CACHE_FILENAME,
    DEFAULT_AUDIO_QUALITY,
    DEFAULT_DELAY,
    DEFAULT_FORMAT,
    LYRICS_MIN_INTERVAL,
    METADATA_PROVIDERS,
)
from ..config_pkg.settings import resolve_output
from ..core.files import append_line, read_done
from ..enums import MusicSource
from ..ui import colors
from .context import RunContext
from .dependencies import check_ffmpeg
from .inputs import (
    _create_output_directory,
    _deduplicate,
    _print_input_report,
    _read_songs,
    collect_sources,
)


@dataclass(frozen=True)
class RunSummary:
    code: int = 0
    success: int = 0
    skipped: int = 0
    failed: int = 0
    # force SystemExit even for exit code 0 (empty song list)
    exit: bool = False
    cancelled: bool = False


@dataclass
class SongLogs:
    done: set
    done_file: Path
    failed_file: Path


def format_summary(label_text, value, role):
    value_style = role if value else "muted"
    return f"{colors.paint(label_text, role, 'bold')} {colors.paint(value, value_style)}"


def run_songs(
    songs, logs: SongLogs, args, source_config, runtime, process_song, *, emit=None, cancel=None
):
    """Download every song, keeping done.txt/failed.txt in sync.

    ``process_song`` is passed in to avoid importing the pipeline eagerly.
    Optional ``emit`` receives progress events and ``cancel`` is a threading.Event
    checked between songs. With both omitted the behaviour and output are unchanged.
    """
    success = 0
    skipped = 0
    failed = 0
    cancelled = False
    total = len(songs)

    def notify(event):
        if emit is not None:
            emit(event)

    notify({"type": "started", "total": total})

    for number, (artist, title) in enumerate(songs, start=1):
        if cancel is not None and cancel.is_set():
            cancelled = True
            break

        song_key = f"{artist} - {title}"

        print()
        print(colors.frame("=" * 60))
        print(colors.progress(f"[{number}/{len(songs)}]"))
        print(colors.paint(song_key, "text", "bold"))

        base_event = {
            "index": number,
            "total": total,
            "artist": artist,
            "title": title,
        }
        notify({"type": "track_started", **base_event, "song": song_key})

        if song_key in logs.done:
            print(colors.skip("SKIP: already completed"))
            skipped += 1
            notify(
                {
                    "type": "track_finished",
                    **base_event,
                    "status": "skipped",
                    "reason": "already_done",
                }
            )
            continue

        ctx = RunContext(
            output=args.output,
            title_only=args.title_only,
            audio_format=args.format,
            audio_quality=args.audio_quality,
            source_config=source_config,
            runtime=runtime,
            lyrics_type=source_config.lyrics_type,
            input_artist=artist,
            input_title=title,
        )
        ok, reason = process_song(ctx, artist, title)

        if ok:
            if not args.no_logs:
                append_line(logs.done_file, song_key)

            logs.done.add(song_key)

            if reason == "exists":
                skipped += 1
                status = "skipped"
            else:
                success += 1
                status = "success"

        else:
            if not args.no_logs:
                append_line(logs.failed_file, f"{song_key} | {reason}")

            failed += 1
            status = "failed"

        notify(
            {
                "type": "track_finished",
                **base_event,
                "status": status,
                "reason": reason,
            }
        )

        if number < len(songs) and not (cancel is not None and cancel.is_set()):
            time.sleep(args.delay)

    print()
    print(colors.frame("=" * 60))
    print(colors.heading("FINISHED"))
    print(format_summary("SUCCESS:", success, "success"))
    print(format_summary("SKIPPED:", skipped, "skip"))
    print(format_summary("FAILED:", failed, "error"))

    if not args.no_logs:
        print(f"{colors.label('DONE FILE:')} {colors.muted(logs.done_file)}")
        print(f"{colors.label('FAILED FILE:')} {colors.muted(logs.failed_file)}")

    done_file = str(logs.done_file) if logs.done_file is not None else None
    failed_file = str(logs.failed_file) if logs.failed_file is not None else None
    notify(
        {
            "type": "finished",
            "success": success,
            "skipped": skipped,
            "failed": failed,
            "total": total,
            "done_file": done_file,
            "failed_file": failed_file,
            "cancelled": cancelled,
        }
    )

    return RunSummary(0, success, skipped, failed, cancelled=cancelled)


def _error(message):
    print(colors.error(f"ERROR: {message}"))
    return RunSummary(1)


def _dependency_error(problem):
    message, hint = problem
    print(colors.error(f"ERROR: {message}"), file=sys.stderr)
    print(hint, file=sys.stderr)
    return RunSummary(1)


def _apply_defaults(args, settings):
    if args.output is None:
        args.output = resolve_output(None, settings)

    if args.format is None:
        args.format = DEFAULT_FORMAT

    if args.audio_quality is None:
        args.audio_quality = DEFAULT_AUDIO_QUALITY

    if args.title_only is None:
        args.title_only = False

    if args.delay is None:
        args.delay = DEFAULT_DELAY

    if args.no_logs is None:
        args.no_logs = False


def _validate_delay(args):
    if not math.isfinite(args.delay):
        return f"Delay must be a finite number: {args.delay}"

    if args.delay < 0:
        return f"Delay must not be negative: {args.delay}"

    return None


def _soundcloud_status(source_config):
    trigger_labels = {
        "age": "age-restricted YouTube only",
        "blocked": "age restriction or YouTube login wall",
        "age-or-missing": "blocked, or no YouTube match",
        "any": "any failed YouTube search or download",
    }

    if source_config.primary_music_source == MusicSource.SOUNDCLOUD.value:
        return "primary" + (
            "; YouTube fallback on failure" if source_config.youtube_enabled else ""
        )

    return trigger_labels.get(
        source_config.soundcloud_trigger,
        source_config.soundcloud_trigger,
    )


def _print_settings(args, source_config, config_path):
    if config_path:
        print(f"{colors.label('Config:')} {config_path}")

    print(f"{colors.label('Output:')} {args.output}")

    print(
        f"{colors.label('Music sources:')} "
        + colors.accent(", ".join(source_config.music_sources) or "none")
    )
    print(
        f"{colors.label('Metadata sources:')} "
        + colors.accent(", ".join(source_config.metadata_sources) or "none")
    )
    print(
        f"{colors.label('YouTube artwork fallback:')} "
        + (colors.success("enabled") if source_config.youtube_enabled else colors.muted("disabled"))
    )
    print(
        f"{colors.label('Lyrics embedding:')} "
        + (
            colors.success("enabled (all formats)")
            if source_config.lyrics_enabled
            else colors.muted("disabled")
        )
    )
    print(
        f"{colors.label('SoundCloud fallback:')} "
        + (
            colors.success("enabled (" + _soundcloud_status(source_config) + ")")
            if source_config.soundcloud_enabled
            else colors.muted("disabled")
        )
    )
    print(
        f"{colors.label('SoundCloud ambiguity:')} "
        + (
            colors.success("take the best result")
            if source_config.soundcloud_ambiguous == "best"
            else colors.muted("ask on a terminal, otherwise skip")
        )
    )

    sys.stdout.flush()


def _build_runtime(args, source_config):
    from .pipeline import process_song
    from .runtime import MetadataCache, MetadataRuntime, RateLimiter

    runtime = MetadataRuntime(
        cache=(
            MetadataCache(args.output / CACHE_FILENAME) if source_config.cache_enabled else None
        ),
        limiter=RateLimiter(
            {name: source_config.interval(name) for name in METADATA_PROVIDERS}
            | {"lrclib": LYRICS_MIN_INTERVAL}
        ),
        spotify_args=args,
    )
    return runtime, process_song


def run(settings, args) -> RunSummary:
    """Execute one run and return its summary."""
    try:
        source_config = build_source_config(args, settings)

    except ValueError as error:
        return _error(error)

    if args.list_sources:
        print(format_source_list(source_config))
        return RunSummary(0)

    ffmpeg_problem = check_ffmpeg()

    if ffmpeg_problem:
        return _dependency_error(ffmpeg_problem)

    _apply_defaults(args, settings)
    delay_error = _validate_delay(args)

    if delay_error:
        return _error(delay_error)

    try:
        sources = collect_sources(args, settings)

    except ValueError as error:
        return _error(error)

    if not sources:
        return _error(
            "No input. "
            "Pass a file or an inline 'Artist - Title' track, "
            "or set 'input' in the config file."
        )

    if args.output.exists() and not args.output.is_dir():
        return _error(f"Output path is not a directory: {args.output}")

    songs, skipped_lines = _read_songs(sources)

    if not songs:
        print(colors.warning("No songs to download."))
        return RunSummary(0, exit=True)

    songs, duplicates = _deduplicate(songs)

    if not _create_output_directory(args.output):
        return RunSummary(1)

    if not args.no_logs:
        done_file = args.output / "done.txt"
        failed_file = args.output / "failed.txt"
        done = read_done(done_file)
    else:
        done_file = None
        failed_file = None
        done = set()

    _print_input_report(songs, duplicates, done, args.no_logs, skipped_lines)
    _print_settings(args, source_config, getattr(args, "config_path", None))

    runtime, process_song = _build_runtime(args, source_config)
    logs = SongLogs(done, done_file, failed_file)
    return run_songs(
        songs,
        logs,
        args,
        source_config,
        runtime,
        process_song,
    )


__all__ = ["RunSummary", "SongLogs", "collect_sources", "run", "run_songs"]
