"""Unit tests for the command task runner."""

import datetime
import sys

import pytest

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
