"""Get from the platform the hosts a scanner must reach, for `oxo scanner doctor`."""

import json
from typing import Any

from ostorlab.apis import request


class ScannerDoctorHostsAPIRequest(request.APIRequest):
    """The hosts the scanner and its agents reach. Kept apart from the scanner configuration query, so a platform
    that does not know this field never breaks the scanner start."""

    def __init__(self, scanner_id: str, with_ip_allowlist: bool = True) -> None:
        self._scanner_id = scanner_id
        # An older platform does not know ipAllowlist: the doctor asks again without it.
        self._with_ip_allowlist = with_ip_allowlist

    @property
    def query(self) -> str | None:
        ip_allowlist = "ipAllowlist" if self._with_ip_allowlist is True else ""
        return f"""
        query scanners($scannerUuid: UUID!){{
          scanners(scannerUuid: $scannerUuid){{
            scanners{{
              config{{
                doctorHosts{{
                  host
                  port
                  scheme
                  owner
                  purpose
                  {ip_allowlist}
                }}
              }}
            }}
          }}
        }}
        """

    @property
    def data(self) -> dict[str, Any] | None:
        return {
            "query": self.query,
            "variables": json.dumps({"scannerUuid": self._scanner_id}),
        }
