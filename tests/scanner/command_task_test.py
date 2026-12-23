"""Unit tests for the command task runner."""

import contextlib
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
import tracemalloc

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


def testRunCommand_whenCommandExceedsTimeout_killsItAndReportsTimeout(
    tmp_path: pathlib.Path,
) -> None:
    result = command_task.run_command(
        command=f"echo started; sleep 30 & echo $! > {tmp_path}/pid; wait",
        timeout=datetime.timedelta(seconds=1),
    )

    assert _is_dead_or_zombie(int((tmp_path / "pid").read_text())) is True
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
        command="echo $$; exec sleep 30",
        timeout=datetime.timedelta(seconds=1),
    )

    pid = int(result["stdout"])
    try:
        assert _is_dead_or_zombie(pid) is False
        assert result["timed_out"] is True
        assert result["exit_code"] is None
        assert result["duration_seconds"] < 6
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def testRunCommand_whenTheScannerStops_killsTheCommandAndRaises(
    tmp_path: pathlib.Path,
) -> None:
    pid_file = tmp_path / "pid"
    stopped = threading.Event()

    def _stop_once_the_command_runs() -> None:
        for _ in range(200):
            if pid_file.exists() is True and pid_file.read_text() != "":
                break
            time.sleep(0.05)
        stopped.set()

    threading.Thread(target=_stop_once_the_command_runs, daemon=True).start()

    with pytest.raises(command_task.ScannerStoppedError, match="ended the command"):
        command_task.run_command(
            command=f"sleep 30 & echo $! > {pid_file}; wait", stopped=stopped
        )

    assert _is_dead_or_zombie(int(pid_file.read_text())) is True


def testRunCommand_whenTheScannerAlreadyStopped_raisesWithoutStartingTheCommand(
    tmp_path: pathlib.Path, mocker: plugin.MockerFixture
) -> None:
    popen = mocker.spy(subprocess, "Popen")
    stopped = threading.Event()
    stopped.set()

    with pytest.raises(command_task.ScannerStoppedError):
        command_task.run_command(command=f"touch {tmp_path}/started", stopped=stopped)

    popen.assert_not_called()


def testRunCommand_whenTheScannerHasNoUmask_createsFilesOnlyTheirOwnerCanWrite(
    tmp_path: pathlib.Path,
) -> None:
    scanner_umask = os.umask(0)
    try:
        command_task.run_command(command=f"touch {tmp_path}/created")
    finally:
        os.umask(scanner_umask)

    assert stat.S_IMODE((tmp_path / "created").stat().st_mode) & 0o022 == 0


def testRunCommand_whenTheScannerStartedWithAStricterUmask_keepsItEvenAsADaemon(
    tmp_path: pathlib.Path,
) -> None:
    daemon = (
        "import os; from ostorlab.scanner import command_task; os.umask(0); "
        f"command_task.run_command('touch {tmp_path}/created')"
    )

    subprocess.run([sys.executable, "-c", daemon], umask=0o077, check=True)

    assert stat.S_IMODE((tmp_path / "created").stat().st_mode) == 0o600


def testRunCommand_whenOutputExceedsCap_truncatesOutput() -> None:
    result = command_task.run_command(
        command="head -c 100 /dev/zero | tr '\\0' a", max_output_bytes=10
    )

    assert result["stdout"] == "a" * 10
    assert result["truncated"] is True
    assert result["exit_code"] == 0


def testRunCommand_whenOutputIsExactlyTheCap_isNotTruncated() -> None:
    result = command_task.run_command(
        command="head -c 10 /dev/zero | tr '\\0' a", max_output_bytes=10
    )

    assert result["stdout"] == "a" * 10
    assert result["truncated"] is False


def testRunCommand_whenOutputExceedsCap_neverStoresMoreThanTheCap() -> None:
    tracemalloc.start()
    try:
        result = command_task.run_command(
            command="head -c 10000000 /dev/zero | tr '\\0' a; echo done >&2; exit 4",
            max_output_bytes=10,
        )
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak_bytes < 1_000_000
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


def testRunCommand_whenChildEscapesTheProcessGroupWithOutputOpen_returnsOnceTheShellExits(
    tmp_path: pathlib.Path,
) -> None:
    escaped = tmp_path / "escaped"
    escape = (
        f"{sys.executable} -c 'import os, pathlib, time; os.setsid(); "
        f'pathlib.Path("{escaped}").touch(); time.sleep(30)\''
    )

    result = command_task.run_command(
        command=f"{escape} & echo $!; until [ -e {escaped} ]; do sleep 0.1; done; echo started",
        timeout=datetime.timedelta(seconds=25),
    )

    output = result["stdout"].splitlines()
    escaped_pid = int(output[0])
    try:
        assert output[1:] == ["started"]
        assert _is_dead_or_zombie(escaped_pid) is False
        assert result["exit_code"] == 0
        assert result["timed_out"] is False
        assert result["duration_seconds"] < 15
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(escaped_pid, signal.SIGKILL)


def testRunCommand_whenWaitRaises_killsTheCommandBeforeRaising(
    mocker: plugin.MockerFixture,
) -> None:
    wait = subprocess.Popen.wait
    waited: list[subprocess.Popen[bytes]] = []

    def _interrupted_wait(
        process: subprocess.Popen[bytes], timeout: float | None = None
    ) -> int:
        waited.append(process)
        if len(waited) == 1:
            raise RuntimeError("interrupted")
        return wait(process, timeout)

    mocker.patch.object(
        subprocess.Popen, "wait", autospec=True, side_effect=_interrupted_wait
    )

    with pytest.raises(RuntimeError):
        command_task.run_command(command="sleep 30")

    assert waited[0].returncode == -signal.SIGKILL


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
