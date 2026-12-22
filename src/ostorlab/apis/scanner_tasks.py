"""Requests to list, claim and complete the tasks the platform queues for a scanner."""

import json
from collections.abc import Mapping
from typing import Any

from ostorlab.apis import request


class ScannerTasksAPIRequest(request.APIRequest):
    """Lists the tasks of the scanner of the API key, newest first."""

    def __init__(self, statuses: list[str]) -> None:
        self._statuses = statuses

    @property
    def query(self) -> str:
        return """
        query ScannerTasks($statuses: [String!]) {
          scannerTasks(statuses: $statuses) {
            id
            kind
            status
            payload
            createdTime
          }
        }
        """

    @property
    def data(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "variables": json.dumps({"statuses": self._statuses}),
        }


class ClaimScannerTaskAPIRequest(request.APIRequest):
    """Moves a pending task of the scanner to running."""

    def __init__(self, task_id: int) -> None:
        self._task_id = task_id

    @property
    def query(self) -> str:
        return """
        mutation ClaimScannerTask($taskId: Int!) {
          claimScannerTask(taskId: $taskId) {
            task {
              id
              status
            }
          }
        }
        """

    @property
    def data(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "variables": json.dumps({"taskId": self._task_id}),
        }


class CompleteScannerTaskAPIRequest(request.APIRequest):
    """Stores the result of a running task of the scanner."""

    def __init__(
        self, task_id: int, succeeded: bool, result: Mapping[str, Any]
    ) -> None:
        self._task_id = task_id
        self._succeeded = succeeded
        self._result = result

    @property
    def query(self) -> str:
        return """
        mutation CompleteScannerTask($taskId: Int!, $succeeded: Boolean!, $result: JSONString!) {
          completeScannerTask(taskId: $taskId, succeeded: $succeeded, result: $result) {
            task {
              id
              status
            }
          }
        }
        """

    @property
    def data(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "variables": json.dumps(
                {
                    "taskId": self._task_id,
                    "succeeded": self._succeeded,
                    "result": json.dumps(self._result),
                }
            ),
        }
