"""Runs a shell command the platform queued for the scanner and captures its bounded output."""

import contextlib
import datetime
import os
import selectors
import signal
import subprocess
import threading
import time
from typing import IO
from typing import TypedDict

from ostorlab import exceptions

# Guesses, not measured: long enough for network diagnostics, small enough to keep results readable.
COMMAND_TIMEOUT = datetime.timedelta(seconds=300)
MAX_OUTPUT_BYTES = 64 * 1024
READ_CHUNK_BYTES = 64 * 1024
READERS_GRACE = datetime.timedelta(seconds=1)
READERS_POLL = datetime.timedelta(milliseconds=100)
REAP_TIMEOUT = datetime.timedelta(seconds=1)
STOP_POLL = datetime.timedelta(milliseconds=500)


def _read_umask() -> int:
    umask = os.umask(0o077)
    os.umask(umask)
    return umask


# Other users of the host must not change the files a command creates, and the scanner may have been started with a
# stricter umask. Read on import, because the scanner has none once it runs as a daemon.
UMASK = 0o022 | _read_umask()


class ScannerStoppedError(exceptions.OstorlabError):
    """The scanner stopped before the end of the command."""


class CommandResult(TypedDict):
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    duration_seconds: float


def _drain(
    stream: IO[bytes], max_bytes: int, captured: bytearray, stop: threading.Event
) -> None:
    """Read the stream until its end or until stopped, keeping its first bytes and one more.

    The stop event ends the read even when a process out of reach keeps the stream open.
    """
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(stream, selectors.EVENT_READ)
            while stop.is_set() is False:
                if len(selector.select(timeout=READERS_POLL.total_seconds())) == 0:
                    continue
                chunk = os.read(stream.fileno(), READ_CHUNK_BYTES)
                if chunk == b"":
                    return
                if len(captured) <= max_bytes:
                    captured.extend(chunk[: max_bytes + 1 - len(captured)])
    # The stream is closed once the readers are told to stop, which can race a reader still on it.
    except (ValueError, OSError):
        return


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    # A command run with sudo is out of reach of a scanner that is not root.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


def _wait(
    process: subprocess.Popen[bytes],
    timeout: datetime.timedelta,
    stopped: threading.Event,
) -> int | None:
    """Wait for the exit code of the process, None when it did not end in time.

    Raises:
        ScannerStoppedError: the scanner stopped first.
    """
    deadline = time.monotonic() + timeout.total_seconds()
    while (remaining := deadline - time.monotonic()) > 0:
        if stopped.is_set() is True:
            raise ScannerStoppedError("The scanner stopped, which ended the command.")
        with contextlib.suppress(subprocess.TimeoutExpired):
            return process.wait(timeout=min(remaining, STOP_POLL.total_seconds()))
    return None


def run_command(
    command: str,
    timeout: datetime.timedelta = COMMAND_TIMEOUT,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
    stopped: threading.Event | None = None,
) -> CommandResult:
    """Run the command with a shell and return its exit code and its output, capped per stream.

    Reader threads keep only the first bytes of each stream and discard the rest while the command
    runs, so a verbose command cannot fill the scanner memory or disk. The command runs in its own
    session, so a timeout kills the processes it started too. The call never waits for a process it
    cannot kill, nor for one that left that session and still holds the output open.

    Raises:
        ScannerStoppedError: the stopped event was set before the end of the command, which is killed or never started.
    """
    if stopped is None:
        stopped = threading.Event()
    if stopped.is_set() is True:
        raise ScannerStoppedError("The scanner stopped before the command started.")
    started = time.monotonic()
    exit_code: int | None = None
    outputs = (bytearray(), bytearray())
    stop_readers = threading.Event()
    # Not a context manager: its exit waits for the end of the command without a limit.
    process = subprocess.Popen(
        command,
        shell=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        umask=UMASK,
    )
    streams = [
        stream for stream in (process.stdout, process.stderr) if stream is not None
    ]
    readers = [
        threading.Thread(
            target=_drain,
            args=(stream, max_output_bytes, output, stop_readers),
            daemon=True,
        )
        for stream, output in zip(streams, outputs)
    ]
    try:
        for reader in readers:
            reader.start()
        exit_code = _wait(process, timeout, stopped)
    finally:
        # The session belongs to this command only: kill what it left in the background too.
        _kill_group(process)
        # The grace lets the readers collect the last output of the killed processes; a process
        # that is still alive can keep the output open past it, and its later output is lost.
        readers_deadline = time.monotonic() + READERS_GRACE.total_seconds()
        for reader in readers:
            if reader.is_alive():
                reader.join(timeout=max(readers_deadline - time.monotonic(), 0))
        stop_readers.set()
        # The margin lets each reader finish its last read before the streams are closed.
        for reader in readers:
            if reader.is_alive():
                reader.join(timeout=READERS_GRACE.total_seconds())
        for stream in streams:
            stream.close()
        # Collect the killed process, so it does not stay a zombie.
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=REAP_TIMEOUT.total_seconds())
    stdout, stderr = outputs
    return {
        "exit_code": exit_code,
        "stdout": stdout[:max_output_bytes].decode(errors="replace"),
        "stderr": stderr[:max_output_bytes].decode(errors="replace"),
        "timed_out": exit_code is None,
        "truncated": len(stdout) > max_output_bytes or len(stderr) > max_output_bytes,
        "duration_seconds": round(time.monotonic() - started, 3),
    }


def is_successful(result: CommandResult) -> bool:
    return result["exit_code"] == 0 and result["timed_out"] is False
