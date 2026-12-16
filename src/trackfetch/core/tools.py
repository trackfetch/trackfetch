# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import os
import platform
import shutil
import stat
import sys
from pathlib import Path

CACHE_ENV = "TRACKFETCH_CACHE_DIR"
YTDLP_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"


def tools_dirs():
    """Return directories that may hold bundled tools, nearest first."""
    exe_dir = Path(sys.executable).resolve().parent
    dirs = [exe_dir / "tools"]

    meipass = getattr(sys, "_MEIPASS", None)

    if meipass:
        candidate = Path(meipass) / "tools"

        if candidate not in dirs:
            dirs.append(candidate)

    return dirs


def user_cache_dir():
    override = os.getenv(CACHE_ENV)

    if override:
        return Path(override).expanduser()

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "trackfetch"

    if sys.platform.startswith("win"):
        base = os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(base) / "trackfetch" / "Cache"

    base = os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "trackfetch"


def updated_ytdlp_path():
    name = "yt-dlp.exe" if sys.platform.startswith("win") else "yt-dlp"
    return user_cache_dir() / name


def _candidate_names(name):
    if name.endswith(".exe"):
        return (name,)

    if sys.platform.startswith("win"):
        return (f"{name}.exe", name)

    return (name,)


def find_bundled_tool(name):
    """Return the path to a tool shipped next to the executable, if present."""
    for directory in tools_dirs():
        for filename in _candidate_names(name):
            candidate = directory / filename

            if candidate.is_file():
                return candidate

    return None


def resolve_tool(name):
    """Prefer an updated copy, then PATH, then the bundled tool."""
    if name == "yt-dlp":
        updated = updated_ytdlp_path()

        if updated.is_file():
            return str(updated)

    if shutil.which(name):
        return name

    bundled = find_bundled_tool(name)

    if bundled is not None:
        return str(bundled)

    return name


def tool_env():
    """Environment with bundled tool directories appended to PATH."""
    env = os.environ.copy()
    extra = [str(directory) for directory in tools_dirs() if directory.is_dir()]

    if not extra:
        return env

    parts = [part for part in env.get("PATH", "").split(os.pathsep) if part]

    for directory in extra:
        if directory not in parts:
            parts.append(directory)

    env["PATH"] = os.pathsep.join(parts)
    return env


def _ytdlp_asset(system=None, machine=None):
    system = sys.platform if system is None else system
    machine = platform.machine().lower() if machine is None else machine.lower()

    if system == "darwin":
        return "yt-dlp_macos"

    if system.startswith("linux"):
        if machine in ("aarch64", "arm64"):
            return "yt-dlp_linux_aarch64"

        if machine in ("x86_64", "amd64"):
            return "yt-dlp_linux"

    if system.startswith("win"):
        if machine in ("aarch64", "arm64"):
            return "yt-dlp_arm64.exe"

        if machine in ("x86_64", "amd64"):
            return "yt-dlp.exe"

    raise RuntimeError(f"unsupported platform for yt-dlp: {system} {machine}")


def _checksum_for(text, asset):
    for line in text.splitlines():
        parts = line.split()

        if len(parts) == 2 and parts[1].lstrip("*") == asset:
            return parts[0].lower()

    return None


def update_ytdlp(timeout=30):
    """Download the latest yt-dlp build into the user cache."""
    import requests

    from ..config_pkg.constants import USER_AGENT

    headers = {"User-Agent": USER_AGENT}
    response = requests.get(YTDLP_API, headers=headers, timeout=timeout)
    response.raise_for_status()
    tag = response.json().get("tag_name")

    if not tag:
        raise RuntimeError("could not read yt-dlp release tag")

    asset = _ytdlp_asset()
    base = f"https://github.com/yt-dlp/yt-dlp/releases/download/{tag}"
    sums = requests.get(f"{base}/SHA2-256SUMS", headers=headers, timeout=timeout)
    sums.raise_for_status()
    expected = _checksum_for(sums.text, asset)

    if expected is None:
        raise RuntimeError(f"checksum for {asset} not found in yt-dlp {tag}")

    payload = requests.get(f"{base}/{asset}", headers=headers, timeout=timeout)
    payload.raise_for_status()

    if hashlib.sha256(payload.content).hexdigest() != expected:
        raise RuntimeError(f"yt-dlp {tag} checksum mismatch")

    target = updated_ytdlp_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.tmp")
    temporary.write_bytes(payload.content)

    if not sys.platform.startswith("win"):
        temporary.chmod(temporary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    os.replace(temporary, target)
    return target, tag


__all__ = [
    "CACHE_ENV",
    "find_bundled_tool",
    "resolve_tool",
    "tool_env",
    "tools_dirs",
    "update_ytdlp",
    "updated_ytdlp_path",
    "user_cache_dir",
]
