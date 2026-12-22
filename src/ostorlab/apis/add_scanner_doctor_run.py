"""Save a run of `oxo scanner doctor` in the scanner's doctor history on the platform."""

import json
from collections.abc import Sequence
from typing import Any

from ostorlab.apis import request
from ostorlab.doctor import check


class AddScannerDoctorRunAPIRequest(request.APIRequest):
    """Save the results of a doctor run of a scanner."""

    def __init__(
        self,
        scanner_id: str,
        results: Sequence[check.CheckResult],
        oxo_version: str | None,
        hostname: str | None,
        trigger: str = "MANUAL",
    ) -> None:
        self._scanner_id = scanner_id
        self._results = results
        self._oxo_version = oxo_version
        self._hostname = hostname
        self._trigger = trigger

    @property
    def query(self) -> str | None:
        return """
        mutation AddScannerDoctorRun($scannerDoctorRun: ScannerDoctorRunInputType!) {
          addScannerDoctorRun(scannerDoctorRun: $scannerDoctorRun) {
            scannerDoctorRun {
              id
              errorCount
              warningCount
            }
          }
        }
        """

    @property
    def data(self) -> dict[str, Any] | None:
        return {
            "query": self.query,
            "variables": json.dumps(
                {
                    "scannerDoctorRun": {
                        "scannerUuid": self._scanner_id,
                        "trigger": self._trigger,
                        "oxoVersion": self._oxo_version,
                        "hostname": self._hostname,
                        "results": [
                            {
                                "name": result.name,
                                "status": result.status.value.upper(),
                                "summary": result.summary,
                                "details": list(result.details),
                                "fix": result.fix,
                            }
                            for result in self._results
                        ],
                    }
                }
            ),
        }
