"""Get from the platform the hosts a scanner must reach, for `oxo scanner doctor`."""

import json
from typing import Any

from ostorlab.apis import request


class ScannerDoctorHostsAPIRequest(request.APIRequest):
    """The hosts the scanner and its agents reach. Kept apart from the scanner configuration query, so a platform
    that does not know this field never breaks the scanner start."""

    def __init__(self, scanner_id: str) -> None:
        self._scanner_id = scanner_id

    @property
    def query(self) -> str | None:
        return """
        query scanners($scannerUuid: UUID!){
          scanners(scannerUuid: $scannerUuid){
            scanners{
              config{
                doctorHosts{
                  host
                  port
                  scheme
                  owner
                  purpose
                }
              }
            }
          }
        }
        """

    @property
    def data(self) -> dict[str, Any] | None:
        return {
            "query": self.query,
            "variables": json.dumps({"scannerUuid": self._scanner_id}),
        }
