# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path


def download_soundcloud_audio(
    url: str,
    temp_dir: Path,
    audio_format: str = "mp3",
    audio_quality=None,
):
    from ..youtube import download_audio

    return download_audio(url, temp_dir, audio_format, audio_quality)


__all__ = ["download_soundcloud_audio"]
