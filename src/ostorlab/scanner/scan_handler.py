"""Module Responsible for handling scanner loop via API."""

from __future__ import annotations

import datetime
import logging
import random
import threading
import time
from typing import Any

import docker
import httpx
import tenacity
from docker.models import services

from ostorlab import auto_updater
from ostorlab.apis import scan_update_state
from ostorlab.apis import scanner_config
from ostorlab.apis import scans_discover
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as base_runner
from ostorlab.apis.runners import scanner_runner
from ostorlab.runtimes import definitions
from ostorlab.runtimes.local import runtime as local_runtime
from ostorlab.scanner import callbacks
from ostorlab.scanner import pre_scan_check
from ostorlab.scanner import resource_checker
from ostorlab.scanner import scanner_conf
from ostorlab.utils import scanner_state_reporter

logger = logging.getLogger(__name__)

# The start of an error is enough to tell what failed; its trace stays in the scanner logs.
START_ERROR_MAX_LENGTH = 300

WAIT_CHECK_MESSAGES = datetime.timedelta(seconds=5)
UNIVERSE_LABEL = "ostorlab.universe"
# The pre-scan check only reports: the scan never waits longer than this for it.
PRE_SCAN_CHECK_MAX_WAIT = datetime.timedelta(seconds=30)
AUTO_UPDATE_INTERVAL = datetime.timedelta(hours=1)
SCANNER_FETCH_ATTEMPTS = 3
SCANNER_RETRY_WAIT = tenacity.wait_exponential(multiplier=1, min=1, max=30)


def _is_transient_fetch_failure(exception: BaseException) -> bool:
    """Returns whether a fetch failure is transient and worth retrying.

    Server errors (5xx) and transport-level failures can recover on retry. Client and GraphQL
    errors are not retried: the request would fail the same way again, so retrying only triples the
    failing requests and delays the polling loop.
    """
    return (
        isinstance(exception, base_runner.ResponseError)
        and exception.status_code is not None
        and exception.status_code >= 500
    )


class ScanHandler:
    """Class responsible for handling the API scan loop."""

    def __init__(
        self,
        state_reporter: scanner_state_reporter.ScannerStateReporter,
        scan_resource_requirements: dict[str, scanner_conf.ScanResourceRequirements]
        | None = None,
        gcp_logging_credential: str | None = None,
        max_concurrent_scans: int = 1,
        snapshot_settings: definitions.SnapshotSettings | None = None,
        api_url: str | None = None,
        retry_wait: tenacity.wait.WaitBaseT | None = None,
        auto_update: bool = False,
    ) -> None:
        self._state_reporter = state_reporter
        self._auto_updater = auto_updater.AutoUpdater()
        self._auto_update = auto_update
        if (
            auto_update is True
            and self._auto_updater.is_running_in_official_docker_image() is True
        ):
            logger.warning(
                "oxo runs in the ostorlab/oxo Docker image, auto update is disabled: pull the latest image instead."
            )
            self._auto_update = False
        self._next_update_check = time.monotonic()
        self._api_url = api_url
        self._snapshot_settings = snapshot_settings
        self._scan_resource_requirements = scan_resource_requirements or {}
        self._gcp_logging_credential = gcp_logging_credential
        self._max_concurrent_scans = max_concurrent_scans
        self._retry_wait: tenacity.wait.WaitBaseT = (
            retry_wait if retry_wait is not None else SCANNER_RETRY_WAIT
        )
        self._docker_client = docker.from_env()
        # Scans already checked by this process: a scan that keeps failing to start is retried every few seconds,
        # and its checks start a container and query the store for each agent.
        self._pre_scan_checked_ids: set[str] = set()
        # Problems already shown on each scan: a scan retried every few seconds can fail in turn for a few reasons,
        # each is sent once.
        self._reported_problems: dict[int, set[str]] = {}

    def close(self) -> None:
        self._docker_client.close()

    def handle_messages(
        self,
        runner: scanner_runner.ScannerAPIRunner,
        api_key: str | None = None,
    ) -> None:
        """Scan handler method responsible for fetching messages from the API and triggering the scan."""
        logger.info("Starting main API polling loop.")

        while True:
            running_universes = self._count_running_universes()
            if (
                self._auto_update is True
                and time.monotonic() >= self._next_update_check
            ):
                self._update_if_idle(running_universes=running_universes)

            if running_universes > self._max_concurrent_scans:
                logger.error(
                    "Host is running %s universe(s) over a limit of %s. Sleeping...",
                    running_universes,
                    self._max_concurrent_scans,
                )
                time.sleep(WAIT_CHECK_MESSAGES.seconds)
                continue

            if running_universes == self._max_concurrent_scans:
                logger.debug(
                    "Host is running %s universe(s) for a limit of %s. Sleeping...",
                    running_universes,
                    self._max_concurrent_scans,
                )
                time.sleep(WAIT_CHECK_MESSAGES.seconds)
                continue

            scans_list = self._fetch_available_scans(runner=runner)
            if scans_list is None or len(scans_list) == 0:
                logger.debug("No scans available in the queue. Sleeping...")
                time.sleep(WAIT_CHECK_MESSAGES.seconds)
                continue

            reserved_scan = self._reserve_single_scan(
                runner=runner, scans_list=scans_list
            )
            if reserved_scan is None:
                logger.debug(
                    "Failed to reserve any scans from the current batch. Sleeping..."
                )
                time.sleep(WAIT_CHECK_MESSAGES.seconds)
                continue

            scan_id = self._trigger_scan_with_rollback(
                runner=runner, reserved_scan=reserved_scan, api_key=api_key
            )
            if scan_id is None:
                logger.warning("Trigger failed and rolled back. Sleeping...")
                time.sleep(WAIT_CHECK_MESSAGES.seconds)

    def _update_if_idle(self, running_universes: int) -> None:
        """Update oxo and restart on the new version, only while no scan runs on the host."""
        if running_universes > 0:
            logger.debug(
                "%s universe(s) running, postponing the oxo update.", running_universes
            )
            return

        self._next_update_check = (
            time.monotonic() + AUTO_UPDATE_INTERVAL.total_seconds()
        )
        latest_version = self._auto_updater.get_available_update()
        if latest_version is None:
            return
        logger.info("Updating oxo to %s.", latest_version)
        if self._auto_updater.install_version(target_version=latest_version) is False:
            return
        logger.info("oxo %s installed, restarting the scanner on it.", latest_version)
        self.close()
        self._auto_updater.restart()

    def _fetch_available_scans(
        self, runner: scanner_runner.ScannerAPIRunner
    ) -> list[dict[str, Any]]:
        """Fetches the list of discoverable scans from the API.

        The orchestrator can answer a fetch with a transient server error (for example a 502 from
        the load balancer that asks to retry). Because fetching is read-only, transient failures
        are retried with backoff before giving up; a fetch that keeps failing only logs a warning
        (no exception traceback) so the polling loop can try again on its next cycle.
        """
        logger.debug("Fetching available scans from Discover API...")
        retrying = tenacity.Retrying(
            stop=tenacity.stop_after_attempt(SCANNER_FETCH_ATTEMPTS),
            wait=self._retry_wait,
            retry=tenacity.retry_any(
                tenacity.retry_if_exception(_is_transient_fetch_failure),
                tenacity.retry_if_exception_type(
                    (
                        httpx.NetworkError,
                        httpx.TimeoutException,
                        httpx.ProxyError,
                        httpx.RemoteProtocolError,
                    )
                ),
            ),
            reraise=True,
        )
        try:
            response = retrying(
                runner.execute, request=scans_discover.ScansDiscoverAPIRequest()
            )
            data = response.get("data") or {}
            scans_list = (data.get("scans") or {}).get("scans") or []
            logger.info("Discovered %s potential scans.", len(scans_list))
            return scans_list
        except (base_runner.ResponseError, httpx.HTTPError) as e:
            logger.warning(
                "Failed to fetch available scans after %s attempt(s): %s",
                retrying.statistics.get("attempt_number", 1),
                e,
            )
            return []

    def _reserve_single_scan(
        self,
        runner: scanner_runner.ScannerAPIRunner,
        scans_list: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Shuffles the scan list and attempts to reserve them one by one until successful."""
        logger.debug("Shuffling scan list to prevent lock contention.")
        random.shuffle(scans_list)

        for scan_item in scans_list:
            candidate_id = scan_item.get("id")
            if candidate_id is None:
                continue

            try:
                candidate_id = int(candidate_id)
            except (ValueError, TypeError):
                logger.warning(
                    "Invalid scan ID format received from API: %s", candidate_id
                )
                continue

            logger.debug("Attempting to reserve candidate scan ID: %s...", candidate_id)

            try:
                reserve_response = runner.execute(
                    request=scan_update_state.ScanUpdateStateAPIRequest(
                        scan_id=candidate_id,
                        progress="locked",
                        full_details=True,
                        scanner_id=self._state_reporter.scanner_id,
                    )
                )
                data = reserve_response.get("data") or {}
                reserve_data = data.get("updateScan") or {}

                if reserve_data.get("success") is True:
                    logger.info(
                        "Successfully locked and reserved scan ID: %s.",
                        candidate_id,
                    )
                    return reserve_data.get("scan")
                else:
                    logger.debug(
                        "Scan ID %s reservation rejected by API (might be locked by another agent).",
                        candidate_id,
                    )
            except (base_runner.ResponseError, httpx.HTTPError) as e:
                logger.warning("Exception reserving scan %s: %s", candidate_id, e)

        logger.info("Exhausted scan list. Could not reserve any scans.")
        return None

    def _trigger_scan_with_rollback(
        self,
        runner: scanner_runner.ScannerAPIRunner,
        reserved_scan: dict[str, Any],
        api_key: str | None,
    ) -> int | str | None:
        """Attempts to start the scan locally, rolling back the API state if it fails."""
        raw_id = reserved_scan.get("id")
        if raw_id is None:
            logger.warning("Reserved scan is missing an 'id'. Skipping.")
            return None

        try:
            scan_id_val = int(raw_id)
        except (ValueError, TypeError):
            logger.warning(
                "Invalid reserved scan ID format received from API: %s. Skipping.",
                raw_id,
            )
            return None

        scan_key = (reserved_scan.get("agentGroup") or {}).get("key")
        if (
            scan_key is not None
            and self._scan_resource_requirements is not None
            and self._scan_resource_requirements != {}
        ) and (
            resource_checker.can_run_scan(
                scan_key=scan_key,
                requirements=self._scan_resource_requirements,
            )
            is False
        ):
            logger.warning(
                "Insufficient host resources for scan %s (key: %s). Rolling back.",
                scan_id_val,
                scan_key,
            )
            self._report_start_problem(
                reserved_scan=reserved_scan,
                reason="This machine has fewer CPUs, less memory or less free disk than this scan needs.",
            )
            self._rollback_scan_state(runner=runner, scan_id_val=scan_id_val)
            return None

        self._run_pre_scan_check(reserved_scan=reserved_scan, api_key=api_key)

        logger.info("Handing off scan ID %s to callbacks.start_scan...", scan_id_val)

        try:
            started_scan_id = callbacks.start_scan(
                request=reserved_scan,
                state_reporter=self._state_reporter,
                api_key=api_key,
                gcp_logging_credential=self._gcp_logging_credential,
                snapshot_settings=self._snapshot_settings,
                api_url=self._api_url,
            )
            if started_scan_id is None:
                logger.warning(
                    "Scan %s could not be started locally (runtime unsupported). Rolling back.",
                    scan_id_val,
                )
                self._report_start_problem(
                    reserved_scan=reserved_scan,
                    reason="This scanner does not support the runtime of this scan.",
                )
                self._rollback_scan_state(runner=runner, scan_id_val=scan_id_val)
                return None
            logger.info(
                "Scan %s successfully started. Local ID: %s",
                scan_id_val,
                started_scan_id,
            )
            return started_scan_id
        except local_runtime.SnapshotRestoreError:
            # The snapshot is kept in the bucket: the scan goes back to paused, the user can resume it again.
            logger.exception(
                "Could not resume scan %s from its snapshot, it stays paused.",
                scan_id_val,
            )
            self._rollback_scan_state(
                runner=runner, scan_id_val=scan_id_val, progress="paused"
            )
            return None
        except Exception as e:
            logger.exception(
                "Failed to start scan %s locally. Initiating rollback...",
                scan_id_val,
            )
            self._report_start_problem(
                reserved_scan=reserved_scan,
                reason=f"The scan failed to start: {type(e).__name__}: {str(e)[:START_ERROR_MAX_LENGTH]}",
            )
            self._rollback_scan_state(runner=runner, scan_id_val=scan_id_val)
            return None

    def _report_start_problem(self, reserved_scan: dict[str, Any], reason: str) -> None:
        """Show on the platform scan why it cannot start here.

        Only the start error is sent: the results of the pre-scan check stay in the scanner's local log. The scan is
        put back in the queue as before: this only makes the reason visible outside this machine.
        """
        reference_scan_id = reserved_scan.get("referenceScanId")
        if reference_scan_id is None:
            return
        try:
            scan_id = int(str(reference_scan_id))
        except ValueError:
            return
        reason = reason.strip()
        if reason.endswith(".") is False:
            reason = f"{reason}."
        message = f"{reason} It will be tried again."
        reported = self._reported_problems.setdefault(scan_id, set())
        if message in reported:
            return
        if (
            self._state_reporter.report_scan_problem(scan_id=scan_id, message=message)
            is True
        ):
            reported.add(message)

    def _run_pre_scan_check(
        self, reserved_scan: dict[str, Any], api_key: str | None
    ) -> None:
        """Check what the scan needs and write the problems with their fixes to the local log.

        Report only: nothing is sent to the platform, and the scan starts whatever the checks find. The scan waits
        at most PRE_SCAN_CHECK_MAX_WAIT for the checks, the ones still running then log their results later.
        Runs once per scan: a scan that keeps failing to start is not checked again on every retry.
        """
        scan_id = str(reserved_scan.get("id"))
        if scan_id in self._pre_scan_checked_ids:
            return
        self._pre_scan_checked_ids.add(scan_id)
        check_thread = threading.Thread(
            target=self._pre_scan_check_target,
            args=(reserved_scan, api_key),
            daemon=True,
        )
        check_thread.start()
        check_thread.join(timeout=PRE_SCAN_CHECK_MAX_WAIT.total_seconds())
        if check_thread.is_alive() is True:
            logger.warning(
                "The pre-scan check of scan %s takes more than %d seconds, starting the scan without waiting for it.",
                scan_id,
                PRE_SCAN_CHECK_MAX_WAIT.total_seconds(),
            )

    def _pre_scan_check_target(
        self, reserved_scan: dict[str, Any], api_key: str | None
    ) -> None:
        try:
            pre_scan_check.run(
                request=reserved_scan, api_key=api_key, api_url=self._api_url
            )
        except Exception:
            logger.exception(
                "The pre-scan check of scan %s could not run.", reserved_scan.get("id")
            )

    def _rollback_scan_state(
        self,
        runner: scanner_runner.ScannerAPIRunner,
        scan_id_val: Any,
        progress: str = "not_started",
    ) -> None:
        """Reverts a scan's progress if local execution fails: not_started, or paused for a scan resuming from a
        snapshot."""
        try:
            runner.execute(
                request=scan_update_state.ScanUpdateStateAPIRequest(
                    scan_id=scan_id_val, progress=progress
                )
            )
            logger.info(
                "Successfully rolled back scan %s state to '%s'.", scan_id_val, progress
            )
        except Exception:
            logger.exception("FATAL: Failed to rollback scan %s", scan_id_val)

    def _count_running_universes(self) -> int:
        """Count the universes currently running on this host.

        Returns:
            The number of distinct `ostorlab.universe` label values across the
            host services. On a Docker error, the concurrency limit is returned
            so the caller treats the host as full.
        """
        try:
            universe_services: list[services.Service] = (
                self._docker_client.services.list(
                    filters={"label": UNIVERSE_LABEL},
                )
            )
        except docker.errors.DockerException:
            logger.exception(
                "Docker error listing services, assuming the host is at capacity."
            )
            return self._max_concurrent_scans

        universes = set()
        for universe_service in universe_services:
            labels = (universe_service.attrs.get("Spec") or {}).get("Labels") or {}
            universe = labels.get(UNIVERSE_LABEL)
            if universe is not None:
                universes.add(universe)
        return len(universes)


def start_scan_loop(
    api_key: str | None,
    scanner_id: str,
    state_reporter: scanner_state_reporter.ScannerStateReporter,
    gcp_logging_credential: str | None = None,
    max_concurrent_scans: int = 1,
    snapshot_settings: definitions.SnapshotSettings | None = None,
    api_url: str | None = None,
    scanner_url: str | None = None,
    auto_update: bool = False,
) -> None:
    """Fetching the scanner configuration and starting the API polling loop.

    Args:
        api_key: The key to connect to ostorlab.
        scanner_id: The scanner identifier.
        state_reporter: instance responsible for reporting the scanner state.
        gcp_logging_credential: GCP Logging JSON credentials for agent containers.
        max_concurrent_scans: Number of universes the host may run at once.
        snapshot_settings: Snapshot storage of the paused scans, None when scans cannot be paused or resumed.
        api_url: Ostorlab API GraphQL endpoint, None for the default one.
        scanner_url: Ostorlab scanner GraphQL endpoint, None for the default one.
        auto_update: Whether to update to the latest ostorlab version (oxo tool) on PyPI.
    """
    logger.info("Fetching scanner configuration.")
    runner = authenticated_runner.AuthenticatedAPIRunner(
        api_key=api_key, endpoint=api_url
    )
    data = runner.execute(
        request=scanner_config.ScannerConfigAPIRequest(scanner_id=scanner_id)
    )
    config = scanner_conf.ScannerConfig.from_json(config=data)

    if config is None:
        logger.error("No config found to start the connection.")
        return

    s_runner = scanner_runner.ScannerAPIRunner(
        api_key=config.api_key, endpoint=scanner_url
    )

    logger.info("Starting scan loop via API.")
    scan_handler = ScanHandler(
        state_reporter=state_reporter,
        scan_resource_requirements=config.scan_resource_requirements,
        gcp_logging_credential=gcp_logging_credential,
        max_concurrent_scans=max_concurrent_scans,
        snapshot_settings=snapshot_settings,
        api_url=api_url,
        auto_update=auto_update,
    )
    try:
        scan_handler.handle_messages(runner=s_runner, api_key=api_key)
    finally:
        scan_handler.close()
