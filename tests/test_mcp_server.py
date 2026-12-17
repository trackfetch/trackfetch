# SPDX-License-Identifier: GPL-3.0-or-later
import importlib
import json
import sys
import threading
import time
import types

import pytest

from trackfetch import bridge


class FakeFastMCP:
    def __init__(self, name):
        self.name = name
        self.tools = {}
        self.resources = {}
        self.run_calls = []

    def tool(self, *args, **kwargs):
        def decorator(function):
            self.tools[function.__name__] = function
            return function

        return decorator

    def resource(self, uri, *args, **kwargs):
        def decorator(function):
            self.resources[uri] = function
            return function

        return decorator

    def run(self, *args, **kwargs):
        self.run_calls.append((args, kwargs))


class FakeToolError(Exception):
    pass


def _install_fake_mcp(monkeypatch):
    mcp_pkg = types.ModuleType("mcp")
    server = types.ModuleType("mcp.server")
    fastmcp = types.ModuleType("mcp.server.fastmcp")
    exceptions = types.ModuleType("mcp.server.fastmcp.exceptions")
    fastmcp.FastMCP = FakeFastMCP
    exceptions.ToolError = FakeToolError
    mcp_pkg.server = server
    server.fastmcp = fastmcp
    fastmcp.exceptions = exceptions
    monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
    monkeypatch.setitem(sys.modules, "mcp.server", server)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fastmcp)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp.exceptions", exceptions)


@pytest.fixture
def server(monkeypatch, tmp_path):
    _install_fake_mcp(monkeypatch)
    monkeypatch.setenv("TRACKFETCH_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delitem(sys.modules, "trackfetch.mcp_server", raising=False)
    module = importlib.import_module("trackfetch.mcp_server")
    yield module
    sys.modules.pop("trackfetch.mcp_server", None)


def _wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        if predicate():
            return

        time.sleep(0.01)

    raise AssertionError("condition not met before timeout")


def _finished_handler(cancelled=False, success=None, failed=None):
    def fake_run(config, songs, emit, cancel=None):
        emit({"type": "started", "total": len(songs)})
        ok = 0
        bad = 0

        for index, (artist, title) in enumerate(songs, start=1):
            emit(
                {
                    "type": "track_started",
                    "index": index,
                    "total": len(songs),
                    "artist": artist,
                    "title": title,
                    "song": f"{artist} - {title}",
                }
            )

            if failed and index <= failed:
                bad += 1
                status = "failed"
                reason = "boom"
            else:
                ok += 1
                status = "success"
                reason = "downloaded"

            emit(
                {
                    "type": "track_finished",
                    "index": index,
                    "total": len(songs),
                    "artist": artist,
                    "title": title,
                    "status": status,
                    "reason": reason,
                }
            )

        result = {
            "success": ok if success is None else success,
            "skipped": 0,
            "failed": bad if failed is None else failed,
            "total": len(songs),
            "done_file": "done.txt",
            "failed_file": "failed.txt",
            "cancelled": cancelled,
        }
        emit({"type": "finished", **result})
        return result

    return fake_run


def test_import_without_mcp_raises_ordinary_import_error(monkeypatch):
    monkeypatch.delitem(sys.modules, "trackfetch.mcp_server", raising=False)

    for name in list(sys.modules):
        if name == "mcp" or name.startswith("mcp."):
            monkeypatch.delitem(sys.modules, name, raising=False)

    monkeypatch.setitem(sys.modules, "mcp", None)

    with pytest.raises(ImportError) as exc:
        importlib.import_module("trackfetch.mcp_server")

    assert "trackfetch[mcp]" not in str(exc.value)


def test_mcp_v2_mcpserver_api_is_supported(monkeypatch, tmp_path):
    for name in list(sys.modules):
        if name == "mcp" or name.startswith("mcp.") or name == "trackfetch.mcp_server":
            monkeypatch.delitem(sys.modules, name, raising=False)

    mcp_pkg = types.ModuleType("mcp")
    server = types.ModuleType("mcp.server")
    mcpserver = types.ModuleType("mcp.server.mcpserver")
    exceptions = types.ModuleType("mcp.server.mcpserver.exceptions")

    class FakeMCPServer(FakeFastMCP):
        pass

    mcpserver.MCPServer = FakeMCPServer
    exceptions.ToolError = FakeToolError
    mcp_pkg.server = server
    server.mcpserver = mcpserver
    mcpserver.exceptions = exceptions
    monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
    monkeypatch.setitem(sys.modules, "mcp.server", server)
    monkeypatch.setitem(sys.modules, "mcp.server.mcpserver", mcpserver)
    monkeypatch.setitem(sys.modules, "mcp.server.mcpserver.exceptions", exceptions)
    monkeypatch.setenv("TRACKFETCH_MCP_STATE_DIR", str(tmp_path / "state"))

    module = importlib.import_module("trackfetch.mcp_server")
    try:
        assert isinstance(module.mcp, FakeMCPServer)
        assert "start_download" in module.mcp.tools
    finally:
        sys.modules.pop("trackfetch.mcp_server", None)


def test_get_config_schema_and_resource(server):
    assert server.mcp.tools["get_config_schema"]() == bridge.config_schema()
    resource = server.mcp.resources["trackfetch://config/schema"]()
    assert json.loads(resource) == bridge.config_schema()


def test_job_lifecycle_and_after_seq(server, monkeypatch):
    calls = []

    def fake_run(config, songs, emit, cancel=None):
        calls.append((config, songs))
        return _finished_handler()(config, songs, emit, cancel)

    monkeypatch.setattr(server.bridge, "run", fake_run)

    created = server.mcp.tools["start_download"](["A - One", "B - Two"], config={"delay": 0})
    assert created["status"] == "queued"
    assert created["total"] == 2
    job_id = created["job_id"]

    job = server._manager.wait(job_id)
    assert job["status"] == "finished"
    assert job["success"] == 2
    assert job["skipped"] == 0
    assert job["failed"] == 0
    assert job["progress"] == {"index": 2, "total": 2}
    assert job["result"]["success"] == 2
    assert calls[0][1] == [("A", "One"), ("B", "Two")]

    full = server.mcp.tools["get_job"](job_id)
    seqs = [event["seq"] for event in full["events"]]
    assert seqs == sorted(seqs)
    assert len(seqs) == len(set(seqs))
    assert [event["type"] for event in full["events"]][:3] == [
        "started",
        "track_started",
        "track_finished",
    ]
    assert full["next_seq"] == seqs[-1]

    partial = server.mcp.tools["get_job"](job_id, after_seq=2)
    assert [event["seq"] for event in partial["events"]] == [seq for seq in seqs if seq > 2]
    assert partial["next_seq"] == seqs[-1]


def test_jobs_are_queued_and_run_sequentially(server, monkeypatch):
    gate = threading.Event()
    order = []

    def fake_run(config, songs, emit, cancel=None):
        order.append(("start", songs[0][0]))
        emit({"type": "started", "total": len(songs)})

        if songs[0][0] == "A":
            assert gate.wait(5)

        emit(
            {
                "type": "track_started",
                "index": 1,
                "total": 1,
                "artist": songs[0][0],
                "title": songs[0][1],
                "song": f"{songs[0][0]} - {songs[0][1]}",
            }
        )
        emit(
            {
                "type": "track_finished",
                "index": 1,
                "total": 1,
                "artist": songs[0][0],
                "title": songs[0][1],
                "status": "success",
                "reason": "downloaded",
            }
        )
        result = {
            "success": 1,
            "skipped": 0,
            "failed": 0,
            "total": 1,
            "done_file": "d",
            "failed_file": "f",
            "cancelled": False,
        }
        emit({"type": "finished", **result})
        order.append(("end", songs[0][0]))
        return result

    monkeypatch.setattr(server.bridge, "run", fake_run)
    first = server.mcp.tools["start_download"](["A - 1"])
    _wait_until(lambda: order == [("start", "A")])

    second = server.mcp.tools["start_download"](["B - 2"])
    assert server.mcp.tools["get_job"](second["job_id"])["status"] == "queued"

    gate.set()
    server._manager.wait(first["job_id"])
    server._manager.wait(second["job_id"])

    assert order == [("start", "A"), ("end", "A"), ("start", "B"), ("end", "B")]
    assert server.mcp.tools["get_job"](second["job_id"])["status"] == "finished"


def test_cancel_running_and_queued_jobs(server, monkeypatch):
    gate = threading.Event()
    started = threading.Event()
    cancelled_seen = threading.Event()

    def fake_run(config, songs, emit, cancel=None):
        artist = songs[0][0]
        emit({"type": "started", "total": len(songs)})
        emit(
            {
                "type": "track_started",
                "index": 1,
                "total": len(songs),
                "artist": artist,
                "title": songs[0][1],
                "song": f"{artist} - {songs[0][1]}",
            }
        )

        if artist == "A":
            started.set()
            assert gate.wait(5)
            return _finished_handler()(config, songs, emit, cancel)

        for _ in range(500):
            if cancel is not None and cancel.is_set():
                cancelled_seen.set()
                break

            time.sleep(0.01)

        result = {
            "success": 1,
            "skipped": 0,
            "failed": 0,
            "total": len(songs),
            "done_file": "d",
            "failed_file": "f",
            "cancelled": True,
        }
        emit({"type": "finished", **result})
        return result

    monkeypatch.setattr(server.bridge, "run", fake_run)
    first = server.mcp.tools["start_download"](["A - 1"])
    assert started.wait(5)

    running_cancel = server.mcp.tools["cancel_job"](first["job_id"])
    assert running_cancel["status"] == "running"
    assert running_cancel["cancel_requested"] is True

    gate.set()
    server._manager.wait(first["job_id"])
    assert server.mcp.tools["get_job"](first["job_id"])["result"]["cancelled"] is False

    # A queued job can be cancelled before it ever runs.
    blocker = threading.Event()
    executed = []

    def fake_run_two(config, songs, emit, cancel=None):
        artist = songs[0][0]
        executed.append(artist)

        if artist == "X":
            assert blocker.wait(5)
            return _finished_handler()(config, songs, emit, cancel)

        emit({"type": "started", "total": len(songs)})
        emit(
            {
                "type": "track_started",
                "index": 1,
                "total": len(songs),
                "artist": artist,
                "title": songs[0][1],
                "song": f"{artist} - {songs[0][1]}",
            }
        )

        for _ in range(500):
            if cancel is not None and cancel.is_set():
                cancelled_seen.set()
                break

            time.sleep(0.01)

        emit(
            {
                "type": "track_finished",
                "index": 1,
                "total": len(songs),
                "artist": artist,
                "title": songs[0][1],
                "status": "success",
                "reason": "downloaded",
            }
        )
        result = {
            "success": 1,
            "skipped": 0,
            "failed": 0,
            "total": len(songs),
            "done_file": "d",
            "failed_file": "f",
            "cancelled": True,
        }
        emit({"type": "finished", **result})
        return result

    monkeypatch.setattr(server.bridge, "run", fake_run_two)
    blocked = server.mcp.tools["start_download"](["X - 1"])
    _wait_until(lambda: server.mcp.tools["get_job"](blocked["job_id"])["status"] == "running")
    queued = server.mcp.tools["start_download"](["Y - 2"])
    cancelled = server.mcp.tools["cancel_job"](queued["job_id"])
    assert cancelled["status"] == "cancelled"
    assert cancelled["result"]["cancelled"] is True

    blocker.set()
    server._manager.wait(blocked["job_id"])
    assert "Y" not in executed

    running = server.mcp.tools["start_download"](["B - 2"])
    _wait_until(lambda: server.mcp.tools["get_job"](running["job_id"])["status"] == "running")
    server.mcp.tools["cancel_job"](running["job_id"])
    assert cancelled_seen.wait(5)
    final = server._manager.wait(running["job_id"])
    assert final["status"] == "cancelled"
    assert final["result"]["cancelled"] is True
    assert final["success"] == 1


def test_restart_marks_unfinished_jobs_failed_and_keeps_history(server, tmp_path):
    state = tmp_path / "restart-state"
    running_dir = state / "jobs" / "runningjob"
    running_dir.mkdir(parents=True)
    now = "2026-01-01T00:00:00+00:00"
    running_job = {
        "job_id": "runningjob",
        "status": "running",
        "params": {"songs": [["A", "B"]], "config": {}, "output": None},
        "total": 1,
        "success": 0,
        "skipped": 0,
        "failed": 0,
        "progress": {"index": 0, "total": 1},
        "current": None,
        "result": None,
        "error": None,
        "cancel_requested": False,
        "created_at": now,
        "started_at": now,
        "finished_at": None,
        "updated_at": now,
        "log_path": str(running_dir / "log.txt"),
    }
    (running_dir / "job.json").write_text(json.dumps(running_job), encoding="utf-8")
    (running_dir / "events.jsonl").write_text(
        json.dumps({"seq": 1, "type": "started", "total": 1})
        + "\n"
        + json.dumps(
            {
                "seq": 2,
                "type": "track_started",
                "index": 1,
                "total": 1,
                "artist": "A",
                "title": "B",
                "song": "A - B",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    finished_dir = state / "jobs" / "finishedjob"
    finished_dir.mkdir(parents=True)
    finished_job = dict(running_job)
    finished_job.update(
        {
            "job_id": "finishedjob",
            "status": "finished",
            "success": 1,
            "result": {
                "success": 1,
                "skipped": 0,
                "failed": 0,
                "total": 1,
                "done_file": "d",
                "failed_file": "f",
                "cancelled": False,
            },
            "finished_at": now,
        }
    )
    (finished_dir / "job.json").write_text(json.dumps(finished_job), encoding="utf-8")
    (finished_dir / "events.jsonl").write_text(
        json.dumps({"seq": 1, "type": "started", "total": 1}) + "\n",
        encoding="utf-8",
    )

    manager = server.JobManager(state_dir=state)
    interrupted = manager.get_job("runningjob")
    assert interrupted["status"] == "failed"
    assert "restart" in interrupted["error"].lower()
    assert len(interrupted["events"]) == 2
    assert interrupted["next_seq"] == 2

    preserved = manager.get_job("finishedjob")
    assert preserved["status"] == "finished"
    assert preserved["result"]["success"] == 1
    assert manager.list_jobs()["count"] == 2

    on_disk = json.loads((running_dir / "job.json").read_text(encoding="utf-8"))
    assert on_disk["status"] == "failed"


def test_secrets_are_redacted_everywhere(server, monkeypatch, tmp_path):
    secret = "super-secret-value"

    def fake_run(config, songs, emit, cancel=None):
        emit({"type": "started", "total": len(songs), "debug": config.get("spotify_client_secret")})
        emit(
            {
                "type": "track_started",
                "index": 1,
                "total": len(songs),
                "artist": "A",
                "title": "B",
                "song": "A - B",
            }
        )
        raise RuntimeError(f"network failed with {secret}")

    monkeypatch.setattr(server.bridge, "run", fake_run)
    created = server.mcp.tools["start_download"](
        ["A - B"],
        config={"spotify_client_secret": secret, "lyrics_enabled": False},
    )
    job = server._manager.wait(created["job_id"])
    assert job["status"] == "failed"
    assert secret not in job["error"]
    assert "***" in job["error"]
    assert job["params"]["config"]["spotify_client_secret"] == "***"

    state = server._manager.state_dir
    job_file = state / "jobs" / created["job_id"] / "job.json"
    events_file = state / "jobs" / created["job_id"] / "events.jsonl"
    log_file = state / "jobs" / created["job_id"] / "log.txt"

    for path in (job_file, events_file, log_file):
        assert secret not in path.read_text(encoding="utf-8")

    responses = [
        server.mcp.tools["get_job"](created["job_id"]),
        server.mcp.tools["list_jobs"](),
        server.mcp.tools["get_job_log"](created["job_id"]),
    ]

    for response in responses:
        assert secret not in json.dumps(response, ensure_ascii=False)

    log_response = server.mcp.tools["get_job_log"](created["job_id"])
    assert "***" in log_response["log"]


def test_structured_tool_errors_and_limits(server, monkeypatch):
    monkeypatch.setattr(server.bridge, "run", _finished_handler())

    for config in ({"unknown": 1}, {"audio_quality": 99}):
        with pytest.raises(server.ToolError) as exc:
            server.mcp.tools["start_download"](["A - B"], config=config)

        payload = json.loads(str(exc.value))
        assert payload["error"]["code"] == "invalid_argument"
        assert "Traceback" not in str(exc.value)

    with pytest.raises(server.ToolError) as exc:
        server.mcp.tools["get_job"]("missing")

    assert json.loads(str(exc.value))["error"]["code"] == "not_found"

    first = server.mcp.tools["start_download"](["A - 1"])
    second = server.mcp.tools["start_download"](["B - 2"])
    server._manager.wait(first["job_id"])
    server._manager.wait(second["job_id"])

    listed = server.mcp.tools["list_jobs"](limit=1)
    assert listed["count"] == 1
    assert len(listed["jobs"]) == 1
    assert server.mcp.tools["get_job_log"](first["job_id"], tail=0)["log"] == ""
