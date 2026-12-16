# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess
import sys

from ...core.tools import tool_env


def run_streaming(command, limit=8000):
    """Run a command, echoing stderr live and returning ``(returncode, tail)``."""
    process = subprocess.Popen(
        command,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=tool_env(),
    )
    captured = []

    try:
        for line in process.stderr:
            sys.stderr.write(line)
            sys.stderr.flush()
            captured.append(line)

        returncode = process.wait()

    except BaseException:
        process.kill()
        process.wait()
        raise

    finally:
        process.stderr.close()

    return returncode, "".join(captured)[-limit:].strip()


__all__ = ["run_streaming"]
