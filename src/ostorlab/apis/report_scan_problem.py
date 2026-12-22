"""Show on a scan why the scanner cannot start it, via an API Request."""

import json
from typing import Any

from ostorlab.apis import request


class ReportScanProblemAPIRequest(request.APIRequest):
    """Report why a scanner cannot start a scan."""

    def __init__(self, scanner_uuid: str, scan_id: int, message: str) -> None:
        """Sets the problem to report.

        Args:
            scanner_uuid: The scanner that cannot start the scan.
            scan_id: The platform id of the scan.
            message: Why the scan cannot start and how to fix it.
        """
        self._scanner_uuid = scanner_uuid
        self._scan_id = scan_id
        self._message = message

    @property
    def query(self) -> str | None:
        """Defines the query to report the problem."""
        return """
        mutation ReportScanProblem($scannerUuid: String!, $scanId: Int!, $message: String!) {
          reportScanProblem(scannerUuid: $scannerUuid, scanId: $scanId, message: $message) {
            success
          }
        }
    """

    @property
    def data(self) -> dict[str, Any] | None:
        """Sets the variables of the query."""
        return {
            "query": self.query,
            "variables": json.dumps(
                {
                    "scannerUuid": self._scanner_uuid,
                    "scanId": self._scan_id,
                    "message": self._message,
                }
            ),
        }
