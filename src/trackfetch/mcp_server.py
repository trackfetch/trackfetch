# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP stdio server exposing trackfetch jobs to AI agents.

The server is a thin layer over :mod:`trackfetch.bridge`: it queues jobs on a
single background worker, persists job state under the user state directory
and exposes the results through MCP tools. stdout is reserved for the MCP
protocol; diagnostics go to stderr only.
"""

import functools
import importlib
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import bridge


def _load_sdk():
    """Load the official MCP SDK, supporting both 1.x FastMCP and 2.x MCPServer."""
    try:
        server_module = importlib.import_module("mcp.server.fastmcp")
        exceptions_module = importlib.import_module("mcp.server.fastmcp.exceptions")
    except ImportError:
        server_module = importlib.import_module("mcp.server.mcpserver")
        exceptions_module = importlib.import_module("mcp.server.mcpserver.exceptions")

    exports = vars(server_module)
    server_class = exports.get("FastMCP") or exports["MCPServer"]
    return server_class, exceptions_module.ToolError


FastMCP, ToolError = _load_sdk()

__all__ = ["JobManager", "main", "mcp"]

STATE_ENV = "TRACKFETCH_MCP_STATE_DIR"
SECRET_KEY_RE = re.compile(
    r"(secret|token|password|passwd|authorization|api[_-]?key)",
    re.IGNORECASE,
)
SECRET_TEXT_RE = re.compile(
    r"""(?i)\b(client[_-]?secret|secret|token|password|authorization)"""
    r"""(\s*[=:]\s*)(["']?)([^\s,;"']+)\3"""
)
MAX_LIST_LIMIT = 200
MAX_LOG_TAIL = 2000


def _iso(timestamp=None):
    timestamp = time.time() if timestamp is None else timestamp
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _default_state_dir():
    override = os.getenv(STATE_ENV)

    if override:
        return Path(override).expanduser()

    xdg = os.getenv("XDG_STATE_HOME")

    if xdg:
        return Path(xdg).expanduser() / "trackfetch" / "mcp"

    return Path.home() / ".local" / "state" / "trackfetch" / "mcp"


def _collect_secrets(config):
    values = set()
    env_secret = os.getenv("SPOTIFY_CLIENT_SECRET")

    if env_secret:
        values.add(env_secret)

    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if SECRET_KEY_RE.search(str(key)):
                    if isinstance(item, str) and item:
                        values.add(item)

                visit(item)

        elif isinstance(value, (list, tuple)):
            for item in value:
                visit(item)

    visit(config)
    return tuple(sorted(values, key=len, reverse=True))


def _redact_text(text, secrets=()):
    if not isinstance(text, str):
        return text

    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")

    return SECRET_TEXT_RE.sub(r"\1\2***", text)


def _redact(value, secrets=()):
    if isinstance(value, dict):
        result = {}

        for key, item in value.items():
            if SECRET_KEY_RE.search(str(key)):
                result[key] = "***"
            else:
                result[key] = _redact(item, secrets)

        return result

    if isinstance(value, (list, tuple)):
        return [_redact(item, secrets) for item in value]

    if isinstance(value, str):
        return _redact_text(value, secrets)

    return value


class JobManager:
    """Single-worker job queue with JSON/JSONL persistence."""

    def __init__(self, state_dir=None):
        self.state_dir = Path(state_dir) if state_dir is not None else _default_state_dir()
        self._lock = threading.RLock()
        self._jobs = {}
        self._events = {}
        self._seq = {}
        self._configs = {}
        self._secrets = {}
        self._cancels = {}
        self._queue = queue.Queue()
        self._worker = None
        self._load_existing()

    # -- persistence -----------------------------------------------------
    def _jobs_dir(self):
        return self.state_dir / "jobs"

    def _job_dir(self, job_id):
        return self._jobs_dir() / job_id

    def _persist_job(self, job):
        job_dir = self._job_dir(job["job_id"])
        job_dir.mkdir(parents=True, exist_ok=True)
        target = job_dir / "job.json"
        temporary = job_dir / "job.json.tmp"
        temporary.write_text(
            json.dumps(job, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, target)

    def _append_event_file(self, job_id, record):
        job_dir = self._job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)

        with (job_dir / "events.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    def _write_log(self, job_id, message, secrets=()):
        with self._lock:
            job = self._jobs.get(job_id)

            if job is None:
                return

            path = Path(job["log_path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            line = f"{_iso()} {_redact_text(str(message), secrets)}\n"

            with path.open("a", encoding="utf-8") as file:
                file.write(line)

    def _load_existing(self):
        jobs_dir = self._jobs_dir()

        if not jobs_dir.is_dir():
            return

        for job_dir in sorted(jobs_dir.iterdir()):
            if not job_dir.is_dir():
                continue

            job_file = job_dir / "job.json"

            if not job_file.is_file():
                continue

            try:
                data = json.loads(job_file.read_text(encoding="utf-8"))

            except (OSError, ValueError, TypeError):
                continue

            if not isinstance(data, dict) or not isinstance(data.get("job_id"), str):
                continue

            job_id = data["job_id"]
            data.setdefault("status", "failed")
            data.setdefault("params", {"songs": [], "config": {}, "output": None})
            data.setdefault("total", 0)
            data.setdefault("success", 0)
            data.setdefault("skipped", 0)
            data.setdefault("failed", 0)
            data.setdefault("progress", {"index": 0, "total": data.get("total", 0)})
            data.setdefault("current", None)
            data.setdefault("result", None)
            data.setdefault("error", None)
            data.setdefault("cancel_requested", False)
            data.setdefault("created_at", _iso())
            data.setdefault("started_at", None)
            data.setdefault("finished_at", None)
            data.setdefault("updated_at", data.get("created_at"))
            data["log_path"] = str(job_dir / "log.txt")

            events = []
            events_file = job_dir / "events.jsonl"

            if events_file.is_file():
                try:
                    for line in events_file.read_text(encoding="utf-8").splitlines():
                        if not line.strip():
                            continue

                        try:
                            event = json.loads(line)

                        except ValueError:
                            continue

                        if isinstance(event, dict) and isinstance(event.get("seq"), int):
                            events.append(event)

                except OSError:
                    events = []

            self._jobs[job_id] = data
            self._events[job_id] = events
            self._seq[job_id] = max((event["seq"] for event in events), default=0)

            if data.get("status") in ("queued", "running"):
                data["status"] = "failed"
                data["error"] = "Interrupted by server restart"
                data["cancel_requested"] = False
                data["finished_at"] = _iso()
                data["updated_at"] = data["finished_at"]
                self._persist_job(data)
                self._write_log(job_id, "job interrupted by server restart")

    # -- helpers ---------------------------------------------------------
    def _require_job(self, job_id):
        if not isinstance(job_id, str) or job_id not in self._jobs:
            raise KeyError(f"Unknown job_id: {job_id!r}")

        return self._jobs[job_id]

    def _state(self, job):
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "total": job["total"],
            "success": job["success"],
            "skipped": job["skipped"],
            "failed": job["failed"],
            "progress": dict(job["progress"]),
            "current": job.get("current"),
            "result": job["result"],
            "error": job["error"],
            "cancel_requested": job["cancel_requested"],
            "params": job["params"],
            "log_path": job["log_path"],
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "updated_at": job["updated_at"],
        }

    def _make_emit(self, job_id):
        def emit(event):
            with self._lock:
                job = self._jobs.get(job_id)

                if job is None:
                    return

                secrets = self._secrets.get(job_id, ())
                safe_event = _redact(event, secrets)
                seq = self._seq.get(job_id, 0) + 1
                self._seq[job_id] = seq
                record = {"seq": seq, **safe_event}
                self._events.setdefault(job_id, []).append(record)
                self._append_event_file(job_id, record)
                self._apply_event(job, record, secrets)
                job["updated_at"] = _iso()
                self._persist_job(job)

        return emit

    def _apply_event(self, job, event, secrets):
        event_type = event.get("type")

        if event_type == "started":
            total = event.get("total")

            if isinstance(total, int):
                job["total"] = total
                job["progress"]["total"] = total

        elif event_type == "track_started":
            job["progress"] = {
                "index": event.get("index", 0),
                "total": event.get("total", job["total"]),
            }
            job["current"] = {
                "index": event.get("index"),
                "artist": event.get("artist"),
                "title": event.get("title"),
                "song": event.get("song"),
            }

        elif event_type == "track_finished":
            status = event.get("status")

            if status == "success":
                job["success"] += 1

            elif status == "skipped":
                job["skipped"] += 1

            elif status == "failed":
                job["failed"] += 1

            job["progress"] = {
                "index": event.get("index", job["progress"].get("index", 0)),
                "total": event.get("total", job["total"]),
            }
            job["current"] = None

        elif event_type == "finished":
            job["result"] = {
                "success": event.get("success", 0),
                "skipped": event.get("skipped", 0),
                "failed": event.get("failed", 0),
                "total": event.get("total", job["total"]),
                "done_file": event.get("done_file"),
                "failed_file": event.get("failed_file"),
                "cancelled": bool(event.get("cancelled")),
            }
            job["success"] = job["result"]["success"]
            job["skipped"] = job["result"]["skipped"]
            job["failed"] = job["result"]["failed"]
            job["total"] = job["result"]["total"]
            job["progress"]["total"] = job["total"]
            job["cancel_requested"] = False

            if job["result"]["cancelled"]:
                job["status"] = "cancelled"

            else:
                job["status"] = "finished"

            job["finished_at"] = _iso()

        if event_type == "track_finished" and event.get("status") == "failed":
            self._write_log(
                job["job_id"],
                f"track failed: {event.get('song')} - {event.get('reason')}",
                secrets,
            )

    # -- worker ----------------------------------------------------------
    def _ensure_worker(self):
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(
                target=self._worker_loop,
                name="trackfetch-mcp-worker",
                daemon=True,
            )
            self._worker.start()

    def _worker_loop(self):
        while True:
            job_id = self._queue.get()

            try:
                self._execute(job_id)

            except Exception as error:  # pragma: no cover - worker safety net
                self._fail_job(job_id, error)

            finally:
                self._queue.task_done()

    def _fail_job(self, job_id, error):
        with self._lock:
            job = self._jobs.get(job_id)

            if job is None:
                return

            secrets = self._secrets.get(job_id, ())

            if job["status"] not in ("finished", "failed", "cancelled"):
                job["status"] = "failed"
                job["error"] = _redact_text(str(error), secrets)
                job["finished_at"] = _iso()
                job["updated_at"] = job["finished_at"]
                job["cancel_requested"] = False
                self._persist_job(job)

            self._write_log(job_id, f"job failed: {error}", secrets)

    def _execute(self, job_id):
        with self._lock:
            job = self._jobs.get(job_id)

            if job is None or job["status"] != "queued":
                return

            config = self._configs.get(job_id, {})
            songs = [tuple(item) for item in job["params"]["songs"]]
            cancel = self._cancels.setdefault(job_id, threading.Event())
            job["status"] = "running"
            job["started_at"] = _iso()
            job["updated_at"] = job["started_at"]
            self._persist_job(job)
            self._write_log(job_id, "job started", self._secrets.get(job_id, ()))

        try:
            result = bridge.run(config, songs, self._make_emit(job_id), cancel)

        except Exception as error:
            self._fail_job(job_id, error)
            self._cleanup(job_id)
            return

        with self._lock:
            job = self._jobs.get(job_id)

            if job is not None and job["status"] == "running" and isinstance(result, dict):
                result = _redact(result, self._secrets.get(job_id, ()))
                cancelled = bool(result.get("cancelled"))
                job["result"] = {
                    "success": result.get("success", 0),
                    "skipped": result.get("skipped", 0),
                    "failed": result.get("failed", 0),
                    "total": result.get("total", job["total"]),
                    "done_file": result.get("done_file"),
                    "failed_file": result.get("failed_file"),
                    "cancelled": cancelled,
                }
                job["success"] = job["result"]["success"]
                job["skipped"] = job["result"]["skipped"]
                job["failed"] = job["result"]["failed"]
                job["total"] = job["result"]["total"]
                job["progress"]["total"] = job["total"]
                job["status"] = "cancelled" if cancelled else "finished"
                job["finished_at"] = _iso()
                job["updated_at"] = job["finished_at"]
                job["cancel_requested"] = False
                self._persist_job(job)

            if job is not None:
                outcome = "cancelled" if job["status"] == "cancelled" else "finished"
                self._write_log(
                    job_id,
                    f"job {outcome}",
                    self._secrets.get(job_id, ()),
                )

        self._cleanup(job_id)

    def _cleanup(self, job_id):
        with self._lock:
            self._configs.pop(job_id, None)
            self._cancels.pop(job_id, None)

    # -- public API ------------------------------------------------------
    def start_download(self, songs, config=None, output=None):
        parsed_songs = [[artist, title] for artist, title in bridge.parse_songs(songs)]
        normalized = bridge.validate_config(config)

        if output is not None:
            if not isinstance(output, (str, Path)) or not str(output).strip():
                raise ValueError("output must be a non-empty path")

            normalized["output"] = str(Path(output).expanduser())

        with self._lock:
            job_id = uuid.uuid4().hex[:12]
            now = _iso()
            secrets = _collect_secrets(normalized)
            params = {
                "songs": parsed_songs,
                "config": _redact(normalized, secrets),
                "output": normalized.get("output"),
            }
            job = {
                "job_id": job_id,
                "status": "queued",
                "params": params,
                "total": len(parsed_songs),
                "success": 0,
                "skipped": 0,
                "failed": 0,
                "progress": {"index": 0, "total": len(parsed_songs)},
                "current": None,
                "result": None,
                "error": None,
                "cancel_requested": False,
                "created_at": now,
                "started_at": None,
                "finished_at": None,
                "updated_at": now,
                "log_path": str(self._job_dir(job_id) / "log.txt"),
            }
            self._jobs[job_id] = job
            self._events[job_id] = []
            self._seq[job_id] = 0
            self._configs[job_id] = normalized
            self._secrets[job_id] = secrets
            self._cancels[job_id] = threading.Event()
            self._persist_job(job)
            self._write_log(job_id, "job queued", secrets)
            self._queue.put(job_id)
            self._ensure_worker()

        return {"job_id": job_id, "status": "queued", "total": len(parsed_songs)}

    def get_job(self, job_id, after_seq=0):
        if isinstance(after_seq, bool) or not isinstance(after_seq, int):
            raise ValueError("after_seq must be an integer")

        with self._lock:
            job = self._require_job(job_id)
            state = self._state(job)
            events = [
                dict(event)
                for event in self._events.get(job_id, [])
                if event.get("seq", 0) > after_seq
            ]
            state["events"] = events
            state["next_seq"] = self._seq.get(job_id, 0)
            return state

    def cancel_job(self, job_id):
        with self._lock:
            job = self._require_job(job_id)

            if job["status"] in ("finished", "failed", "cancelled"):
                return self.get_job(job_id, after_seq=self._seq.get(job_id, 0))

            cancel = self._cancels.setdefault(job_id, threading.Event())
            cancel.set()
            job["cancel_requested"] = True

            if job["status"] == "queued":
                job["status"] = "cancelled"
                job["result"] = {
                    "success": 0,
                    "skipped": 0,
                    "failed": 0,
                    "total": job["total"],
                    "done_file": None,
                    "failed_file": None,
                    "cancelled": True,
                }
                job["finished_at"] = _iso()
                self._write_log(job_id, "job cancelled while queued", self._secrets.get(job_id, ()))

            job["updated_at"] = _iso()
            self._persist_job(job)
            return self.get_job(job_id, after_seq=self._seq.get(job_id, 0))

    def list_jobs(self, limit=20):
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("limit must be an integer")

        limit = min(max(limit, 0), MAX_LIST_LIMIT)

        with self._lock:
            jobs = sorted(
                self._jobs.values(),
                key=lambda item: (item.get("created_at") or "", item["job_id"]),
                reverse=True,
            )

            result = []

            for job in jobs[:limit]:
                result.append(
                    {
                        "job_id": job["job_id"],
                        "status": job["status"],
                        "total": job["total"],
                        "success": job["success"],
                        "skipped": job["skipped"],
                        "failed": job["failed"],
                        "progress": dict(job["progress"]),
                        "error": job["error"],
                        "created_at": job["created_at"],
                        "updated_at": job["updated_at"],
                        "finished_at": job["finished_at"],
                    }
                )

            return {"jobs": result, "count": len(result)}

    def get_job_log(self, job_id, tail=200):
        if isinstance(tail, bool) or not isinstance(tail, int):
            raise ValueError("tail must be an integer")

        if tail < 0:
            raise ValueError("tail must not be negative")

        tail = min(tail, MAX_LOG_TAIL)

        with self._lock:
            job = self._require_job(job_id)
            path = Path(job["log_path"])
            secrets = self._secrets.get(job_id, ())

            if tail == 0 or not path.is_file():
                text = ""

            else:
                try:
                    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

                except OSError as error:
                    raise ValueError(f"Cannot read job log: {error}") from None

                text = _redact_text("\n".join(lines[-tail:]), secrets)

            return {"job_id": job_id, "log": text}

    def wait(self, job_id, timeout=5.0):
        """Wait until a job leaves queued/running (used by tests and embedders)."""
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            with self._lock:
                job = self._require_job(job_id)

                if job["status"] not in ("queued", "running"):
                    return self._state(job)

            time.sleep(0.01)

        raise TimeoutError(f"Timed out waiting for job {job_id}")


def _tool_error(code, message):
    payload = {"error": {"code": code, "message": message}}
    return ToolError(json.dumps(payload, ensure_ascii=False))


def _handle_errors(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)

        except ToolError:
            raise

        except KeyError as error:
            message = error.args[0] if error.args else str(error)
            raise _tool_error("not_found", str(message)) from None

        except ValueError as error:
            raise _tool_error("invalid_argument", str(error)) from None

        except Exception as error:  # noqa: BLE001
            raise _tool_error("internal_error", str(error)) from None

    return wrapper


mcp = FastMCP("trackfetch")
_manager = JobManager()


@mcp.tool()
def get_config_schema() -> dict:
    """Return the schema of every supported trackfetch configuration key."""
    return bridge.config_schema()


@mcp.tool()
@_handle_errors
def start_download(songs: list, config: dict | None = None, output: str | None = None) -> dict:
    """Queue a download job and return its job_id immediately."""
    return _manager.start_download(songs, config=config, output=output)


@mcp.tool()
@_handle_errors
def get_job(job_id: str, after_seq: int = 0) -> dict:
    """Return job state, counters, progress and events newer than after_seq."""
    return _manager.get_job(job_id, after_seq=after_seq)


@mcp.tool()
@_handle_errors
def cancel_job(job_id: str) -> dict:
    """Request cancellation of a queued or running job."""
    return _manager.cancel_job(job_id)


@mcp.tool()
@_handle_errors
def list_jobs(limit: int = 20) -> dict:
    """List recent download jobs, newest first."""
    return _manager.list_jobs(limit=limit)


@mcp.tool()
@_handle_errors
def get_job_log(job_id: str, tail: int = 200) -> dict:
    """Return the last lines of a job log with secrets redacted."""
    return _manager.get_job_log(job_id, tail=tail)


@mcp.resource("trackfetch://config/schema")
def config_schema_resource() -> str:
    """The trackfetch configuration schema as JSON."""
    return json.dumps(bridge.config_schema(), ensure_ascii=False, indent=2)


def main():
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
