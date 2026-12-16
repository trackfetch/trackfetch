# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import os
import sys

from trackfetch.core import dependencies, tools


def test_updated_ytdlp_wins(tmp_path, monkeypatch):
    monkeypatch.setenv(tools.CACHE_ENV, str(tmp_path))
    updated = tools.updated_ytdlp_path()
    updated.write_bytes(b"new")
    monkeypatch.setattr(tools.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert tools.resolve_tool("yt-dlp") == str(updated)


def test_path_wins_over_bundled(tmp_path, monkeypatch):
    monkeypatch.setenv(tools.CACHE_ENV, str(tmp_path / "cache"))
    app = tmp_path / "app"
    (app / "tools").mkdir(parents=True)
    (app / "tools" / "ffmpeg").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(app / "trackfetch"))
    monkeypatch.setattr(tools.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert tools.resolve_tool("ffmpeg") == "ffmpeg"


def test_bundled_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv(tools.CACHE_ENV, str(tmp_path / "cache"))
    app = tmp_path / "app"
    tool = app / "tools" / "ffmpeg"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(app / "trackfetch"))
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)

    assert tools.find_bundled_tool("ffmpeg") == tool
    assert tools.resolve_tool("ffmpeg") == str(tool)


def test_check_ffmpeg_accepts_bundled_tools(tmp_path, monkeypatch):
    app = tmp_path / "app"
    (app / "tools").mkdir(parents=True)
    (app / "tools" / "ffmpeg").write_bytes(b"")
    (app / "tools" / "ffprobe").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(app / "trackfetch"))

    assert dependencies.check_ffmpeg(which=lambda name: None, platform="linux") is None


def test_tool_env_appends_bundled_tools(tmp_path, monkeypatch):
    app = tmp_path / "app"
    (app / "tools").mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(app / "trackfetch"))
    monkeypatch.setenv("PATH", "/usr/bin")

    env = tools.tool_env()

    assert env["PATH"].split(os.pathsep) == ["/usr/bin", str(app / "tools")]


def test_update_ytdlp_downloads_and_verifies(tmp_path, monkeypatch):
    import requests

    payload = b"new-ytdlp"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv(tools.CACHE_ENV, str(tmp_path))
    monkeypatch.setattr(tools, "_ytdlp_asset", lambda: "yt-dlp_linux")

    class Response:
        def __init__(self, data=None, text=""):
            self._data = data or {}
            self.text = text
            self.content = payload if text == "" else b""

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    def fake_get(url, headers=None, timeout=None):
        if url == tools.YTDLP_API:
            return Response({"tag_name": "2026.01.01"})

        if url.endswith("SHA2-256SUMS"):
            return Response(text=f"{digest}  yt-dlp_linux\n")

        if url.endswith("yt-dlp_linux"):
            return Response()

        raise AssertionError(url)

    monkeypatch.setattr(requests, "get", fake_get)

    target, tag = tools.update_ytdlp()

    assert tag == "2026.01.01"
    assert target == tools.updated_ytdlp_path()
    assert target.read_bytes() == payload
    assert target.stat().st_mode & 0o111
