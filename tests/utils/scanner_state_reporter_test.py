"""Testing module for the scanner state reporter class."""

import json

import httpx
import pytest
import pytest_mock

from ostorlab.apis.runners import runner as api_runner
from ostorlab.utils import scanner_state_reporter
from ostorlab.utils.definitions import ScannerState


class Memory:
    percent: float = 10
    total: int = 33454317568


class Disk:
    percent: float = 50.0
    total: int = 107374182400  # 100 GB in bytes


def testReportMethod_whenCalled_updateValuesCorrectly(
    mocker: pytest_mock.MockerFixture,
) -> None:
    """Test the report method to ensure that the values filled from the private capture_state method are correct."""
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    mocker.patch("psutil.cpu_percent", return_value=10)
    mocker.patch("psutil.cpu_count", return_value=10)
    mocker.patch("psutil.virtual_memory", return_value=Memory())
    mocker.patch("psutil.disk_usage", return_value=Disk())
    api_request_mock = mocker.patch(
        "ostorlab.apis.add_scanner_state.AddScannerStateAPIRequest"
    )
    state = ScannerState(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        scan_id=1,
        cpu_load=10,
        total_cpu=10,
        memory_load=10,
        total_memory=31,
        hostname="",
        ip="",
        disk_usage=50.0,
        total_disk=100,
    )
    report = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="",
        ip="",
        reporting_engine_api_key="reporting-engine-api-key",
    )
    report.scan_id = 1

    report.report()

    runner_mock.assert_called_once_with(
        api_key="reporting-engine-api-key", endpoint=None
    )
    runner_mock.return_value.execute.assert_called_once()
    assert api_request_mock.call_args.kwargs["state"] == state


def testScannerIdProperty_whenAccessed_returnsConstructorValue() -> None:
    """The scanner_id property should expose the value passed at construction."""
    report = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="", ip=""
    )

    assert report.scanner_id == "GGBD-DJJD-DKJK-DJDD"


_DOCTOR_RESULTS = [
    {
        "name": "Disk",
        "status": "error",
        "summary": "18 GB free",
        "details": ["/var/lib/docker: 18 GB free"],
        "fix": "Grow the disk.",
    }
]


def testReport_withDoctorResults_sendsThemUppercased(
    mocker: pytest_mock.MockerFixture,
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.return_value = {"data": {}}
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )
    reporter.doctor_results = _DOCTOR_RESULTS

    reporter.report()

    request = runner_mock.return_value.execute.call_args.args[0]
    sent = json.loads(request.data["variables"])["scannerState"]["doctorResults"]
    assert sent == [
        {
            "name": "Disk",
            "status": "ERROR",
            "summary": "18 GB free",
            "details": ["/var/lib/docker: 18 GB free"],
            "fix": "Grow the disk.",
        }
    ]


def testReport_whenPlatformRefusesDoctorResults_resendsTheStateWithoutThem(
    mocker: pytest_mock.MockerFixture,
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.side_effect = [
        api_runner.ResponseError("Response errors: Unknown field 'doctorResults'"),
        {"data": {}},
    ]
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )
    reporter.doctor_results = _DOCTOR_RESULTS

    reporter.report()

    assert runner_mock.return_value.execute.call_count == 2
    retry = runner_mock.return_value.execute.call_args_list[1].args[0]
    assert "doctorResults" not in json.loads(retry.data["variables"])["scannerState"]
    assert reporter.doctor_results is None


def testReport_withoutDoctorResults_doesNotSendTheField(
    mocker: pytest_mock.MockerFixture,
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.return_value = {"data": {}}
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )

    reporter.report()

    request = runner_mock.return_value.execute.call_args.args[0]
    assert "doctorResults" not in json.loads(request.data["variables"])["scannerState"]


def testReport_whenPlatformRefusesAStateWithoutDoctorResults_raises(
    mocker: pytest_mock.MockerFixture,
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.side_effect = api_runner.ResponseError("boom")
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )

    with pytest.raises(api_runner.ResponseError):
        reporter.report()

    assert runner_mock.return_value.execute.call_count == 1


def testReportScanProblem_whenPlatformAccepts_sendsTheProblemAndReturnsTrue(
    mocker: pytest_mock.MockerFixture,
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.return_value = {
        "data": {"reportScanProblem": {"success": True}}
    }
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )

    accepted = reporter.report_scan_problem(scan_id=42, message="disk full")

    assert accepted is True
    sent = runner_mock.return_value.execute.call_args.args[0]
    assert json.loads(sent.data["variables"]) == {
        "scannerUuid": "scanner-1",
        "scanId": 42,
        "message": "disk full",
    }


@pytest.mark.parametrize(
    "error",
    [
        api_runner.ResponseError("Response errors: Scan not found."),
        httpx.ConnectError("down"),
    ],
)
def testReportScanProblem_whenTheCallFails_returnsFalseWithoutRaising(
    mocker: pytest_mock.MockerFixture, error: Exception
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.side_effect = error
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )

    accepted = reporter.report_scan_problem(scan_id=42, message="disk full")

    assert accepted is False


def testReport_whenTheRetryAlsoFails_keepsTheDoctorResults(
    mocker: pytest_mock.MockerFixture,
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.side_effect = api_runner.ResponseError(
        "Response errors: scanner not found"
    )
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )
    reporter.doctor_results = _DOCTOR_RESULTS

    with pytest.raises(api_runner.ResponseError):
        reporter.report()

    assert reporter.doctor_results == _DOCTOR_RESULTS


def testReport_afterTheRefusal_doesNotSendTheScanCheckResultsEither(
    mocker: pytest_mock.MockerFixture,
) -> None:
    runner_mock = mocker.patch(
        "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner_mock.return_value.execute.side_effect = [
        api_runner.ResponseError("Response errors: Unknown field 'doctorResults'"),
        {"data": {}},
        {"data": {}},
    ]
    reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="scanner-1", hostname="host", ip="10.0.0.1"
    )
    reporter.doctor_results = _DOCTOR_RESULTS
    reporter.report()
    reporter.scan_check_results = _DOCTOR_RESULTS

    reporter.report()

    assert runner_mock.return_value.execute.call_count == 3
    last = runner_mock.return_value.execute.call_args_list[2].args[0]
    assert "doctorResults" not in json.loads(last.data["variables"])["scannerState"]
