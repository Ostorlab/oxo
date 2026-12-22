"""Unit tests for the command task runner."""

import datetime
import errno
import os
import pathlib
import signal
import stat
import subprocess
import sys
import threading
import time

import psutil
import pytest
from pytest_mock import plugin

from ostorlab.scanner import command_task

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="The command runner uses a POSIX shell and process groups",
)


def _is_dead_or_zombie(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def testRunCommand_whenCommandSucceeds_returnsOutputAndZeroExitCode() -> None:
    result = command_task.run_command(command="echo hi")

    assert result["exit_code"] == 0
    assert result["stdout"] == "hi\n"
    assert result["stderr"] == ""
    assert result["timed_out"] is False
    assert result["truncated"] is False
    assert result["duration_seconds"] >= 0
    assert command_task.is_successful(result) is True


def testRunCommand_whenCommandFails_returnsExitCodeAndStderr() -> None:
    result = command_task.run_command(command="echo oops >&2; exit 3")

    assert result["exit_code"] == 3
    assert result["stderr"] == "oops\n"
    assert command_task.is_successful(result) is False


def testRunCommand_whenCommandExceedsTimeout_killsItAndReportsTimeout() -> None:
    result = command_task.run_command(
        command="echo started; sleep 30",
        timeout=datetime.timedelta(seconds=1),
    )

    assert result["timed_out"] is True
    assert result["exit_code"] is None
    assert result["stdout"] == "started\n"
    assert result["duration_seconds"] < 10
    assert command_task.is_successful(result) is False


def testRunCommand_whenTheCommandCannotBeKilled_reportsTheTimeoutWithoutWaitingForItsEnd(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        os, "killpg", side_effect=PermissionError(errno.EPERM, "Not permitted")
    )

    result = command_task.run_command(
        command="echo started; exec sleep 8",
        timeout=datetime.timedelta(seconds=1),
    )

    assert result["timed_out"] is True
    assert result["exit_code"] is None
    assert result["stdout"] == "started\n"
    assert result["duration_seconds"] < 6


def testRunCommand_whenTheScannerStops_killsTheCommandAndRaises(
    tmp_path: pathlib.Path,
) -> None:
    stopped = threading.Event()
    threading.Timer(0.5, stopped.set).start()
    started = time.monotonic()

    with pytest.raises(command_task.ScannerStoppedError):
        command_task.run_command(
            command=f"sleep 30 & echo $! > {tmp_path}/pid; wait", stopped=stopped
        )

    assert time.monotonic() - started < 10
    assert _is_dead_or_zombie(int((tmp_path / "pid").read_text())) is True


def testRunCommand_whenTheScannerHasNoUmask_createsFilesOnlyTheirOwnerCanWrite(
    tmp_path: pathlib.Path,
) -> None:
    scanner_umask = os.umask(0)
    try:
        command_task.run_command(command=f"touch {tmp_path}/created")
    finally:
        os.umask(scanner_umask)

    assert stat.S_IMODE((tmp_path / "created").stat().st_mode) == 0o644


def testRunCommand_whenOutputExceedsCap_truncatesOutput() -> None:
    result = command_task.run_command(
        command="head -c 100 /dev/zero | tr '\\0' a", max_output_bytes=10
    )

    assert result["stdout"] == "a" * 10
    assert result["truncated"] is True
    assert result["exit_code"] == 0


def testRunCommand_whenOutputExceedsCap_neverStoresMoreThanTheCap() -> None:
    result = command_task.run_command(
        command="head -c 1000000 /dev/zero | tr '\\0' a; echo done >&2; exit 4",
        max_output_bytes=10,
    )

    assert result["stdout"] == "a" * 10
    assert result["stderr"] == "done\n"
    assert result["truncated"] is True
    assert result["exit_code"] == 4


def testRunCommand_whenBackgroundChildKeepsOutputOpen_returnsOnceTheShellExits() -> (
    None
):
    result = command_task.run_command(
        command="sleep 30 & echo started",
        timeout=datetime.timedelta(seconds=1),
    )

    assert result["stdout"] == "started\n"
    assert result["exit_code"] == 0
    assert result["timed_out"] is False
    assert result["duration_seconds"] < 3


def testRunCommand_whenChildEscapesTheProcessGroupWithOutputOpen_returnsOnceTheShellExits() -> (
    None
):
    escape = f"{sys.executable} -c 'import os, time; os.setsid(); time.sleep(20)'"
    escaped_pid: int | None = None

    try:
        result = command_task.run_command(
            command=f"{escape} & echo $!; sleep 0.5; echo started",
            timeout=datetime.timedelta(seconds=10),
        )
        escaped_pid_line, started = result["stdout"].splitlines()
        escaped_pid = int(escaped_pid_line)

        assert started == "started"
        assert result["exit_code"] == 0
        assert result["timed_out"] is False
        assert result["duration_seconds"] < 5
    finally:
        if escaped_pid is not None:
            os.kill(escaped_pid, signal.SIGKILL)


def testRunCommand_whenShellExitsAndEscapedChildKeepsOutputOpen_returnsWithoutWaitingForTheTimeout() -> (
    None
):
    escape = f"{sys.executable} -c 'import os, time; os.setsid(); time.sleep(20)'"
    escaped_pid: int | None = None

    try:
        result = command_task.run_command(
            command=f"{escape} & echo $!; sleep 1; echo started",
            timeout=datetime.timedelta(seconds=15),
        )
        escaped_pid_line, started = result["stdout"].splitlines()
        escaped_pid = int(escaped_pid_line)

        assert started == "started"
        assert result["exit_code"] == 0
        assert result["duration_seconds"] < 6
    finally:
        if escaped_pid is not None:
            os.kill(escaped_pid, signal.SIGKILL)


def testRunCommand_whenWaitRaises_killsTheCommandBeforeRaising(
    mocker: plugin.MockerFixture,
) -> None:
    wait = subprocess.Popen.wait
    calls: list[float | None] = []

    def _interrupted_wait(
        process: subprocess.Popen[bytes], timeout: float | None = None
    ) -> int:
        calls.append(timeout)
        if len(calls) == 1:
            raise RuntimeError("interrupted")
        return wait(process, timeout)

    mocker.patch.object(
        subprocess.Popen, "wait", autospec=True, side_effect=_interrupted_wait
    )
    started = time.monotonic()

    with pytest.raises(RuntimeError):
        command_task.run_command(command="sleep 30")

    assert time.monotonic() - started < 5


def testRunCommand_whenBackgroundChildClosesItsOutput_killsItWhenTheShellExits() -> (
    None
):
    result = command_task.run_command(command="sleep 300 >/dev/null 2>&1 & echo $!")

    child_pid = int(result["stdout"])
    for _ in range(50):
        if _is_dead_or_zombie(child_pid) is True:
            break
        time.sleep(0.1)
    assert _is_dead_or_zombie(child_pid) is True


def testRunCommand_whenOnlyStderrExceedsCap_truncatesStderrAndKeepsStdout() -> None:
    result = command_task.run_command(
        command="echo hi; head -c 100 /dev/zero | tr '\\0' a >&2", max_output_bytes=10
    )

    assert result["stdout"] == "hi\n"
    assert result["stderr"] == "a" * 10
    assert result["truncated"] is True
