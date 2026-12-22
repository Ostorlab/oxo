"""Tests for the scanner tasks API requests."""

import json

from ostorlab.apis import scanner_tasks


def testScannerTasksAPIRequest_whenStatusesGiven_sendsThemAsVariables() -> None:
    api_request = scanner_tasks.ScannerTasksAPIRequest(statuses=["PENDING"])

    assert "scannerTasks(statuses: $statuses)" in api_request.query
    assert json.loads(api_request.data["variables"]) == {"statuses": ["PENDING"]}


def testClaimScannerTaskAPIRequest_whenTaskIdGiven_sendsIt() -> None:
    api_request = scanner_tasks.ClaimScannerTaskAPIRequest(task_id=4)

    assert "claimScannerTask(taskId: $taskId)" in api_request.query
    assert json.loads(api_request.data["variables"]) == {"taskId": 4}


def testCompleteScannerTaskAPIRequest_whenResultGiven_sendsItAsJsonString() -> None:
    api_request = scanner_tasks.CompleteScannerTaskAPIRequest(
        task_id=4, succeeded=False, result={"error": "boom"}
    )

    variables = json.loads(api_request.data["variables"])
    assert "completeScannerTask(" in api_request.query
    assert variables["taskId"] == 4
    assert variables["succeeded"] is False
    assert json.loads(variables["result"]) == {"error": "boom"}
