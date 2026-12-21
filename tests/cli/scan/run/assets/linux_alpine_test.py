"""Tests for scan run linux-alpine command."""

from click.testing import CliRunner
from pytest_mock import plugin

from ostorlab.cli import rootcli


def testScanRunLinuxAlpine_whenNoOptionsProvided_shouldExitAndShowError(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-alpine command with no options and no sub command.
    Should show error message and exit with exit_code = 2."""

    runner = CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    result = runner.invoke(
        rootcli.rootcli,
        ["scan", "run", "--agent=agent1 --agent=agent2", "linux-alpine"],
    )

    assert (
        "Command missing either file path or source url of the apk file."
        in result.output
    )
    assert result.exit_code == 2


def testScanRunLinuxAlpine_whenBothFileAndUrlOptionsAreProvided_shouldExitAndShowError(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-alpine command when both file & url options are provided.
    Should show error message and exit with exit_code = 2."""

    runner = CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    command = [
        "scan",
        "run",
        "--agent=agent1",
        "linux-alpine",
        "--file",
        "tests/__init__.py",
        "--url",
        "url1",
    ]
    result = runner.invoke(rootcli.rootcli, command)

    assert result.exit_code == 2
