"""Runs a shell command the platform queued for the scanner and captures its bounded output."""

import datetime
import os
import signal
import subprocess
import tempfile
import time
from typing import IO
from typing import Any

# Guesses, not measured: long enough for network diagnostics, small enough to keep results readable.
COMMAND_TIMEOUT = datetime.timedelta(seconds=300)
MAX_OUTPUT_BYTES = 64 * 1024


def _read_capped(stream: IO[bytes], max_bytes: int) -> tuple[str, bool]:
    stream.seek(0)
    content = stream.read(max_bytes + 1)
    return content[:max_bytes].decode(errors="replace"), len(content) > max_bytes


def run_command(
    command: str,
    timeout: datetime.timedelta = COMMAND_TIMEOUT,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Run the command with a shell and return its exit code and its output, capped per stream.

    Output goes to temporary files so a verbose command cannot exhaust the scanner memory. The command
    runs in its own session, so a timeout kills the processes it started too.
    """
    started = time.monotonic()
    timed_out = False
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(
            command,
            shell=True,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
        )
        try:
            exit_code: int | None = process.wait(timeout=timeout.total_seconds())
        except subprocess.TimeoutExpired:
            timed_out = True
            exit_code = None
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        stdout_text, stdout_truncated = _read_capped(stdout, max_output_bytes)
        stderr_text, stderr_truncated = _read_capped(stderr, max_output_bytes)
    return {
        "exit_code": exit_code,
        "stdout": stdout_text,
        "stderr": stderr_text,
        "timed_out": timed_out,
        "truncated": stdout_truncated or stderr_truncated,
        "duration_seconds": round(time.monotonic() - started, 3),
    }


def is_successful(result: dict[str, Any]) -> bool:
    return result["exit_code"] == 0 and result["timed_out"] is False
