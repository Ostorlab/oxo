"""Unit tests for the ostorlab doctor command."""

import json

from click import testing as click_testing
from pytest_mock import plugin

from ostorlab.cli import rootcli
from ostorlab.doctor import check

_RUN_CHECKS = "ostorlab.cli.doctor.doctor.doctor_runner.run_checks"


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

    result = runner.invoke(rootcli.rootcli, ["doctor"])

    assert result.exit_code == 0
    assert "[✓] Docker: Docker 27.3.1, swarm mode active" in result.output
    assert "No issues found!" in result.output


def testDoctor_whenACheckFails_printsTheFixAndExitsOne(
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

    result = runner.invoke(rootcli.rootcli, ["doctor"])

    assert result.exit_code == 1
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

    result = runner.invoke(rootcli.rootcli, ["doctor", "--json"])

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
