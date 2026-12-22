"""Reporter logic to read the scanner state periodically and send it to the backend."""

import dataclasses
import logging
from typing import Any
from typing import Optional

import httpx

from ostorlab.apis import add_scanner_state
from ostorlab.apis import report_scan_problem
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as api_runner
from ostorlab.utils import definitions

logger = logging.getLogger(__name__)


class ScannerStateReporter:
    """Reporter collects information about the current scanner."""

    def __init__(
        self,
        scanner_id: str,
        hostname: str,
        ip: Optional[str],
        reporting_engine_api_key: str | None = None,
        api_url: str | None = None,
    ) -> None:
        self._scanner_id = scanner_id
        self.scan_id: Optional[int] = None
        self._hostname = hostname
        self._ip = ip
        self._reporting_engine_api_key = reporting_engine_api_key
        self._api_url = api_url
        # Results of the last `ostorlab doctor` run on this machine, sent with every state.
        self.doctor_results: list[dict[str, Any]] | None = None
        # Results of the checks of the last scan started, sent with the machine results.
        self.scan_check_results: list[dict[str, Any]] | None = None
        # Set once the platform refuses the check results, so they are not sent again.
        self._check_results_refused = False

    @property
    def scanner_id(self) -> str:
        """The unique identifier of this scanner."""
        return self._scanner_id

    def _all_check_results(self) -> list[dict[str, Any]] | None:
        if self._check_results_refused is True:
            return None
        if self.doctor_results is None and self.scan_check_results is None:
            return None
        return (self.doctor_results or []) + (self.scan_check_results or [])

    def _capture_state(self) -> definitions.ScannerState:
        """Capture current scanner state."""
        try:
            import psutil

            state = definitions.ScannerState(
                scanner_id=self._scanner_id,
                scan_id=self.scan_id,
                cpu_load=psutil.cpu_percent(interval=1, percpu=False),
                total_cpu=psutil.cpu_count(),
                memory_load=psutil.virtual_memory().percent,
                total_memory=psutil.virtual_memory().total >> 30,  # total memory in GB
                hostname=self._hostname,
                ip=self._ip,
                disk_usage=psutil.disk_usage("/").percent,
                total_disk=psutil.disk_usage("/").total >> 30,  # total disk in GB
                doctor_results=self._all_check_results(),
            )
        except ImportError:
            state = definitions.ScannerState(
                scanner_id=self._scanner_id,
                scan_id=self.scan_id,
                cpu_load=0,
                total_cpu=0,
                memory_load=0,
                total_memory=0,  # total memory in GB
                hostname=self._hostname,
                ip=self._ip,
                doctor_results=self._all_check_results(),
            )

        return state

    def _report_state(self, state: definitions.ScannerState) -> None:
        runner = authenticated_runner.AuthenticatedAPIRunner(
            api_key=self._reporting_engine_api_key,
            endpoint=self._api_url,
        )
        try:
            _ = runner.execute(add_scanner_state.AddScannerStateAPIRequest(state=state))
        except api_runner.ResponseError:
            if state.doctor_results is None:
                raise
            # A platform that does not know the doctor results yet refuses the whole state: send it without them
            # so the scanner keeps showing as online.
            logger.warning(
                "The platform refused the doctor results, reporting the state without them."
            )
            state = dataclasses.replace(state, doctor_results=None)
            _ = runner.execute(add_scanner_state.AddScannerStateAPIRequest(state=state))
            # The state went through without them: stop sending them for the life of this scanner.
            self.doctor_results = None
            self._check_results_refused = True

    def report_scan_problem(self, scan_id: int, message: str) -> bool:
        """Show on a scan of the platform why this scanner cannot start it. Never raises.

        Args:
            scan_id: The platform id of the scan.
            message: Why the scan cannot start and how to fix it.

        Returns:
            Whether the platform accepted the message.
        """
        runner = authenticated_runner.AuthenticatedAPIRunner(
            api_key=self._reporting_engine_api_key,
            endpoint=self._api_url,
        )
        try:
            runner.execute(
                report_scan_problem.ReportScanProblemAPIRequest(
                    scanner_uuid=self._scanner_id, scan_id=scan_id, message=message
                )
            )
        except api_runner.ResponseError as e:
            logger.warning(
                "The platform refused the problem of scan %s: %s", scan_id, e
            )
            return False
        except (api_runner.Error, httpx.HTTPError, ValueError) as e:
            logger.warning(
                "Could not show the problem on scan %s: %s", scan_id, type(e).__name__
            )
            return False
        return True

    def report(self) -> None:
        """Capture the current state of the scanner and persist it."""
        state = self._capture_state()
        self._report_state(state)
