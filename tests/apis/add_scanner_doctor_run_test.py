"""Unit tests for the request saving a doctor run of a scanner."""

import json

from ostorlab.apis import add_scanner_doctor_run
from ostorlab.doctor import check


def testAddScannerDoctorRunData_always_sendsTheRunWithUppercaseStatuses() -> None:
    results = [
        check.CheckResult(name="Docker", status=check.Status.OK, summary="27.3.1"),
        check.CheckResult(
            name="Disk",
            status=check.Status.WARNING,
            summary="40 GB free",
            details=["Large scans may need up to 100 GB free."],
            fix="Free 60 GB.",
        ),
    ]
    request = add_scanner_doctor_run.AddScannerDoctorRunAPIRequest(
        scanner_id="scanner-uuid",
        results=results,
        oxo_version="1.2.3",
        hostname="scanner-1",
    )

    data = request.data

    assert data is not None
    assert "addScannerDoctorRun(scannerDoctorRun: $scannerDoctorRun)" in str(
        data["query"]
    )
    assert json.loads(data["variables"]) == {
        "scannerDoctorRun": {
            "scannerUuid": "scanner-uuid",
            "trigger": "MANUAL",
            "oxoVersion": "1.2.3",
            "hostname": "scanner-1",
            "results": [
                {
                    "name": "Docker",
                    "status": "OK",
                    "summary": "27.3.1",
                    "details": [],
                    "fix": None,
                },
                {
                    "name": "Disk",
                    "status": "WARNING",
                    "summary": "40 GB free",
                    "details": ["Large scans may need up to 100 GB free."],
                    "fix": "Free 60 GB.",
                },
            ],
        }
    }
