# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Protocol, runtime_checkable


@runtime_checkable
class AudioSource(Protocol):
    name: str

    def find(self, artist: str, title: str, duration=None): ...

    def download(self, url: str, temp_dir: Path, audio_format: str, audio_quality=None): ...


@runtime_checkable
class Tagger(Protocol):
    def tag(
        self,
        audio_path: Path,
        cover_path: Path,
        metadata: dict,
        lyrics=None,
        lyrics_type: str = "inline",
    ): ...
