"""Unit tests for the oxo scanner doctor command."""

import json
from typing import Any

import httpx
import pytest
from click import testing as click_testing
from pytest_mock import plugin

from ostorlab.cli import rootcli
from ostorlab.doctor import check
from ostorlab.scanner import saved_credentials

_RUN_CHECKS = "ostorlab.cli.doctor.doctor.doctor_runner.run_checks"
_LOAD = "ostorlab.cli.doctor.doctor.saved_credentials.load"


@pytest.fixture(autouse=True)
def _no_saved_scanner(mocker: plugin.MockerFixture) -> None:
    """Never read the scanner saved on the machine running the tests."""
    mocker.patch(_LOAD, return_value=None)


@pytest.fixture(autouse=True)
def _platform(mocker: plugin.MockerFixture) -> Any:
    """The platform saves every doctor run it receives."""
    runner = mocker.patch(
        "ostorlab.cli.doctor.doctor.authenticated_runner.AuthenticatedAPIRunner"
    )
    runner.return_value.execute.return_value = {
        "data": {"addScannerDoctorRun": {"scannerDoctorRun": {"id": "1"}}}
    }
    return runner


def testDoctor_whenAllChecksPass_printsNoIssuesAndExitsZero(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        _RUN_CHECKS,
        return_value=[
            check.CheckResult(
                name="Docker",
                status=check.Status.OK,
                summary="Docker 27.3.1, swarm mode active",
            )
        ],
    )
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "doctor"])

    assert result.exit_code == 0
    assert "[✓] Docker: Docker 27.3.1, swarm mode active" in result.output
    assert "No issues found!" in result.output


def testDoctor_whenACheckFails_printsTheFixAndExitsZero(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        _RUN_CHECKS,
        return_value=[
            check.CheckResult(
                name="Docker",
                status=check.Status.ERROR,
                summary="Docker is not running",
                fix="Install Docker and start it.",
            ),
            check.CheckResult(
                name="Host size", status=check.Status.WARNING, summary="8 GB RAM"
            ),
        ],
    )
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "doctor"])

    assert result.exit_code == 0
    assert "[✗] Docker: Docker is not running" in result.output
    assert "→ Install Docker and start it." in result.output
    assert "Doctor found issues in 2 categories." in result.output


def testDoctor_withJsonFlag_printsTheResultsAsJson(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        _RUN_CHECKS,
        return_value=[
            check.CheckResult(
                name="Docker", status=check.Status.WARNING, summary="swarm inactive"
            )
        ],
    )
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "doctor", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == [
        {
            "name": "Docker",
            "status": "warning",
            "summary": "swarm inactive",
            "details": [],
            "fix": None,
        }
    ]


def testDoctor_whenNoCheckRuns_saysSoInsteadOfNoIssues(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "doctor"])

    assert result.exit_code == 0
    assert "No checks ran." in result.output
    assert "No issues found!" not in result.output


def testDoctor_withOptions_passesThemToTheChecks(
    mocker: plugin.MockerFixture,
) -> None:
    run_checks = mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    runner.invoke(
        rootcli.rootcli,
        [
            "--api-key",
            "test-key",
            "scanner",
            "doctor",
            "--scanner-id",
            "42",
            "--target",
            "https://example.com",
            "--target",
            "https://ostorlab.co",
            "--api-url",
            "https://api.example.com/apis/graphql",
            "--scanner-url",
            "https://scanner.example.com/graphql",
        ],
    )

    context = run_checks.call_args.args[0]
    assert context.api_key == "test-key"
    assert context.scanner_id == "42"
    assert context.targets == ("https://example.com", "https://ostorlab.co")
    assert context.api_url == "https://api.example.com/apis/graphql"
    assert context.scanner_url == "https://scanner.example.com/graphql"


def testDoctor_whenAScannerWasStartedOnThisMachine_checksItWithItsSavedKey(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        _LOAD,
        return_value=saved_credentials.SavedCredentials(
            scanner_id="scanner-1",
            api_key="saved-key",
            api_url="https://api.example.com/apis/graphql",
        ),
    )
    run_mock = mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "doctor"])

    context = run_mock.call_args.args[0]
    assert result.exit_code == 0
    assert "Scanner scanner-1" in result.output
    assert context.scanner_id == "scanner-1"
    assert context.api_key == "saved-key"
    assert context.api_url == "https://api.example.com/apis/graphql"


def testDoctor_whenAnotherScannerIdIsGiven_doesNotUseTheSavedKey(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        _LOAD,
        return_value=saved_credentials.SavedCredentials(
            scanner_id="scanner-1", api_key="saved-key"
        ),
    )
    mocker.patch(
        "ostorlab.cli.doctor.doctor.config_manager.ConfigurationManager"
    ).return_value.api_key = None
    run_mock = mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    runner.invoke(rootcli.rootcli, ["scanner", "doctor", "--scanner-id", "scanner-2"])

    context = run_mock.call_args.args[0]
    assert context.scanner_id == "scanner-2"
    assert context.api_key is None


def testDoctor_whenNoScannerOnThisMachine_saysOnlyTheMachineIsChecked(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "doctor"])

    assert "only the machine is checked" in result.output


def testDoctor_withAScanner_savesTheRunInItsHistory(
    mocker: plugin.MockerFixture, _platform: Any
) -> None:
    mocker.patch(
        _RUN_CHECKS,
        return_value=[
            check.CheckResult(
                name="Disk",
                status=check.Status.WARNING,
                summary="37 GB free",
                details=["Large scans may need up to 100 GB free."],
                fix="Free 63 GB.",
            )
        ],
    )
    runner = click_testing.CliRunner()

    result = runner.invoke(
        rootcli.rootcli,
        ["--api-key", "key", "scanner", "doctor", "--scanner-id", "scanner-1"],
    )

    request = _platform.return_value.execute.call_args.args[0]
    variables = json.loads(request.data["variables"])["scannerDoctorRun"]
    assert "Saved in the doctor history of the scanner on Ostorlab." in result.output
    assert variables["scannerUuid"] == "scanner-1"
    assert variables["trigger"] == "MANUAL"
    assert variables["results"] == [
        {
            "name": "Disk",
            "status": "WARNING",
            "summary": "37 GB free",
            "details": ["Large scans may need up to 100 GB free."],
            "fix": "Free 63 GB.",
        }
    ]


def testDoctor_whenThePlatformCannotSaveTheRun_stillShowsTheResults(
    mocker: plugin.MockerFixture, _platform: Any
) -> None:
    mocker.patch(_RUN_CHECKS, return_value=[])
    _platform.return_value.execute.side_effect = httpx.ConnectError("down")
    runner = click_testing.CliRunner()

    result = runner.invoke(
        rootcli.rootcli,
        ["--api-key", "key", "scanner", "doctor", "--scanner-id", "scanner-1"],
    )

    assert result.exit_code == 0
    assert "Could not save this run on Ostorlab (ConnectError)." in result.output


def testDoctor_withoutScanner_doesNotSaveTheRun(
    mocker: plugin.MockerFixture, _platform: Any
) -> None:
    mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    runner.invoke(rootcli.rootcli, ["scanner", "doctor"])

    _platform.return_value.execute.assert_not_called()


def testDoctor_whenTheTokenFileIsCorrupt_stillExitsZero(
    mocker: plugin.MockerFixture, _platform: Any
) -> None:
    mocker.patch(_RUN_CHECKS, return_value=[])
    type(
        mocker.patch(
            "ostorlab.cli.doctor.doctor.config_manager.ConfigurationManager"
        ).return_value
    ).authorization_token = mocker.PropertyMock(
        side_effect=json.JSONDecodeError("Expecting value", "", 0)
    )
    runner = click_testing.CliRunner()

    result = runner.invoke(
        rootcli.rootcli, ["scanner", "doctor", "--scanner-id", "scanner-1"]
    )

    assert result.exit_code == 0
    assert "Could not save this run on Ostorlab (JSONDecodeError)." in result.output
    _platform.return_value.execute.assert_not_called()
