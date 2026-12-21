"""Unit tests for the Scanner doctor check."""

from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import scanner_check

_MODULE = "ostorlab.doctor.scanner_check"


def _mock_processes(mocker: plugin.MockerFixture, cmdlines: list[list[str]]) -> None:
    processes = []
    for cmdline in cmdlines:
        process = mocker.MagicMock()
        process.info = {"cmdline": cmdline}
        processes.append(process)
    mocker.patch("psutil.process_iter", return_value=processes)


def testCheckScanner_whenUpToDateAndRunning_returnsOk(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}._installed_version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    _mock_processes(
        mocker,
        [["/usr/bin/python3", "ostorlab", "scanner", "--scanner-id=abc-123"]],
    )

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert result.status == check.Status.OK
    assert result.summary == "oxo 2.31.0, scanner abc-123 running"


def testCheckScanner_whenUpdateAvailable_returnsWarningWithUpgradeFix(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}._installed_version", return_value="2.20.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update",
        return_value="2.31.0",
    )

    result = scanner_check.check_scanner(check.Context())

    assert result.status == check.Status.WARNING
    assert result.fix is not None and "pip install -U" in result.fix


def testCheckScanner_whenScannerNotRunning_returnsWarningWithServiceFix(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}._installed_version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    _mock_processes(
        mocker, [["bash"], ["ostorlab", "scanner", "--scanner-id", "other"]]
    )

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert result.status == check.Status.WARNING
    assert result.summary == "oxo 2.31.0, scanner abc-123 not running on this machine"
    assert result.fix is not None and "service" in result.fix
