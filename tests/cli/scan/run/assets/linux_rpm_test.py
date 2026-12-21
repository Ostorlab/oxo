"""Tests for scan run linux-rpm command."""

from click.testing import CliRunner
from pytest_mock import plugin

from ostorlab.assets import linux_rpm as linux_rpm_asset
from ostorlab.cli import rootcli


def testScanRunLinuxRpm_whenNoOptionsProvided_shouldExitAndShowError(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-rpm command with no options and no sub command.
    Should show error message and exit with exit_code = 2."""

    runner = CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    result = runner.invoke(
        rootcli.rootcli, ["scan", "run", "--agent=agent1 --agent=agent2", "linux-rpm"]
    )

    assert (
        "Command missing either file path or source url of the rpm file."
        in result.output
    )
    assert result.exit_code == 2


def testScanRunLinuxRpm_whenBothFileAndUrlOptionsAreProvided_shouldExitAndShowError(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-rpm command when both file & url options are provided.
    Should show error message and exit with exit_code = 2."""

    runner = CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    command = [
        "scan",
        "run",
        "--agent=agent1",
        "linux-rpm",
        "--file",
        "tests/__init__.py",
        "--url",
        "url1",
    ]
    result = runner.invoke(rootcli.rootcli, command)

    assert "Command accepts either path or source url of the rpm file." in result.output
    assert result.exit_code == 2


def testScanRunLinuxRpm_whenUrlIsProvided_callScanWithValidListOfAssets(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-rpm command with --url option.
    Should call scan with LinuxRpm assets holding the urls."""

    runner = CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    scan_mocked = mocker.patch(
        "ostorlab.runtimes.local.LocalRuntime.scan", return_value=None
    )

    result = runner.invoke(
        rootcli.rootcli,
        [
            "scan",
            "run",
            "--agent=agent1",
            "linux-rpm",
            "--url",
            "https://ostorlab.co/a",
            "--url",
            "https://ostorlab.co/b",
        ],
    )

    assert result.exit_code == 0
    assert scan_mocked.call_count == 1
    assets = scan_mocked.call_args_list[0].kwargs["assets"]
    assert len(assets) == 2
    assert all(isinstance(a, linux_rpm_asset.LinuxRpm) for a in assets)
    assert [a.content_url for a in assets] == [
        "https://ostorlab.co/a",
        "https://ostorlab.co/b",
    ]


def testScanRunLinuxRpm_whenFileProvided_callScanWithValidListOfAssets(
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo scan run linux-rpm command with --file option.
    Should call scan with a LinuxRpm asset holding the content and path."""

    runner = CliRunner()
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.can_run", return_value=True)
    scan_mocked = mocker.patch(
        "ostorlab.runtimes.local.LocalRuntime.scan", return_value=None
    )

    with runner.isolated_filesystem():
        with open("sample.bin", "wb") as f:
            f.write(b"binary content")

        result = runner.invoke(
            rootcli.rootcli,
            ["scan", "run", "--agent=agent1", "linux-rpm", "--file", "sample.bin"],
        )

    assert result.exit_code == 0
    assert scan_mocked.call_count == 1
    assets = scan_mocked.call_args_list[0].kwargs["assets"]
    assert len(assets) == 1
    assert isinstance(assets[0], linux_rpm_asset.LinuxRpm)
    assert assets[0].content == b"binary content"
    assert assets[0].path == "sample.bin"
