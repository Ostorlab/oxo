"""Pulls the tasks the platform queues for the scanner and runs them one at a time, beside the scans."""

import json
import logging
import threading
from typing import Any

import httpx

from ostorlab import exceptions
from ostorlab.apis import scanner_tasks
from ostorlab.apis.runners import runner as base_runner
from ostorlab.apis.runners import scanner_runner
from ostorlab.scanner import command_task
from ostorlab.scanner import reachability_task

logger = logging.getLogger(__name__)

COMMAND_KIND = "COMMAND"
REACHABILITY_KIND = "REACHABILITY"
PENDING_STATUS = "PENDING"


class UnknownTaskKindError(exceptions.OstorlabError):
    """The task kind is not one the scanner runs."""


def _creation_order(task: dict[str, Any]) -> tuple[str, int]:
    task_id = str(task.get("id"))
    return task.get("createdTime") or "", int(task_id) if task_id.isdigit() else 0


class TaskHandler:
    """Runs the pending tasks of the scanner in a worker thread, so a task never stalls the scan loop."""

    def __init__(
        self,
        runner: scanner_runner.ScannerAPIRunner,
        platform_endpoints: dict[str, str],
    ) -> None:
        self._runner = runner
        self._platform_endpoints = platform_endpoints
        self._worker: threading.Thread | None = None

    def poll(self) -> None:
        """Start processing the pending tasks, unless the previous batch is still running."""
        if self._worker is not None and self._worker.is_alive() is True:
            return
        self._worker = threading.Thread(
            target=self.process_pending_tasks, name="scanner-tasks", daemon=True
        )
        self._worker.start()

    def process_pending_tasks(self) -> None:
        """Claim and run the pending tasks, oldest first."""
        for task in sorted(self._fetch_pending_tasks(), key=_creation_order):
            self._process_task(task)

    def _fetch_pending_tasks(self) -> list[dict[str, Any]]:
        try:
            response = self._runner.execute(
                request=scanner_tasks.ScannerTasksAPIRequest(statuses=[PENDING_STATUS])
            )
        except (base_runner.ResponseError, httpx.HTTPError) as e:
            logger.debug("Failed to fetch the scanner tasks: %s", e)
            return []
        return (response.get("data") or {}).get("scannerTasks") or []

    def _process_task(self, task: dict[str, Any]) -> None:
        try:
            task_id = int(task["id"])
        except (KeyError, TypeError, ValueError):
            logger.warning(
                "Skipping scanner task with a malformed id %r.", task.get("id")
            )
            return
        try:
            self._runner.execute(
                request=scanner_tasks.ClaimScannerTaskAPIRequest(task_id=task_id)
            )
        except (base_runner.ResponseError, httpx.HTTPError) as e:
            logger.info(
                "Skipping scanner task %s, it could not be claimed: %s", task_id, e
            )
            return

        logger.info("Running scanner task %s of kind %s.", task_id, task.get("kind"))
        try:
            succeeded, result = self._run_task(task)
        # The task is claimed: any failure must still complete it, or it stays RUNNING forever.
        except Exception as e:
            logger.exception("Scanner task %s failed.", task_id)
            succeeded = False
            result = {"error": f"{type(e).__name__}: {e}"}

        try:
            self._runner.execute(
                request=scanner_tasks.CompleteScannerTaskAPIRequest(
                    task_id=task_id, succeeded=succeeded, result=result
                )
            )
        except (base_runner.ResponseError, httpx.HTTPError) as e:
            logger.warning("Failed to complete scanner task %s: %s", task_id, e)
            return
        logger.info("Scanner task %s completed, succeeded: %s.", task_id, succeeded)

    def _run_task(self, task: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        payload = json.loads(task.get("payload") or "{}")
        kind = task.get("kind")
        if kind == COMMAND_KIND:
            result = command_task.run_command(command=payload["command"])
            return command_task.is_successful(result), result
        if kind == REACHABILITY_KIND:
            result = reachability_task.run_reachability(
                platform_endpoints=self._platform_endpoints,
                targets=payload.get("targets") or [],
            )
            return reachability_task.is_successful(result), result
        raise UnknownTaskKindError(f"Unknown scanner task kind {kind!r}.")
