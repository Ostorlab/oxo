"""Unit tests for the oxo scanner doctor command."""

import importlib
import json

import pytest
from click import testing as click_testing
from pytest_mock import plugin

from ostorlab.cli import rootcli
from ostorlab.doctor import check
from ostorlab.scanner import saved_credentials

# The package exposes the click command under the same name as the module.
doctor_cli = importlib.import_module("ostorlab.cli.doctor.doctor")
_RUN_CHECKS = "ostorlab.cli.doctor.doctor.doctor_runner.run_checks"
_LOAD = "ostorlab.cli.doctor.doctor.saved_credentials.load"


@pytest.fixture(autouse=True)
def _no_saved_scanner(mocker: plugin.MockerFixture) -> None:
    """Never read the scanner saved on the machine running the tests."""
    mocker.patch(_LOAD, return_value=None)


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
    assert "✗ Doctor found 1 problem and 1 warning." in result.output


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


def testDoctor_withAScannerAndJson_printsOnlyTheResults(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    result = runner.invoke(
        rootcli.rootcli,
        [
            "--api-key",
            "key",
            "scanner",
            "doctor",
            "--scanner-id",
            "scanner-1",
            "--json",
        ],
    )

    assert result.exit_code == 0
    assert json.loads(result.output) == []


def testDoctor_whenAnApiKeyIsGivenForTheSavedScanner_usesTheGivenKey(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        _LOAD,
        return_value=saved_credentials.SavedCredentials(
            scanner_id="scanner-1", api_key="saved-key"
        ),
    )
    run_mock = mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    runner.invoke(rootcli.rootcli, ["--api-key", "cli-key", "scanner", "doctor"])

    context = run_mock.call_args.args[0]
    assert context.scanner_id == "scanner-1"
    assert context.api_key == "cli-key"


def testDoctor_whenTheSavedScannerHasAScannerUrl_usesIt(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        _LOAD,
        return_value=saved_credentials.SavedCredentials(
            scanner_id="scanner-1",
            api_key="saved-key",
            scanner_url="https://scanner.example.com/graphql",
        ),
    )
    run_mock = mocker.patch(_RUN_CHECKS, return_value=[])
    runner = click_testing.CliRunner()

    runner.invoke(rootcli.rootcli, ["scanner", "doctor"])

    context = run_mock.call_args.args[0]
    assert context.scanner_url == "https://scanner.example.com/graphql"


def testDoctor_withJson_writesTheMarksAsTheyAre(mocker: plugin.MockerFixture) -> None:
    mocker.patch(
        _RUN_CHECKS,
        return_value=[
            check.CheckResult(
                name="Ostorlab services",
                status=check.Status.OK,
                summary="5 services reachable",
                details=["✓ Ostorlab API (api.ostorlab.co:443)"],
            )
        ],
    )
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "doctor", "--json"])

    assert "✓ Ostorlab API" in result.output
    assert "\\u2713" not in result.output


@pytest.mark.parametrize(
    "statuses,closing,style",
    [
        ([check.Status.ERROR], "✗ Doctor found 1 problem.", "bold red"),
        (
            [check.Status.ERROR, check.Status.ERROR],
            "✗ Doctor found 2 problems.",
            "bold red",
        ),
        (
            [check.Status.ERROR, check.Status.WARNING],
            "✗ Doctor found 1 problem and 1 warning.",
            "bold red",
        ),
        (
            [check.Status.ERROR, check.Status.WARNING, check.Status.WARNING],
            "✗ Doctor found 1 problem and 2 warnings.",
            "bold red",
        ),
        ([check.Status.WARNING], "! Doctor found 1 warning.", "bold yellow"),
        (
            [check.Status.WARNING, check.Status.WARNING, check.Status.OK],
            "! Doctor found 2 warnings.",
            "bold yellow",
        ),
    ],
)
def testRender_withIssues_closesWithTheExactCounts(
    mocker: plugin.MockerFixture,
    statuses: list[check.Status],
    closing: str,
    style: str,
) -> None:
    console = mocker.patch("ostorlab.cli.doctor.doctor.console")
    results = [
        check.CheckResult(name=f"Check {index}", status=status, summary="summary")
        for index, status in enumerate(statuses)
    ]

    doctor_cli.render(results)

    last_line = console.print.call_args_list[-1].args[0]
    assert last_line.plain == closing
    assert last_line.style == style
