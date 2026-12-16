# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess

from ...core.tools import resolve_tool, tool_env

# age-restriction phrases only; other failures must not trigger fallback
AGE_RESTRICTION_PATTERNS = (
    "sign in to confirm your age",
    "confirm your age",
    "age-restricted",
    "age restricted",
    "age_verification_required",
    "age_check_required",
    "inappropriate for some users",
    "age-gate",
    "age gate",
    "age verification required",
    "requires age verification",
)


# login/bot wall phrases; not age restrictions, but another copy may still work
BOT_CHECK_PATTERNS = (
    "sign in to confirm you're not a bot",
    "sign in to confirm you’re not a bot",
    "confirm you're not a bot",
    "confirm you’re not a bot",
    "sign in to confirm your age",
    "confirm your age",
    "use --cookies-from-browser",
    "use --cookies for the authentication",
    "this video requires payment",
    "members-only content",
)


def is_bot_check_error(text) -> bool:
    if not text:
        return False

    lowered = str(text).lower()
    return any(pattern in lowered for pattern in BOT_CHECK_PATTERNS)


def is_age_restriction_error(text) -> bool:
    if not text:
        return False

    lowered = str(text).lower()
    return any(pattern in lowered for pattern in AGE_RESTRICTION_PATTERNS)


def probe_age_restriction(video_url, timeout=60):
    """Whether a metadata-only fetch fails specifically on age, without credentials."""
    if not video_url:
        return False

    command = [
        resolve_tool("yt-dlp"),
        "--skip-download",
        "--no-playlist",
        "--dump-single-json",
        video_url,
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=tool_env(),
        )

    except (subprocess.TimeoutExpired, OSError):
        return False

    if getattr(result, "returncode", 0) == 0:
        return False

    return is_age_restriction_error(getattr(result, "stderr", "") or "")


__all__ = [
    "AGE_RESTRICTION_PATTERNS",
    "BOT_CHECK_PATTERNS",
    "is_age_restriction_error",
    "is_bot_check_error",
    "probe_age_restriction",
]
