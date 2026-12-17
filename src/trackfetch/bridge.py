# SPDX-License-Identifier: GPL-3.0-or-later
"""Programmatic, output-isolated bridge over the trackfetch pipeline.

The CLI and the internal modules never import this module. Callers pass a
configuration dictionary and a list of songs, receive JSON-serialisable
progress events through a synchronous callback, and get a summary back.
"""

import contextlib
import copy
import io
import math
import re
from argparse import Namespace
from pathlib import Path

from .config_pkg.builder import build_source_config
from .config_pkg.constants import (
    AUDIO_FORMATS,
    CACHE_DEFAULT_ENABLED,
    DEFAULT_AUDIO_QUALITY,
    DEFAULT_DELAY,
    DEFAULT_FORMAT,
    DEFAULT_LYRICS_TYPE,
    DEFAULT_MATCH_THRESHOLD,
    DEFAULT_METADATA_SOURCES,
    DEFAULT_MUSIC_SOURCES,
    DEFAULT_TITLE_THRESHOLD,
    LYRICS_DEFAULT_ENABLED,
    LYRICS_TYPES,
    METADATA_PROVIDERS,
    PROVIDER_DEFAULTS,
    SOUNDCLOUD_AMBIGUOUS_MODES,
    SOUNDCLOUD_DEFAULT_AMBIGUOUS,
    SOUNDCLOUD_DEFAULT_ENABLED,
    SOUNDCLOUD_DEFAULT_TRIGGER,
    SOUNDCLOUD_MIN_MARGIN,
    SOUNDCLOUD_MIN_SCORE,
    SOUNDCLOUD_TRIGGERS,
    YOUTUBE_DEFAULT_ENABLED,
)
from .config_pkg.validate import parse_bool, parse_provider_options
from .core.dependencies import check_ffmpeg
from .core.files import parse_song, read_done
from .core.inputs import _create_output_directory, _deduplicate
from .core.runner import (
    SongLogs,
    _apply_defaults,
    _build_runtime,
    _validate_delay,
    run_songs,
)
from .ui.colors import DEFAULT_COLOR_MODE, DEFAULT_THEME

__all__ = ["config_schema", "parse_songs", "run", "validate_config"]


def _key(
    type_name,
    default,
    group,
    description,
    *,
    choices=None,
    minimum=None,
    maximum=None,
    pattern=None,
    secret=False,
):
    entry = {
        "type": type_name,
        "default": default,
        "group": group,
        "description": description,
    }

    if choices is not None:
        entry["choices"] = list(choices)

    if minimum is not None:
        entry["minimum"] = minimum

    if maximum is not None:
        entry["maximum"] = maximum

    if pattern is not None:
        entry["pattern"] = pattern

    if secret:
        entry["secret"] = True

    return entry


def _build_schema():
    keys = {
        "output": _key(
            "path",
            None,
            "output",
            "Output directory (defaults to the current working directory)",
        ),
        "format": _key(
            "enum",
            DEFAULT_FORMAT,
            "output",
            "Audio format",
            choices=list(AUDIO_FORMATS),
        ),
        "audio_quality": _key(
            "integer",
            DEFAULT_AUDIO_QUALITY,
            "output",
            "MP3 VBR quality: 0 is best/largest, 9 is smallest",
            minimum=0,
            maximum=9,
        ),
        "title_only": _key(
            "boolean",
            False,
            "output",
            "Use only the title in the output filename",
        ),
        "delay": _key(
            "number",
            DEFAULT_DELAY,
            "behavior",
            "Delay between songs in seconds",
            minimum=0.0,
        ),
        "no_logs": _key(
            "boolean",
            False,
            "behavior",
            "Do not read or write done.txt and failed.txt",
        ),
        "lyrics_enabled": _key(
            "boolean",
            LYRICS_DEFAULT_ENABLED,
            "lyrics",
            "Embed lyrics from LRCLIB into the tags",
        ),
        "lyrics_type": _key(
            "enum",
            DEFAULT_LYRICS_TYPE,
            "lyrics",
            "Timed lyrics placement",
            choices=list(LYRICS_TYPES),
        ),
        "cache_enabled": _key(
            "boolean",
            CACHE_DEFAULT_ENABLED,
            "behavior",
            "Reuse and update metadata-cache.json in the output directory",
        ),
        "metadata_sources": _key(
            "string",
            ",".join(DEFAULT_METADATA_SOURCES),
            "metadata",
            "Comma-separated metadata source priority, or 'none'",
        ),
        "music_sources": _key(
            "string",
            ",".join(DEFAULT_MUSIC_SOURCES),
            "metadata",
            "Comma-separated music source priority",
        ),
        "disable_sources": _key(
            "string",
            "",
            "metadata",
            "Comma-separated sources to disable",
        ),
        "provider_opt": _key(
            "string_list",
            [],
            "metadata",
            "Provider-specific options in NAME.KEY=VALUE form",
        ),
        "match_threshold": _key(
            "number",
            DEFAULT_MATCH_THRESHOLD,
            "matching",
            "Minimum overall metadata match score",
            minimum=0.0,
            maximum=1.0,
        ),
        "title_threshold": _key(
            "number",
            DEFAULT_TITLE_THRESHOLD,
            "matching",
            "Minimum title similarity score",
            minimum=0.0,
            maximum=1.0,
        ),
        "youtube_enabled": _key(
            "boolean",
            YOUTUBE_DEFAULT_ENABLED,
            "metadata",
            "Enable YouTube as a music source and artwork fallback",
        ),
        "soundcloud_enabled": _key(
            "boolean",
            SOUNDCLOUD_DEFAULT_ENABLED,
            "metadata",
            "Enable SoundCloud as a music source",
        ),
        "soundcloud_trigger": _key(
            "enum",
            SOUNDCLOUD_DEFAULT_TRIGGER,
            "metadata",
            "When to try SoundCloud as a fallback",
            choices=list(SOUNDCLOUD_TRIGGERS),
        ),
        "soundcloud_ambiguous": _key(
            "enum",
            SOUNDCLOUD_DEFAULT_AMBIGUOUS,
            "metadata",
            "How to handle ambiguous SoundCloud matches",
            choices=list(SOUNDCLOUD_AMBIGUOUS_MODES),
        ),
        "soundcloud_min_score": _key(
            "number",
            SOUNDCLOUD_MIN_SCORE,
            "matching",
            "Minimum SoundCloud match score for automatic download",
            minimum=0.0,
            maximum=1.0,
        ),
        "soundcloud_min_margin": _key(
            "number",
            SOUNDCLOUD_MIN_MARGIN,
            "matching",
            "Score gap required between the best two SoundCloud results",
            minimum=0.0,
            maximum=1.0,
        ),
        "spotify_client_id": _key(
            "string",
            None,
            "credentials",
            "Spotify client ID",
        ),
        "spotify_client_secret": _key(
            "string",
            None,
            "credentials",
            "Spotify client secret",
            secret=True,
        ),
        "input": _key(
            "path",
            None,
            "input",
            "Input song file for CLI/config runs (bridge uses the songs argument)",
        ),
        "color": _key(
            "enum",
            DEFAULT_COLOR_MODE,
            "appearance",
            "Terminal color mode",
            choices=["auto", "always", "never"],
        ),
        "color_theme": _key(
            "string",
            DEFAULT_THEME,
            "appearance",
            "Color theme name or a theme from themes.ini",
        ),
        "themes_file": _key(
            "path",
            None,
            "appearance",
            "Custom theme file",
        ),
    }

    for name in METADATA_PROVIDERS:
        defaults = PROVIDER_DEFAULTS[name]
        keys[f"{name}_enabled"] = _key(
            "boolean",
            defaults["enabled"],
            "providers",
            f"Enable the {name} metadata provider",
        )
        keys[f"{name}_min_interval"] = _key(
            "number",
            defaults["min_interval"],
            "providers",
            f"Minimum seconds between {name} requests",
            minimum=0.0,
        )

    keys["itunes_country"] = _key(
        "string",
        PROVIDER_DEFAULTS["itunes"]["country"],
        "providers",
        "Two-letter iTunes storefront country code",
        pattern="^[a-z]{2}$",
    )

    return {"keys": keys}


def config_schema() -> dict:
    """Describe every supported configuration key."""
    return copy.deepcopy(_build_schema())


def _coerce_bool(value, key):
    if isinstance(value, bool):
        return value

    if isinstance(value, int) and value in (0, 1):
        return bool(value)

    if isinstance(value, str):
        try:
            return parse_bool(value, key)
        except ValueError as error:
            raise ValueError(str(error)) from None

    raise ValueError(f"Invalid boolean for '{key}': {value!r}")


def _coerce_number(value, key, descriptor):
    if isinstance(value, bool):
        raise ValueError(f"Invalid number for '{key}': {value!r}")

    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Invalid number for '{key}': {value!r}") from error

    if not math.isfinite(number):
        raise ValueError(f"'{key}' must be a finite number: {value!r}")

    minimum = descriptor.get("minimum")
    maximum = descriptor.get("maximum")

    if minimum is not None and number < minimum:
        raise ValueError(f"'{key}' must be >= {minimum}: {value!r}")

    if maximum is not None and number > maximum:
        raise ValueError(f"'{key}' must be <= {maximum}: {value!r}")

    return number


def _coerce_integer(value, key, descriptor):
    if isinstance(value, bool):
        raise ValueError(f"Invalid integer for '{key}': {value!r}")

    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Invalid integer for '{key}': {value!r}") from error

    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"Invalid integer for '{key}': {value!r}")

    minimum = descriptor.get("minimum")
    maximum = descriptor.get("maximum")

    if minimum is not None and number < minimum:
        raise ValueError(f"'{key}' must be >= {minimum}: {value!r}")

    if maximum is not None and number > maximum:
        raise ValueError(f"'{key}' must be <= {maximum}: {value!r}")

    return number


def _coerce_string_list(value, key):
    if isinstance(value, str):
        items = [item.strip() for item in value.split(",") if item.strip()]

    elif isinstance(value, (list, tuple)):
        items = []

        for item in value:
            if not isinstance(item, str):
                raise ValueError(f"Invalid list item for '{key}': {item!r}")

            text = item.strip()

            if text:
                items.append(text)

    else:
        raise ValueError(f"Invalid list for '{key}': {value!r}")

    if key == "provider_opt":
        # Also allow a list of provider options even though the schema says list.
        return items

    return ",".join(items)


def _coerce_config(config):
    if config is None:
        config = {}

    if not isinstance(config, dict):
        raise ValueError("Config must be a dictionary")

    schema = _build_schema()["keys"]
    unknown = sorted(set(config) - set(schema))

    if unknown:
        raise ValueError(f"Unknown config key(s): {', '.join(unknown)}")

    normalized = {}

    for key, value in config.items():
        descriptor = schema[key]

        if value is None:
            continue

        if isinstance(value, str) and not value.strip():
            continue

        type_name = descriptor["type"]

        if type_name == "boolean":
            normalized[key] = _coerce_bool(value, key)

        elif type_name == "integer":
            normalized[key] = _coerce_integer(value, key, descriptor)

        elif type_name == "number":
            normalized[key] = _coerce_number(value, key, descriptor)

        elif type_name == "enum":
            text = str(value).strip().lower()

            if text not in descriptor["choices"]:
                raise ValueError(
                    f"Unknown value for '{key}': {value!r} "
                    f"(choose from {', '.join(descriptor['choices'])})"
                )

            normalized[key] = text

        elif type_name == "path":
            if not isinstance(value, (str, Path)):
                raise ValueError(f"Invalid path for '{key}': {value!r}")

            normalized[key] = str(Path(value).expanduser())

        elif type_name == "string_list":
            normalized[key] = _coerce_string_list(value, key)

        else:
            if not isinstance(value, (str, int, float)):
                raise ValueError(f"Invalid value for '{key}': {value!r}")

            text = str(value).strip()
            pattern = descriptor.get("pattern")

            if pattern is not None:
                text = text.lower()

                if not re.fullmatch(pattern, text):
                    raise ValueError(f"Invalid value for '{key}': {value!r}")

            normalized[key] = text

    if normalized.get("provider_opt"):
        parse_provider_options(normalized["provider_opt"])

    return normalized


def _settings_from_config(config):
    settings = {}

    for key, value in config.items():
        if key == "provider_opt":
            continue

        if isinstance(value, bool):
            settings[key] = "true" if value else "false"

        elif isinstance(value, (list, tuple)):
            settings[key] = ",".join(str(item) for item in value)

        else:
            settings[key] = str(value)

    return settings


def _source_args(config):
    # Every builder option is read from settings; only provider_opt is CLI-only.
    return Namespace(provider_opt=config.get("provider_opt"))


def _resolve_config(config):
    normalized = _coerce_config(config)
    settings = _settings_from_config(normalized)

    try:
        source_config = build_source_config(_source_args(normalized), settings)
    except ValueError as error:
        raise ValueError(str(error)) from None

    return normalized, settings, source_config


def validate_config(config) -> dict:
    """Validate and normalise a bridge config dictionary."""
    normalized, _settings, _source_config = _resolve_config(config)
    return normalized


def _song_from_item(item):
    if isinstance(item, str):
        song = parse_song(item)

        if not song:
            raise ValueError(f"Could not parse track: {item!r} (expected 'Artist - Title')")

        return song

    if isinstance(item, (list, tuple)) and len(item) == 2:
        artist, title = item

        if not isinstance(artist, str) or not isinstance(title, str):
            raise ValueError(f"Invalid track pair: {item!r}")

        artist = artist.strip()
        title = title.strip()

        if artist and title:
            return artist, title

        raise ValueError(f"Invalid track pair: {item!r}")

    if isinstance(item, dict):
        if isinstance(item.get("song"), str):
            return _song_from_item(item["song"])

        artist = item.get("artist")
        title = item.get("title")

        if isinstance(artist, str) and isinstance(title, str):
            artist = artist.strip()
            title = title.strip()

            if artist and title:
                return artist, title

        raise ValueError(f"Invalid track object: {item!r}")

    raise ValueError(f"Invalid track: {item!r}")


def parse_songs(songs):
    """Parse strings, pairs or objects into ``(artist, title)`` pairs."""
    if not isinstance(songs, (list, tuple)):
        raise ValueError("songs must be a list")

    parsed = [_song_from_item(item) for item in songs]

    if not parsed:
        raise ValueError("No songs to download.")

    return parsed


def _run_args(config):
    return Namespace(
        output=Path(config["output"]) if config.get("output") is not None else None,
        format=config.get("format"),
        audio_quality=config.get("audio_quality"),
        title_only=config.get("title_only"),
        delay=config.get("delay"),
        no_logs=config.get("no_logs"),
        spotify_client_id=config.get("spotify_client_id"),
        spotify_client_secret=config.get("spotify_client_secret"),
        provider_opt=config.get("provider_opt"),
        inputs=[],
        track=None,
        list_sources=False,
        config_path=None,
    )


def run(config: dict, songs, emit, cancel=None) -> dict:
    """Run one download batch and return its summary.

    ``emit`` is called synchronously with JSON-serialisable event dictionaries.
    ``cancel`` is an optional ``threading.Event`` checked between songs.
    Internal stdout/stderr is captured and discarded.
    """
    if emit is not None and not callable(emit):
        raise ValueError("emit must be callable or None")

    notify = emit if emit is not None else (lambda event: None)

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        normalized, settings, source_config = _resolve_config(config)
        parsed_songs = parse_songs(songs)
        songs_list, _duplicates = _deduplicate(parsed_songs)

        problem = check_ffmpeg()

        if problem is not None:
            message, hint = problem
            raise RuntimeError(f"{message}. {hint}")

        args = _run_args(normalized)
        _apply_defaults(args, settings)

        delay_error = _validate_delay(args)

        if delay_error is not None:
            raise ValueError(delay_error)

        if args.output.exists() and not args.output.is_dir():
            raise ValueError(f"Output path is not a directory: {args.output}")

        if not _create_output_directory(args.output):
            raise RuntimeError(f"Cannot create output directory: {args.output}")

        if not args.no_logs:
            done_file = args.output / "done.txt"
            failed_file = args.output / "failed.txt"
            done = read_done(done_file)

        else:
            done_file = None
            failed_file = None
            done = set()

        runtime, process_song = _build_runtime(args, source_config)
        logs = SongLogs(done, done_file, failed_file)
        summary = run_songs(
            songs_list,
            logs,
            args,
            source_config,
            runtime,
            process_song,
            emit=notify,
            cancel=cancel,
        )

    return {
        "success": summary.success,
        "skipped": summary.skipped,
        "failed": summary.failed,
        "total": len(songs_list),
        "done_file": str(done_file) if done_file is not None else None,
        "failed_file": str(failed_file) if failed_file is not None else None,
        "cancelled": summary.cancelled,
    }
