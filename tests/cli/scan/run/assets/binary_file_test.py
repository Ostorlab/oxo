"""Tests for the scan flow shared by the binary file asset commands."""

from click import testing
from pytest_mock import plugin

from ostorlab import exceptions
from ostorlab.cli import rootcli


def testScanRunBinaryFile_whenScanCreated_linksAgentGroupAndAssets(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-deb command when the runtime returns a created scan.
    Should link the agent group and the assets to the created scan."""
    runner = testing.CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    created_scan = mocker.MagicMock(id=42)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.scan", return_value=created_scan)
    link_group_mocked = mocker.patch(
        "ostorlab.runtimes.local.LocalRuntime.link_agent_group_scan"
    )
    link_assets_mocked = mocker.patch(
        "ostorlab.runtimes.local.LocalRuntime.link_assets_scan"
    )

    result = runner.invoke(
        rootcli.rootcli,
        [
            "scan",
            "run",
            "--agent=agent1",
            "linux-deb",
            "--url",
            "https://ostorlab.co/a.deb",
        ],
    )

    assert result.exit_code == 0
    assert link_group_mocked.call_count == 1
    assert link_group_mocked.call_args[0][0] == created_scan
    assert link_assets_mocked.call_count == 1
    assert link_assets_mocked.call_args[0][0] == 42
    assert link_assets_mocked.call_args[0][1][0].content_url == (
        "https://ostorlab.co/a.deb"
    )


def testScanRunBinaryFile_whenScanRaisesOstorlabError_showsErrorMessage(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-elf command when the runtime scan raises an error.
    Should show the error message and not link anything."""
    runner = testing.CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    mocker.patch(
        "ostorlab.runtimes.local.LocalRuntime.scan",
        side_effect=exceptions.OstorlabError("scan failed"),
    )
    link_group_mocked = mocker.patch(
        "ostorlab.runtimes.local.LocalRuntime.link_agent_group_scan"
    )

    result = runner.invoke(
        rootcli.rootcli,
        [
            "scan",
            "run",
            "--agent=agent1",
            "linux-elf",
            "--url",
            "https://ostorlab.co/a.elf",
        ],
    )

    assert "An error was encountered while running the scan: scan failed" in (
        result.output
    )
    assert link_group_mocked.call_count == 0
