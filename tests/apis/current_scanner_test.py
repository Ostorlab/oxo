"""Unit tests for the request asking which scanner an API key belongs to."""

from ostorlab.apis import current_scanner


def testCurrentScannerData_always_asksForTheScannerId() -> None:
    request = current_scanner.CurrentScannerAPIRequest()

    data = request.data

    assert data is not None
    query = " ".join(str(data["query"]).split())
    assert query == "query { currentScanner { scannerId } }"
    assert list(data) == ["query"]
