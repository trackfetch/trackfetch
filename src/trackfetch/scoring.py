# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import dataclass


@dataclass(frozen=True)
class YoutubeScoring:
    # title vs artist blend
    title_weight: float = 0.70
    artist_weight: float = 0.30

    # a "- Topic" channel is the track's own upload
    topic_channel_bonus: float = 0.15
    # other artist-like channels are weaker evidence
    channel_bonus: float = 0.10
    channel_bonus_min_score: float = 0.6

    # markers in the upload title
    official_audio_bonus: float = 0.08
    audio_bonus: float = 0.03

    # penalty per noise marker (cover, karaoke, nightcore, ...)
    bad_word_penalty: float = 0.20

    # duration proximity bonuses
    close_duration_bonus: float = 0.05
    close_duration_limit: float = 3
    near_duration_bonus: float = 0.02
    near_duration_limit: float = 10


@dataclass(frozen=True)
class SoundcloudScoring:
    title_weight: float = 0.40
    artist_weight: float = 0.30
    duration_weight: float = 0.20
    extra_weight: float = 0.10

    # used when either side lacks a duration
    neutral_duration_score: float = 0.5

    duration_exact_limit: float = 3
    duration_exact_score: float = 1.0
    duration_near_score: float = 0.9
    duration_close_ratio_limit: float = 0.10
    duration_close_score: float = 0.6
    duration_far_ratio_limit: float = 0.20
    duration_far_score: float = 0.3

    explicit_artist_min_score: float = 0.6
    uploader_evidence_score: float = 0.7
    raw_title_evidence_score: float = 0.4

    leading_words_penalty: float = 0.35
    trailing_words_penalty: float = 0.7
    trailing_words_limit: float = 3
    ordered_words_discount: float = 0.75
    latin_similarity_floor: float = 0.8

    # score for an explicit artist field or a title prefix match
    contains_artist_score: float = 0.92

    # fuzzy-window acceptance threshold for transliteration variance
    fuzzy_window_threshold: float = 0.8

    # minimum candidate score before downloading
    min_title_score: float = 0.35


@dataclass(frozen=True)
class MetadataScoring:
    title_weight: float = 0.70
    artist_weight: float = 0.30


@dataclass(frozen=True)
class LyricsScoring:
    close_duration_bonus: float = 0.05
    close_duration_limit: float = 3
    near_duration_bonus: float = 0.02
    near_duration_limit: float = 10


DEFAULT_YOUTUBE_SCORING = YoutubeScoring()
DEFAULT_SOUNDCLOUD_SCORING = SoundcloudScoring()
DEFAULT_METADATA_SCORING = MetadataScoring()
DEFAULT_LYRICS_SCORING = LyricsScoring()
