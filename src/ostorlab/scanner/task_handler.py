"""Pulls the tasks the platform queues for the scanner and runs them one at a time, beside the scans."""

import contextlib
import json
import logging
import threading
from collections.abc import Iterator
from collections.abc import Mapping
from typing import Any

import httpx
import tenacity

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
COMPLETE_ATTEMPTS = 3
COMPLETE_RETRY_WAIT = tenacity.wait_exponential(multiplier=1, min=1, max=10)
TRANSIENT_TRANSPORT_ERRORS = (
    httpx.NetworkError,
    httpx.TimeoutException,
    httpx.ProxyError,
    httpx.RemoteProtocolError,
)
# ScannerAPIRunner.execute parses the body before checking it: a non-JSON 200 answer, like a proxy
# error page, raises a ValueError, and a JSON body that is not an object or has an empty `errors`
# list raises an AttributeError or an IndexError.
API_ERRORS = (
    base_runner.ResponseError,
    httpx.HTTPError,
    ValueError,
    AttributeError,
    IndexError,
)


class UnknownTaskKindError(exceptions.OstorlabError):
    """The task kind is not one the scanner runs."""


def _is_transient_server_error(exception: BaseException) -> bool:
    return (
        isinstance(exception, base_runner.ResponseError)
        and exception.status_code is not None
        and exception.status_code >= 500
    )


def _creation_order(task: dict[str, Any]) -> tuple[str, int]:
    task_id = str(task.get("id"))
    created_time = task.get("createdTime")
    return (
        created_time if isinstance(created_time, str) else "",
        int(task_id) if task_id.isdigit() else 0,
    )


def _replace_nul(value: Any) -> Any:
    """Replace NUL in every string of the value, mapping keys included: the platform database cannot store it in JSON."""
    if isinstance(value, str):
        return value.replace("\x00", "\N{REPLACEMENT CHARACTER}")
    if isinstance(value, dict):
        return {_replace_nul(key): _replace_nul(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_nul(item) for item in value]
    return value


class TaskHandler:
    """Runs the pending tasks of the scanner in a worker thread, so a task never stalls the scan loop."""

    def __init__(
        self,
        runner: scanner_runner.ScannerAPIRunner,
        platform_endpoints: dict[str, str],
        retry_wait: tenacity.wait.WaitBaseT = COMPLETE_RETRY_WAIT,
    ) -> None:
        self._runner = runner
        self._platform_endpoints = platform_endpoints
        self._retry_wait = retry_wait
        self._worker: threading.Thread | None = None
        # Held from before a task is claimed until it is completed.
        self._task_lock = threading.Lock()

    @contextlib.contextmanager
    def pause(self) -> Iterator[bool]:
        """Keep the handler from claiming tasks inside the context, so the scanner can restart.

        Yields False, without waiting, when a task is already running.
        """
        paused = self._task_lock.acquire(blocking=False)
        try:
            yield paused
        finally:
            if paused is True:
                self._task_lock.release()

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
            with self._task_lock:
                self._process_task(task)

    def _fetch_pending_tasks(self) -> list[dict[str, Any]]:
        try:
            response = self._runner.execute(
                request=scanner_tasks.ScannerTasksAPIRequest(statuses=[PENDING_STATUS])
            )
        except API_ERRORS as e:
            logger.debug("Failed to fetch the scanner tasks: %s", e)
            return []
        data = response.get("data") if isinstance(response, dict) else None
        tasks = data.get("scannerTasks") if isinstance(data, dict) else None
        if not isinstance(tasks, list):
            logger.warning("Ignoring malformed scanner tasks response %r.", response)
            return []
        valid_tasks = []
        for task in tasks:
            if isinstance(task, dict) is False:
                logger.warning("Skipping malformed scanner task entry %r.", task)
                continue
            valid_tasks.append(task)
        return valid_tasks

    def _process_task(self, task: dict[str, Any]) -> None:
        try:
            task_id = int(task["id"])
        except (KeyError, TypeError, ValueError):
            logger.warning(
                "Skipping scanner task with a malformed id %r.",
                task.get("id") if isinstance(task, dict) else task,
            )
            return
        try:
            self._runner.execute(
                request=scanner_tasks.ClaimScannerTaskAPIRequest(task_id=task_id)
            )
        except API_ERRORS as e:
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

        # Only pending tasks are fetched again, so a completion lost to a transient error is retried.
        retrying = tenacity.Retrying(
            stop=tenacity.stop_after_attempt(COMPLETE_ATTEMPTS),
            wait=self._retry_wait,
            retry=tenacity.retry_any(
                tenacity.retry_if_exception(_is_transient_server_error),
                tenacity.retry_if_exception_type(TRANSIENT_TRANSPORT_ERRORS),
            ),
            reraise=True,
        )
        try:
            retrying(
                self._runner.execute,
                request=scanner_tasks.CompleteScannerTaskAPIRequest(
                    task_id=task_id,
                    succeeded=succeeded,
                    result=_replace_nul(result),
                ),
            )
        except API_ERRORS as e:
            logger.warning("Failed to complete scanner task %s: %s", task_id, e)
            return
        logger.info("Scanner task %s completed, succeeded: %s.", task_id, succeeded)

    def _run_task(self, task: dict[str, Any]) -> tuple[bool, Mapping[str, Any]]:
        payload = json.loads(task.get("payload") or "{}")
        if isinstance(payload, dict) is False:
            raise ValueError("The task payload must be a JSON object.")
        kind = task.get("kind")
        if kind == COMMAND_KIND:
            command = payload.get("command")
            if isinstance(command, str) is False or command.strip() == "":
                raise ValueError("The command must be a non-empty string.")
            command_result = command_task.run_command(command=command)
            return command_task.is_successful(command_result), command_result
        if kind == REACHABILITY_KIND:
            targets = payload.get("targets")
            if targets is None:
                targets = []
            if isinstance(targets, list) is False or any(
                isinstance(target, str) is False or target.strip() == ""
                for target in targets
            ):
                raise ValueError(
                    "The reachability targets must be a list of non-empty strings."
                )
            reachability_result = reachability_task.run_reachability(
                platform_endpoints=self._platform_endpoints, targets=targets
            )
            return (
                reachability_task.is_successful(reachability_result),
                reachability_result,
            )
        raise UnknownTaskKindError(f"Unknown scanner task kind {kind!r}.")
