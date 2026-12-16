# SPDX-License-Identifier: GPL-3.0-or-later
from enum import Enum


class AudioFormat(str, Enum):
    MP3 = "mp3"
    M4A = "m4a"
    OPUS = "opus"


class MusicSource(str, Enum):
    YOUTUBE = "youtube"
    SOUNDCLOUD = "soundcloud"
