# SPDX-License-Identifier: GPL-3.0-or-later
class TrackFetchError(Exception):
    pass


class ProviderError(TrackFetchError):
    pass


class ProviderAuthError(ProviderError):
    pass


class YoutubeSearchError(TrackFetchError):
    pass


class SoundcloudError(TrackFetchError):
    pass


class TaggingError(TrackFetchError):
    pass


class CoverError(TrackFetchError):
    pass


class ConfigError(TrackFetchError, ValueError):
    pass
