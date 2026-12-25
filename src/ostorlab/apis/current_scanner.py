"""Ask the scanning engine which scanner an API key belongs to."""

from typing import Any

from ostorlab.apis import request


class CurrentScannerAPIRequest(request.APIRequest):
    """The scanner of the scanner API key of the request."""

    @property
    def query(self) -> str | None:
        return """
        query {
          currentScanner {
            scannerId
          }
        }
        """

    @property
    def data(self) -> dict[str, Any] | None:
        return {"query": self.query}
