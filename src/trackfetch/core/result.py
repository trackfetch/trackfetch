# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    """Outcome of one download attempt; ``download_failed`` marks empty yt-dlp audio."""

    ok: bool
    reason: str
    download_failed: bool = False

    def __iter__(self):
        # keep tuple unpacking of (ok, reason) working.
        return iter((self.ok, self.reason))
