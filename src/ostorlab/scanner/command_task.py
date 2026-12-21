"""Runs a shell command the platform queued for the scanner and captures its bounded output."""

import datetime
import os
import signal
import subprocess
import threading
import time
from typing import IO
from typing import Any

# Guesses, not measured: long enough for network diagnostics, small enough to keep results readable.
COMMAND_TIMEOUT = datetime.timedelta(seconds=300)
MAX_OUTPUT_BYTES = 64 * 1024
READ_CHUNK_BYTES = 64 * 1024


def _drain(stream: IO[bytes], max_bytes: int, captured: bytearray) -> None:
    """Read the stream to its end, keeping its first bytes and one more to detect truncation."""
    while chunk := os.read(stream.fileno(), READ_CHUNK_BYTES):
        if len(captured) <= max_bytes:
            captured.extend(chunk[: max_bytes + 1 - len(captured)])


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_command(
    command: str,
    timeout: datetime.timedelta = COMMAND_TIMEOUT,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Run the command with a shell and return its exit code and its output, capped per stream.

    Reader threads keep only the first bytes of each stream and discard the rest while the command
    runs, so a verbose command cannot fill the scanner memory or disk. The command runs in its own
    session, so a timeout kills the processes it started too.
    """
    started = time.monotonic()
    deadline = started + timeout.total_seconds()
    timed_out = False
    outputs = (bytearray(), bytearray())
    with subprocess.Popen(
        command,
        shell=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        readers = [
            threading.Thread(target=_drain, args=(stream, max_output_bytes, output))
            for stream, output in zip((process.stdout, process.stderr), outputs)
        ]
        for reader in readers:
            reader.start()
        try:
            exit_code: int | None = process.wait(timeout=timeout.total_seconds())
        except subprocess.TimeoutExpired:
            timed_out = True
            exit_code = None
            _kill_group(process)
        for reader in readers:
            reader.join(timeout=max(deadline - time.monotonic(), 0))
        # A background child can keep the output open after the shell exits.
        if any(reader.is_alive() for reader in readers):
            _kill_group(process)
            for reader in readers:
                reader.join()
    stdout, stderr = outputs
    return {
        "exit_code": exit_code,
        "stdout": stdout[:max_output_bytes].decode(errors="replace"),
        "stderr": stderr[:max_output_bytes].decode(errors="replace"),
        "timed_out": timed_out,
        "truncated": len(stdout) > max_output_bytes or len(stderr) > max_output_bytes,
        "duration_seconds": round(time.monotonic() - started, 3),
    }


def is_successful(result: dict[str, Any]) -> bool:
    return result["exit_code"] == 0 and result["timed_out"] is False
