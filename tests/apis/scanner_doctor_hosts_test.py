"""Unit tests for the scanner doctor hosts request."""

from ostorlab.apis import scanner_doctor_hosts


def testScannerDoctorHostsQuery_byDefault_asksForTheIpAllowlist() -> None:
    request = scanner_doctor_hosts.ScannerDoctorHostsAPIRequest(scanner_id="id")

    query = request.query

    assert query is not None and "ipAllowlist" in query


def testScannerDoctorHostsQuery_withoutIpAllowlist_leavesTheFieldOut() -> None:
    request = scanner_doctor_hosts.ScannerDoctorHostsAPIRequest(
        scanner_id="id", with_ip_allowlist=False
    )

    query = request.query

    assert query is not None and "ipAllowlist" not in query
    assert "purpose" in query
