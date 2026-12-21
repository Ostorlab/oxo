"""Add scanner state via an API Request."""

import json
from typing import Any

from ostorlab.apis import request
from ostorlab.utils import definitions


class AddScannerStateAPIRequest(request.APIRequest):
    """Report the scanner state."""

    def __init__(self, state: definitions.ScannerState) -> None:
        """Sets the state values.

        Args:
           state: A dataclass instance holding state info of a runner.
        """
        self._state = state

    @property
    def query(self) -> str | None:
        """Defines the query to report the scanner state.

        Returns:
            The query to report the scanner state
        """
        return """
        mutation AddScannerState($scannerState: ScannerStateInputType!) {
          addScannerState(scannerState: $scannerState) {
            scannerState {
              scanId
              scanner {
                id
              }
            }
          }
        }
    """

    @property
    def data(self) -> dict[str, Any] | None:
        """Sets the variables to add the scanner state.

        Returns:
              The variables dict to add the scanner state.
        """
        scanner_state: dict[str, Any] = {
            "scannerUuid": self._state.scanner_id,
            "scanId": self._state.scan_id,
            "hostname": self._state.hostname,
            "ipAddress": self._state.ip,
            "memoryLoad": self._state.memory_load,
            "totalMemory": self._state.total_memory,
            "cpuLoad": self._state.cpu_load,
            "totalCpu": self._state.total_cpu,
            "diskUsage": self._state.disk_usage,
            "totalDisk": self._state.total_disk,
        }
        if self._state.doctor_results is not None:
            scanner_state["doctorResults"] = [
                {
                    "name": result["name"],
                    "status": str(result["status"]).upper(),
                    "summary": result["summary"],
                    "details": result.get("details") or [],
                    "fix": result.get("fix"),
                }
                for result in self._state.doctor_results
            ]
        return {
            "query": self.query,
            "variables": json.dumps({"scannerState": scanner_state}),
        }
