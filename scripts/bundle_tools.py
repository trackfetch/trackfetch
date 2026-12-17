#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import gzip
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import stat
import tempfile
import urllib.request
import zipfile
from pathlib import Path

USER_AGENT = "trackfetch-build"

YTDLP_ASSETS = {
    "linux-x86_64": "yt-dlp_linux",
    "linux-arm64": "yt-dlp_linux_aarch64",
    "macos-x86_64": "yt-dlp_macos",
    "macos-arm64": "yt-dlp_macos",
    "windows-x86_64": "yt-dlp.exe",
    "windows-arm64": "yt-dlp_arm64.exe",
}

DENO_ASSETS = {
    "linux-x86_64": "deno-x86_64-unknown-linux-gnu.zip",
    "linux-arm64": "deno-aarch64-unknown-linux-gnu.zip",
    "macos-x86_64": "deno-x86_64-apple-darwin.zip",
    "macos-arm64": "deno-aarch64-apple-darwin.zip",
    "windows-x86_64": "deno-x86_64-pc-windows-msvc.zip",
    "windows-arm64": "deno-aarch64-pc-windows-msvc.zip",
}

FFMPEG_STATIC = {
    "linux-x86_64": "linux-x64",
    "linux-arm64": "linux-arm64",
    "macos-x86_64": "darwin-x64",
    "macos-arm64": "darwin-arm64",
    "windows-x86_64": "win32-x64",
}


def _open(url):
    headers = {"User-Agent": USER_AGENT}
    token = os.getenv("GITHUB_TOKEN")

    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(request, timeout=180)


def fetch_bytes(url):
    with _open(url) as response:
        return response.read()


def fetch_text(url):
    return fetch_bytes(url).decode("utf-8")


def fetch_file(url, destination):
    with _open(url) as response, open(destination, "wb") as output:
        shutil.copyfileobj(response, output)


def download_verified(url, destination, checksum):
    destination = Path(destination)
    fetch_file(url, destination)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()

    if digest != checksum.lower():
        destination.unlink(missing_ok=True)
        raise SystemExit(f"checksum mismatch for {url}")

    return destination


def checksum_for(text, name):
    for line in text.splitlines():
        parts = line.split()

        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0]

    raise SystemExit(f"checksum for {name} not found")


def sha256_from_file(text, url):
    """Extract a SHA-256 digest from either `hash  name` or certutil-style text."""
    match = re.search(r"\b[0-9a-fA-F]{64}\b", text)

    if not match:
        raise SystemExit(f"sha256 checksum not found for {url}")

    return match.group(0).lower()


def make_executable(path):
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def optional_license(url, destination):
    try:
        text = fetch_text(url)
    except OSError:
        return

    destination.write_text(text, encoding="utf-8")


def latest_release(repo):
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    return json.loads(fetch_text(url))


def fetch_ytdlp(target, tools, licenses):
    version = importlib.metadata.version("yt-dlp")
    asset = YTDLP_ASSETS[target]
    base = f"https://github.com/yt-dlp/yt-dlp/releases/download/{version}"
    sums = fetch_text(f"{base}/SHA2-256SUMS")
    expected = checksum_for(sums, asset)
    name = "yt-dlp.exe" if target.startswith("windows") else "yt-dlp"
    destination = tools / name
    download_verified(f"{base}/{asset}", destination, expected)

    if not target.startswith("windows"):
        make_executable(destination)

    optional_license(
        f"https://raw.githubusercontent.com/yt-dlp/yt-dlp/{version}/LICENSE",
        licenses / "yt-dlp-LICENSE.txt",
    )


def fetch_deno(target, tools, licenses):
    asset = DENO_ASSETS[target]
    release = latest_release("denoland/deno")
    tag = release["tag_name"]
    base = f"https://github.com/denoland/deno/releases/download/{tag}"
    checksum = sha256_from_file(
        fetch_text(f"{base}/{asset}.sha256sum"),
        f"{base}/{asset}",
    )

    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "deno.zip"
        download_verified(f"{base}/{asset}", archive, checksum)
        member = "deno.exe" if target.startswith("windows") else "deno"
        destination = tools / member

        with zipfile.ZipFile(archive) as bundle:
            with bundle.open(member) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)

    if not target.startswith("windows"):
        make_executable(destination)

    optional_license(
        f"https://raw.githubusercontent.com/denoland/deno/{tag}/LICENSE",
        licenses / "deno-LICENSE.txt",
    )


def _extract_ffmpeg_static(target, tools, licenses):
    key = FFMPEG_STATIC[target]
    release = latest_release("eugeneware/ffmpeg-static")
    tag = release["tag_name"]
    base = f"https://github.com/eugeneware/ffmpeg-static/releases/download/{tag}"
    suffix = ".exe" if target.startswith("windows") else ""

    for tool in ("ffmpeg", "ffprobe"):
        compressed = fetch_bytes(f"{base}/{tool}-{key}.gz")
        destination = tools / f"{tool}{suffix}"
        destination.write_bytes(gzip.decompress(compressed))

        if suffix == "":
            make_executable(destination)

    license_text = fetch_text(f"{base}/{key}.LICENSE")
    (licenses / "ffmpeg-LICENSE.txt").write_text(license_text, encoding="utf-8")


def _extract_ffmpeg_windows_arm64(tools, licenses):
    release = latest_release("FFmpeg-Builds/FFmpeg-Builds")
    tag = release["tag_name"]
    asset = next(
        item["name"] for item in release["assets"] if item["name"].endswith("-winarm64-gpl.zip")
    )
    url = f"https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/{tag}/{asset}"

    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "ffmpeg.zip"
        fetch_file(url, archive)

        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()

            for tool in ("ffmpeg", "ffprobe"):
                member = next(name for name in names if name.endswith(f"/bin/{tool}.exe"))
                destination = tools / f"{tool}.exe"

                with bundle.open(member) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)

            license_member = next(
                (name for name in names if name.endswith("/LICENSE.txt")),
                None,
            )

            if license_member:
                (licenses / "ffmpeg-LICENSE.txt").write_bytes(bundle.read(license_member))


def fetch_ffmpeg(target, tools, licenses):
    if target == "windows-arm64":
        _extract_ffmpeg_windows_arm64(tools, licenses)
    else:
        _extract_ffmpeg_static(target, tools, licenses)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, choices=sorted(YTDLP_ASSETS))
    parser.add_argument("--dest", type=Path, default=Path("dist/trackfetch/tools"))
    args = parser.parse_args()
    tools = args.dest
    tools.mkdir(parents=True, exist_ok=True)
    licenses = tools.parent / "licenses"
    licenses.mkdir(parents=True, exist_ok=True)

    fetch_ytdlp(args.target, tools, licenses)
    fetch_deno(args.target, tools, licenses)
    fetch_ffmpeg(args.target, tools, licenses)


if __name__ == "__main__":
    main()
