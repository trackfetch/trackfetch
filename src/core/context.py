from dataclasses import dataclass
from pathlib import Path

from ..config_pkg.constants import DEFAULT_AUDIO_QUALITY, DEFAULT_FORMAT


@dataclass(frozen=True)
class RunContext:
    output: Path
    title_only: bool
    audio_format: str = DEFAULT_FORMAT
    audio_quality: int = DEFAULT_AUDIO_QUALITY
    source_config: object = None
    runtime: object = None
    lyrics_type: str = "inline"
    input_artist: str = ""
    input_title: str = ""
