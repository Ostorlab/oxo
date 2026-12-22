"""Unit tests for the command task runner."""

import datetime
import os
import sys
import time

import pytest
from pytest_mock import plugin

from ostorlab.scanner import command_task

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="The command runner uses a POSIX shell and process groups",
)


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


def testRunCommand_whenOutputExceedsCap_truncatesOutput() -> None:
    result = command_task.run_command(
        command="head -c 100 /dev/zero | tr '\\0' a", max_output_bytes=10
    )

    assert result["stdout"] == "a" * 10
    assert result["truncated"] is True
    assert result["exit_code"] == 0


def testRunCommand_whenOutputExceedsCap_neverStoresMoreThanTheCap(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "tempfile.TemporaryFile",
        side_effect=AssertionError("The output must not be spooled to disk."),
    )

    result = command_task.run_command(
        command="head -c 1000000 /dev/zero | tr '\\0' a; echo done >&2; exit 4",
        max_output_bytes=10,
    )

    assert result["stdout"] == "a" * 10
    assert result["stderr"] == "done\n"
    assert result["truncated"] is True
    assert result["exit_code"] == 4


def testRunCommand_whenBackgroundChildKeepsOutputOpen_returnsAtTheTimeout() -> None:
    result = command_task.run_command(
        command="sleep 30 & echo started",
        timeout=datetime.timedelta(seconds=1),
    )

    assert result["stdout"] == "started\n"
    assert result["exit_code"] == 0
    assert result["duration_seconds"] < 10


def testRunCommand_whenChildEscapesTheProcessGroupWithOutputOpen_returnsAtTheTimeout() -> (
    None
):
    escape = f"{sys.executable} -c 'import os, time; os.setsid(); time.sleep(20)'"

    result = command_task.run_command(
        command=f"{escape} & echo started",
        timeout=datetime.timedelta(seconds=1),
    )

    assert result["stdout"] == "started\n"
    assert result["duration_seconds"] < 10


def testRunCommand_whenBackgroundChildClosesItsOutput_killsItWhenTheShellExits() -> (
    None
):
    result = command_task.run_command(command="sleep 300 >/dev/null 2>&1 & echo $!")

    child_pid = int(result["stdout"])
    with pytest.raises(ProcessLookupError):
        for _ in range(50):
            os.kill(child_pid, 0)
            time.sleep(0.1)


def testRunCommand_whenOnlyStderrExceedsCap_truncatesStderrAndKeepsStdout() -> None:
    result = command_task.run_command(
        command="echo hi; head -c 100 /dev/zero | tr '\\0' a >&2", max_output_bytes=10
    )

    assert result["stdout"] == "hi\n"
    assert result["stderr"] == "a" * 10
    assert result["truncated"] is True
