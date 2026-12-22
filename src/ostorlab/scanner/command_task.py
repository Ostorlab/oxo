"""Runs a shell command the platform queued for the scanner and captures its bounded output."""

import datetime
import os
import selectors
import signal
import subprocess
import threading
import time
from typing import IO
from typing import TypedDict

# Guesses, not measured: long enough for network diagnostics, small enough to keep results readable.
COMMAND_TIMEOUT = datetime.timedelta(seconds=300)
MAX_OUTPUT_BYTES = 64 * 1024
READ_CHUNK_BYTES = 64 * 1024
READERS_GRACE = datetime.timedelta(seconds=1)


class CommandResult(TypedDict):
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    duration_seconds: float


def _drain(
    stream: IO[bytes], max_bytes: int, captured: bytearray, deadline: float
) -> None:
    """Read the stream until its end or the deadline, keeping its first bytes and one more.

    The deadline stops the read even when a process out of reach keeps the stream open.
    """
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(stream, selectors.EVENT_READ)
            while (remaining := deadline - time.monotonic()) > 0:
                if len(selector.select(timeout=remaining)) == 0:
                    continue
                chunk = os.read(stream.fileno(), READ_CHUNK_BYTES)
                if chunk == b"":
                    return
                if len(captured) <= max_bytes:
                    captured.extend(chunk[: max_bytes + 1 - len(captured)])
    # Popen closes the stream on exit, which can race a reader left on an escaped child's output.
    except (ValueError, OSError):
        return


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_command(
    command: str,
    timeout: datetime.timedelta = COMMAND_TIMEOUT,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
) -> CommandResult:
    """Run the command with a shell and return its exit code and its output, capped per stream.

    Reader threads keep only the first bytes of each stream and discard the rest while the command
    runs, so a verbose command cannot fill the scanner memory or disk. The command runs in its own
    session, so a timeout kills the processes it started too; the readers stop shortly after the
    timeout even when a process left that session and still holds the output open.
    """
    started = time.monotonic()
    deadline = started + timeout.total_seconds()
    # The grace lets the readers collect the last output of the processes killed at the deadline.
    readers_deadline = deadline + READERS_GRACE.total_seconds()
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
            threading.Thread(
                target=_drain,
                args=(stream, max_output_bytes, output, readers_deadline),
                daemon=True,
            )
            for stream, output in zip((process.stdout, process.stderr), outputs)
        ]
        for reader in readers:
            reader.start()
        try:
            exit_code: int | None = process.wait(timeout=timeout.total_seconds())
        except subprocess.TimeoutExpired:
            timed_out = True
            exit_code = None
        # The session belongs to this command only: kill what it left in the background too.
        _kill_group(process)
        for reader in readers:
            reader.join(timeout=max(deadline - time.monotonic(), 0))
        # A child that left the session can keep the output open after the shell exits.
        if any(reader.is_alive() for reader in readers):
            # The margin lets each reader finish its last read before Popen closes the streams.
            join_deadline = readers_deadline + READERS_GRACE.total_seconds()
            for reader in readers:
                reader.join(timeout=max(join_deadline - time.monotonic(), 0))
    stdout, stderr = outputs
    return {
        "exit_code": exit_code,
        "stdout": stdout[:max_output_bytes].decode(errors="replace"),
        "stderr": stderr[:max_output_bytes].decode(errors="replace"),
        "timed_out": timed_out,
        "truncated": len(stdout) > max_output_bytes or len(stderr) > max_output_bytes,
        "duration_seconds": round(time.monotonic() - started, 3),
    }


def is_successful(result: CommandResult) -> bool:
    return result["exit_code"] == 0 and result["timed_out"] is False
