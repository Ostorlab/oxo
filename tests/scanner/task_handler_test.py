"""Unit tests for the scanner task handler."""

import datetime
import json
import pathlib
import sys
import threading
import time
from typing import Any

import httpx
import psutil
import pytest
import tenacity
from pytest_mock import plugin

from ostorlab.apis import scanner_tasks
from ostorlab.apis.runners import runner as base_runner
from ostorlab.scanner import command_task
from ostorlab.scanner import reachability_task
from ostorlab.scanner import task_handler

PLATFORM_ENDPOINTS = {"scanning_engine_api": "https://scanner.example.com"}


def _runner(
    mocker: plugin.MockerFixture,
    tasks: list[Any],
    claim_error: Exception | None = None,
) -> Any:
    def _execute(request: Any) -> dict[str, Any]:
        if isinstance(request, scanner_tasks.ScannerTasksAPIRequest):
            return {"data": {"scannerTasks": tasks}}
        if (
            isinstance(request, scanner_tasks.ClaimScannerTaskAPIRequest)
            and claim_error is not None
        ):
            raise claim_error
        return {"data": {}}

    runner = mocker.MagicMock()
    runner.execute.side_effect = _execute
    return runner


def _completions(runner: Any) -> list[dict[str, Any]]:
    completions = []
    for call in runner.execute.call_args_list:
        request = call.kwargs["request"]
        if isinstance(request, scanner_tasks.CompleteScannerTaskAPIRequest):
            variables = json.loads(request.data["variables"])
            variables["result"] = json.loads(variables["result"])
            completions.append(variables)
    return completions


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="The command runner uses a POSIX shell and process groups",
)
def testProcessPendingTasks_whenCommandTask_claimsRunsAndCompletesIt(
    mocker: plugin.MockerFixture,
) -> None:
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "7",
                "kind": "COMMAND",
                "status": "PENDING",
                "payload": json.dumps({"command": "echo hi"}),
            }
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    requests = [call.kwargs["request"] for call in runner.execute.call_args_list]
    assert isinstance(requests[1], scanner_tasks.ClaimScannerTaskAPIRequest)
    assert json.loads(requests[1].data["variables"]) == {"taskId": 7}
    completions = _completions(runner)
    assert len(completions) == 1
    assert completions[0]["taskId"] == 7
    assert completions[0]["succeeded"] is True
    assert completions[0]["result"]["stdout"] == "hi\n"
    assert completions[0]["result"]["exit_code"] == 0


def testProcessPendingTasks_whenReachabilityTask_completesWithPlatformAndTargets(
    mocker: plugin.MockerFixture,
) -> None:
    run_reachability = mocker.patch.object(
        reachability_task,
        "run_reachability",
        return_value={
            "platform": [{"name": "scanning_engine_api", "checks": [{"ok": True}]}],
            "targets": [{"target": "10.0.0.1", "checks": [{"ok": False}]}],
        },
    )
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "8",
                "kind": "REACHABILITY",
                "status": "PENDING",
                "payload": json.dumps({"targets": ["10.0.0.1"]}),
            }
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    run_reachability.assert_called_once_with(
        platform_endpoints=PLATFORM_ENDPOINTS, targets=["10.0.0.1"], stopped=mocker.ANY
    )
    completions = _completions(runner)
    assert completions[0]["succeeded"] is True
    assert completions[0]["result"]["targets"][0]["target"] == "10.0.0.1"


def testProcessPendingTasks_whenClaimFails_skipsTheTask(
    mocker: plugin.MockerFixture,
) -> None:
    run_command = mocker.patch.object(command_task, "run_command")
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "9",
                "kind": "COMMAND",
                "status": "PENDING",
                "payload": json.dumps({"command": "echo hi"}),
            }
        ],
        claim_error=base_runner.ResponseError("Task 9 is RUNNING, not pending."),
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    run_command.assert_not_called()
    assert _completions(runner) == []


MALFORMED_RESPONSE_ERRORS = [
    ValueError("Expecting value: line 1 column 1 (char 0)"),
    AttributeError("'list' object has no attribute 'get'"),
    IndexError("list index out of range"),
]


@pytest.mark.parametrize("error", MALFORMED_RESPONSE_ERRORS)
def testProcessPendingTasks_whenClaimResponseIsMalformed_skipsTheTask(
    mocker: plugin.MockerFixture, error: Exception
) -> None:
    run_command = mocker.patch.object(command_task, "run_command")
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "9",
                "kind": "COMMAND",
                "status": "PENDING",
                "payload": json.dumps({"command": "echo hi"}),
            }
        ],
        claim_error=error,
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    run_command.assert_not_called()
    assert _completions(runner) == []


@pytest.mark.parametrize("error", MALFORMED_RESPONSE_ERRORS)
def testProcessPendingTasks_whenFetchResponseIsNotParsable_runsNothing(
    mocker: plugin.MockerFixture, error: Exception
) -> None:
    runner = mocker.MagicMock()
    runner.execute.side_effect = error
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    assert runner.execute.call_count == 1


def testProcessPendingTasks_whenRunningRaises_completesTaskAsFailedWithTheError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        command_task, "run_command", side_effect=OSError("No such file or directory")
    )
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "10",
                "kind": "COMMAND",
                "status": "PENDING",
                "payload": json.dumps({"command": "echo hi"}),
            }
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    completions = _completions(runner)
    assert completions[0]["succeeded"] is False
    assert completions[0]["result"] == {"error": "OSError: No such file or directory"}


def testProcessPendingTasks_whenKindIsUnknown_completesTaskAsFailed(
    mocker: plugin.MockerFixture,
) -> None:
    runner = _runner(
        mocker,
        tasks=[{"id": "11", "kind": "REBOOT", "status": "PENDING", "payload": "{}"}],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    completions = _completions(runner)
    assert completions[0]["succeeded"] is False
    assert "Unknown scanner task kind 'REBOOT'" in completions[0]["result"]["error"]


def testProcessPendingTasks_whenSeveralTasks_runsOldestFirst(
    mocker: plugin.MockerFixture,
) -> None:
    run_command = mocker.patch.object(
        command_task,
        "run_command",
        return_value={"exit_code": 0, "timed_out": False},
    )
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "13",
                "kind": "COMMAND",
                "payload": json.dumps({"command": "newer"}),
            },
            {
                "id": "12",
                "kind": "COMMAND",
                "payload": json.dumps({"command": "older"}),
            },
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    assert [call.kwargs["command"] for call in run_command.call_args_list] == [
        "older",
        "newer",
    ]


def testProcessPendingTasks_whenFetchFails_runsNothing(
    mocker: plugin.MockerFixture,
) -> None:
    runner = mocker.MagicMock()
    runner.execute.side_effect = httpx.ConnectError("unreachable")
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    runner.execute.assert_called_once()


@pytest.mark.parametrize(
    "response",
    [
        json.JSONDecodeError("Expecting value", "<html>", 0),
        ["unexpected"],
        {"data": ["unexpected"]},
        {"data": {"scannerTasks": {"id": "1"}}},
    ],
)
def testProcessPendingTasks_whenFetchResponseIsMalformed_runsNothing(
    mocker: plugin.MockerFixture, response: Any
) -> None:
    runner = mocker.MagicMock()
    if isinstance(response, Exception):
        runner.execute.side_effect = response
    else:
        runner.execute.return_value = response
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    runner.execute.assert_called_once()


def testStart_whenCalledOnce_keepsPolling(mocker: plugin.MockerFixture) -> None:
    mocker.patch.object(task_handler, "POLL_INTERVAL", datetime.timedelta(0))
    polled_again = threading.Event()
    process_pending_tasks = mocker.patch.object(
        task_handler.TaskHandler, "process_pending_tasks"
    )
    handler = task_handler.TaskHandler(
        runner=mocker.MagicMock(), platform_endpoints=PLATFORM_ENDPOINTS
    )

    def _process() -> None:
        if process_pending_tasks.call_count == 3:
            polled_again.set()

    process_pending_tasks.side_effect = _process

    handler.start()
    was_polled_again = polled_again.wait(timeout=5)
    handler.stop()

    assert was_polled_again is True


def testStart_whenTheWorkerIsAlive_doesNotStartAnotherOne(
    mocker: plugin.MockerFixture,
) -> None:
    started = threading.Event()
    release = threading.Event()

    def _process() -> None:
        started.set()
        release.wait(timeout=5)

    process_pending_tasks = mocker.patch.object(
        task_handler.TaskHandler, "process_pending_tasks", side_effect=_process
    )
    handler = task_handler.TaskHandler(
        runner=mocker.MagicMock(), platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.start()
    started.wait(timeout=5)
    handler.start()
    calls_count = process_pending_tasks.call_count
    release.set()
    handler.stop()

    assert calls_count == 1


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def testStart_whenTheWorkerCrashed_startsAnotherOne(
    mocker: plugin.MockerFixture,
) -> None:
    restarted = threading.Event()
    handler = task_handler.TaskHandler(
        runner=mocker.MagicMock(), platform_endpoints=PLATFORM_ENDPOINTS
    )

    def _process() -> None:
        if process_pending_tasks.call_count == 1:
            raise RuntimeError("unexpected")
        restarted.set()

    process_pending_tasks = mocker.patch.object(
        task_handler.TaskHandler, "process_pending_tasks", side_effect=_process
    )

    for _ in range(50):
        handler.start()
        if restarted.wait(timeout=0.1) is True:
            break
    handler.stop()

    assert restarted.is_set() is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="The command runner uses a POSIX shell and process groups",
)
def testStop_whileACommandRuns_killsItAndReportsIt(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    pid_file = tmp_path / "pid"
    payload = json.dumps({"command": f"echo $$ > {pid_file}; exec sleep 30"})
    runner = _runner(
        mocker, tasks=[{"id": "25", "kind": "COMMAND", "payload": payload}]
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.start()
    for _ in range(50):
        if pid_file.exists() is True and pid_file.read_text() != "":
            break
        time.sleep(0.1)
    handler.stop()

    assert psutil.pid_exists(int(pid_file.read_text())) is False
    [completion] = _completions(runner)
    assert completion["succeeded"] is False
    assert "The scanner stopped" in completion["result"]["error"]


def testStop_whileAReachabilityTaskRuns_failsItWithWhatIsChecked(
    mocker: plugin.MockerFixture,
) -> None:
    checking = threading.Event()
    release = threading.Event()

    def _check_target(target: str) -> dict[str, Any]:
        checking.set()
        release.wait(timeout=20)
        return {"target": target, "checks": []}

    mocker.patch.object(reachability_task, "check_target", side_effect=_check_target)
    mocker.patch.object(
        reachability_task,
        "check_endpoint",
        return_value={"name": "api", "checks": [{"check": "dns", "ok": True}]},
    )
    runner = _runner(mocker, tasks=[_reachability_task("27", ["10.0.0.5"])])
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints={"api": "https://api.example.com"}
    )

    handler.start()
    checking.wait(timeout=5)
    handler.stop()
    completions = _completions(runner)
    release.set()

    [completion] = completions
    assert completion["succeeded"] is False
    assert completion["result"]["platform"][0]["checks"][0]["ok"] is True
    [target] = completion["result"]["targets"]
    assert target["checks"][0]["error"] == "Not checked: the scanner stopped."


def testStop_whenFetchedTasksAreWaiting_doesNotRunThem(
    mocker: plugin.MockerFixture,
) -> None:
    fetching = threading.Event()
    fetched = threading.Event()

    def _execute(request: Any) -> dict[str, Any]:
        fetching.set()
        fetched.wait(timeout=5)
        return {"data": {"scannerTasks": [_reachability_task("26", [])]}}

    runner = mocker.MagicMock()
    runner.execute.side_effect = _execute
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.start()
    fetching.wait(timeout=5)
    threading.Timer(0.2, fetched.set).start()
    handler.stop()

    runner.execute.assert_called_once()


def testProcessPendingTasks_whenPayloadHasUnexpectedShape_completesTaskAsFailed(
    mocker: plugin.MockerFixture,
) -> None:
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "15",
                "kind": "REACHABILITY",
                "status": "PENDING",
                "payload": json.dumps(["10.0.0.1"]),
            }
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    completions = _completions(runner)
    assert completions[0]["taskId"] == 15
    assert completions[0]["succeeded"] is False
    assert (
        completions[0]["result"]["error"]
        == "ValueError: The task payload must be a JSON object."
    )


def testProcessPendingTasks_whenTaskIdIsMalformed_skipsItAndRunsTheOthers(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        command_task,
        "run_command",
        return_value={"exit_code": 0, "timed_out": False},
    )
    runner = _runner(
        mocker,
        tasks=[
            {"kind": "COMMAND", "payload": json.dumps({"command": "no id"})},
            {"id": "abc", "kind": "COMMAND", "payload": json.dumps({"command": "x"})},
            {"id": "16", "kind": "COMMAND", "payload": json.dumps({"command": "ok"})},
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    assert [completion["taskId"] for completion in _completions(runner)] == [16]


def testProcessPendingTasks_whenTaskEntryIsNotAMapping_skipsItAndRunsTheOthers(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        command_task,
        "run_command",
        return_value={"exit_code": 0, "timed_out": False},
    )
    runner = _runner(
        mocker,
        tasks=[
            None,
            "not a task",
            {"id": "17", "kind": "COMMAND", "payload": json.dumps({"command": "ok"})},
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    assert [completion["taskId"] for completion in _completions(runner)] == [17]


def testProcessPendingTasks_whenTasksHaveCreatedTime_runsOldestCreatedFirst(
    mocker: plugin.MockerFixture,
) -> None:
    run_command = mocker.patch.object(
        command_task,
        "run_command",
        return_value={"exit_code": 0, "timed_out": False},
    )
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "20",
                "kind": "COMMAND",
                "createdTime": "2026-12-01T10:00:00+00:00",
                "payload": json.dumps({"command": "older"}),
            },
            {
                "id": "18",
                "kind": "COMMAND",
                "createdTime": "2026-12-02T10:00:00+00:00",
                "payload": json.dumps({"command": "newer"}),
            },
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    assert [call.kwargs["command"] for call in run_command.call_args_list] == [
        "older",
        "newer",
    ]


def testProcessPendingTasks_whenCreatedTimeIsNotAString_runsEveryTaskWithoutRaising(
    mocker: plugin.MockerFixture,
) -> None:
    run_command = mocker.patch.object(
        command_task,
        "run_command",
        return_value={"exit_code": 0, "timed_out": False},
    )
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "9",
                "kind": "COMMAND",
                "createdTime": "2026-12-01T10:00:00+00:00",
                "payload": json.dumps({"command": "dated"}),
            },
            {
                "id": "7",
                "kind": "COMMAND",
                "createdTime": {"at": "2026-12-01"},
                "payload": json.dumps({"command": "object"}),
            },
            {
                "id": "5",
                "kind": "COMMAND",
                "createdTime": 1764583200,
                "payload": json.dumps({"command": "number"}),
            },
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    assert [call.kwargs["command"] for call in run_command.call_args_list] == [
        "number",
        "object",
        "dated",
    ]


def _reachability_task(task_id: str, targets: Any) -> dict[str, Any]:
    return {
        "id": task_id,
        "kind": "REACHABILITY",
        "status": "PENDING",
        "payload": json.dumps({"targets": targets}),
    }


@pytest.mark.parametrize(
    "targets",
    [
        "example.com",
        ["example.com", 42],
        {"host": "example.com"},
        ["example.com", ""],
        ["   "],
        "",
        0,
        {},
        False,
    ],
)
def testProcessPendingTasks_whenReachabilityTargetsAreNotAListOfStrings_completesTaskAsFailed(
    mocker: plugin.MockerFixture, targets: Any
) -> None:
    run_reachability = mocker.patch.object(reachability_task, "run_reachability")
    runner = _runner(mocker, tasks=[_reachability_task("21", targets)])
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    run_reachability.assert_not_called()
    completions = _completions(runner)
    assert completions[0]["succeeded"] is False
    assert completions[0]["result"]["error"] == (
        "ValueError: The reachability targets must be a list of non-empty strings."
    )


def _completing_runner(
    mocker: plugin.MockerFixture, completion_errors: list[Exception]
) -> Any:
    def _execute(request: Any) -> dict[str, Any]:
        if isinstance(request, scanner_tasks.ScannerTasksAPIRequest):
            return {"data": {"scannerTasks": [_reachability_task("22", [])]}}
        if (
            isinstance(request, scanner_tasks.CompleteScannerTaskAPIRequest)
            and len(completion_errors) > 0
        ):
            raise completion_errors.pop(0)
        return {"data": {}}

    mocker.patch.object(
        reachability_task,
        "run_reachability",
        return_value={"platform": [], "targets": []},
    )
    runner = mocker.MagicMock()
    runner.execute.side_effect = _execute
    return runner


@pytest.mark.parametrize(
    "error",
    [
        base_runner.ResponseError("Bad gateway", status_code=502),
        httpx.ConnectError("unreachable"),
        httpx.ReadTimeout("timed out"),
    ],
)
def testProcessPendingTasks_whenCompletionFailsTransiently_retriesIt(
    mocker: plugin.MockerFixture, error: Exception
) -> None:
    runner = _completing_runner(mocker, completion_errors=[error])
    handler = task_handler.TaskHandler(
        runner=runner,
        platform_endpoints=PLATFORM_ENDPOINTS,
        retry_wait=tenacity.wait_none(),
    )

    handler.process_pending_tasks()

    assert len(_completions(runner)) == 2


def testProcessPendingTasks_whenCompletionKeepsFailing_givesUpAfterTheLastAttempt(
    mocker: plugin.MockerFixture,
) -> None:
    errors: list[Exception] = [
        base_runner.ResponseError("Bad gateway", status_code=502)
        for _ in range(task_handler.COMPLETE_ATTEMPTS + 1)
    ]
    runner = _completing_runner(mocker, completion_errors=errors)
    handler = task_handler.TaskHandler(
        runner=runner,
        platform_endpoints=PLATFORM_ENDPOINTS,
        retry_wait=tenacity.wait_none(),
    )

    handler.process_pending_tasks()

    assert len(_completions(runner)) == task_handler.COMPLETE_ATTEMPTS


def testProcessPendingTasks_whenCompletionIsRejected_doesNotRetry(
    mocker: plugin.MockerFixture,
) -> None:
    runner = _completing_runner(
        mocker,
        completion_errors=[
            base_runner.ResponseError("Task is not running", status_code=400)
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner,
        platform_endpoints=PLATFORM_ENDPOINTS,
        retry_wait=tenacity.wait_none(),
    )

    handler.process_pending_tasks()

    assert len(_completions(runner)) == 1


@pytest.mark.parametrize("error", MALFORMED_RESPONSE_ERRORS)
def testProcessPendingTasks_whenCompletionResponseIsMalformed_doesNotRaise(
    mocker: plugin.MockerFixture, error: Exception
) -> None:
    runner = _completing_runner(mocker, completion_errors=[error])
    handler = task_handler.TaskHandler(
        runner=runner,
        platform_endpoints=PLATFORM_ENDPOINTS,
        retry_wait=tenacity.wait_none(),
    )

    handler.process_pending_tasks()

    assert len(_completions(runner)) == 1


def testPause_whileATaskRuns_isRefusedUntilTheTaskCompletes(
    mocker: plugin.MockerFixture,
) -> None:
    started = threading.Event()
    release = threading.Event()

    def _run_reachability(**kwargs: Any) -> dict[str, Any]:
        started.set()
        release.wait(timeout=5)
        return {"platform": [], "targets": []}

    mocker.patch.object(
        reachability_task, "run_reachability", side_effect=_run_reachability
    )
    runner = _runner(mocker, tasks=[_reachability_task("23", [])])
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )
    worker = threading.Thread(target=handler.process_pending_tasks)

    worker.start()
    started.wait(timeout=5)
    with handler.pause() as paused_during_task:
        pass
    release.set()
    worker.join(timeout=5)
    with handler.pause() as paused_after_task:
        pass

    assert paused_during_task is False
    assert paused_after_task is True


def testPause_whileTasksAreFetched_holdsTheClaimUntilThePauseEnds(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        reachability_task,
        "run_reachability",
        return_value={"platform": [], "targets": []},
    )
    fetching = threading.Event()
    fetched = threading.Event()
    claimed = threading.Event()
    completed = threading.Event()

    def _execute(request: Any) -> dict[str, Any]:
        if isinstance(request, scanner_tasks.ScannerTasksAPIRequest):
            fetching.set()
            fetched.wait(timeout=5)
            return {"data": {"scannerTasks": [_reachability_task("24", [])]}}
        if isinstance(request, scanner_tasks.ClaimScannerTaskAPIRequest):
            claimed.set()
        if isinstance(request, scanner_tasks.CompleteScannerTaskAPIRequest):
            completed.set()
        return {"data": {}}

    runner = mocker.MagicMock()
    runner.execute.side_effect = _execute
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.start()
    fetching.wait(timeout=5)
    with handler.pause() as paused:
        fetched.set()
        claimed_during_pause = claimed.wait(timeout=0.3)
    completed_after_pause = completed.wait(timeout=5)
    handler.stop()

    assert paused is True
    assert claimed_during_pause is False
    assert claimed.is_set() is True
    assert completed_after_pause is True


def testStop_whileACompletionWaitsForItsRetry_sendsItAgainAtOnce(
    mocker: plugin.MockerFixture,
) -> None:
    refused = threading.Event()

    def _execute(request: Any) -> dict[str, Any]:
        if isinstance(request, scanner_tasks.ScannerTasksAPIRequest):
            return {"data": {"scannerTasks": [_reachability_task("29", [])]}}
        if (
            isinstance(request, scanner_tasks.CompleteScannerTaskAPIRequest)
            and refused.is_set() is False
        ):
            refused.set()
            raise httpx.ConnectError("refused")
        return {"data": {}}

    runner = mocker.MagicMock()
    runner.execute.side_effect = _execute
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints={}, retry_wait=tenacity.wait_fixed(30)
    )
    handler.start()
    refused.wait(timeout=5)

    handler.stop()

    assert len(_completions(runner)) == 2


def testStop_whenTheCompletionKeepsFailing_shortensTheWaitsBetweenItsRetries(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        task_handler, "STOP_RETRY_WAIT", datetime.timedelta(milliseconds=10)
    )
    claimed = threading.Event()

    def _execute(request: Any) -> dict[str, Any]:
        if isinstance(request, scanner_tasks.ScannerTasksAPIRequest):
            return {"data": {"scannerTasks": [_reachability_task("30", [])]}}
        if isinstance(request, scanner_tasks.ClaimScannerTaskAPIRequest):
            claimed.set()
            return {"data": {}}
        raise httpx.ConnectError("refused")

    runner = mocker.MagicMock()
    runner.execute.side_effect = _execute
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints={}, retry_wait=tenacity.wait_fixed(30)
    )
    handler.start()
    claimed.wait(timeout=5)

    handler.stop()

    assert len(_completions(runner)) == task_handler.COMPLETE_ATTEMPTS


def testStop_insideAPause_doesNotWaitForTheWorkerNorRunItsTask(
    mocker: plugin.MockerFixture,
) -> None:
    fetched = threading.Event()

    def _execute(request: Any) -> dict[str, Any]:
        if isinstance(request, scanner_tasks.ScannerTasksAPIRequest):
            fetched.set()
            return {"data": {"scannerTasks": [_reachability_task("28", [])]}}
        return {"data": {}}

    runner = mocker.MagicMock()
    runner.execute.side_effect = _execute
    handler = task_handler.TaskHandler(runner=runner, platform_endpoints={})

    with handler.pause():
        handler.start()
        fetched.wait(timeout=5)
        started = time.monotonic()
        handler.stop()
        duration = time.monotonic() - started
    handler.stop()

    assert duration < 1
    runner.execute.assert_called_once()


@pytest.mark.parametrize("payload", [{}, {"command": ["ls", "-la"]}, {"command": " "}])
def testProcessPendingTasks_whenCommandIsNotANonEmptyString_completesTaskAsFailed(
    mocker: plugin.MockerFixture, payload: dict[str, Any]
) -> None:
    run_command = mocker.patch.object(command_task, "run_command")
    runner = _runner(
        mocker,
        tasks=[
            {
                "id": "31",
                "kind": "COMMAND",
                "status": "PENDING",
                "payload": json.dumps(payload),
            }
        ],
    )
    handler = task_handler.TaskHandler(
        runner=runner, platform_endpoints=PLATFORM_ENDPOINTS
    )

    handler.process_pending_tasks()

    run_command.assert_not_called()
    completions = _completions(runner)
    assert completions[0]["succeeded"] is False
    assert completions[0]["result"]["error"] == (
        "ValueError: The command must be a non-empty string."
    )
