"""Unit tests for the Scanner doctor check."""

from importlib import metadata

import httpx
import pytest
from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import scanner_check

_MODULE = "ostorlab.doctor.scanner_check"


@pytest.fixture(autouse=True)
def _mock_on_the_machine(mocker: plugin.MockerFixture) -> None:
    """The doctor runs on the machine, unless a test says otherwise."""
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=False)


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
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    _mock_processes(
        mocker,
        [["/usr/bin/python3", "ostorlab", "scanner", "--scanner-id=abc-123"]],
    )

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert result.status == check.Status.OK
    assert result.summary == "oxo 2.31.0 installed here, scanner abc-123 running"


def testCheckScanner_whenUpdateAvailable_returnsWarningWithUpgradeFix(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.20.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update",
        return_value="2.31.0",
    )
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.is_running_in_official_docker_image",
        return_value=False,
    )

    result = scanner_check.check_scanner(check.Context())

    assert result.status == check.Status.WARNING
    assert result.fix is not None and "pip install -U" in result.fix


def testCheckScanner_whenScannerNotRunning_returnsWarningWithServiceFix(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    _mock_processes(
        mocker, [["bash"], ["ostorlab", "scanner", "--scanner-id", "other"]]
    )

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert result.status == check.Status.WARNING
    assert (
        result.summary
        == "oxo 2.31.0 installed here, scanner abc-123 not running on this machine"
    )
    assert result.fix is not None
    assert (
        "https://docs.ostorlab.co/onprem_scanner/#keep-the-scanner-running"
        in result.fix
    )
    assert result.fix is not None and "service" in result.fix


def testCheckScanner_whenUpdateAvailableInTheOfficialImage_returnsPullFix(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.20.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update",
        return_value="2.31.0",
    )
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.is_running_in_official_docker_image",
        return_value=True,
    )

    result = scanner_check.check_scanner(check.Context())

    assert result.fix is not None and "pull the latest ostorlab/oxo image" in result.fix
    assert "pip install" not in result.fix


def testCheckScanner_whenPackageMetadataIsMissing_showsUnknownVersion(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.metadata.version",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )

    result = scanner_check.check_scanner(check.Context())

    assert result.summary == "oxo unknown installed here"


@pytest.mark.parametrize(
    "cmdline",
    [
        ["ostorlab", "scanner", "--scanner-id=abc-1234"],
        ["ostorlab", "scanner", "--log-file", "/var/log/abc-123.log"],
        ["ostorlab", "scanner", "--scanner-id"],
        ["ostorlab", "scanner", "doctor", "--scanner-id", "abc-123"],
        ["sudo", "oxo", "--api-key", "k", "scanner", "doctor", "--scanner-id=abc-123"],
    ],
)
def testCheckScanner_whenOnlyASimilarArgumentMatches_returnsNotRunning(
    mocker: plugin.MockerFixture, cmdline: list[str]
) -> None:
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    _mock_processes(mocker, [cmdline])

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert (
        result.summary
        == "oxo 2.31.0 installed here, scanner abc-123 not running on this machine"
    )


def testCheckScanner_whenAnArgumentValueIsDoctor_stillSeesTheScanner(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    _mock_processes(
        mocker,
        [
            [
                "ostorlab",
                "scanner",
                "--scanner-id=abc-123",
                "--snapshot-bucket",
                "doctor",
            ]
        ],
    )

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert result.summary == "oxo 2.31.0 installed here, scanner abc-123 running"


def testCheckScanner_whenPypiCannotBeReached_saysTheVersionIsNotChecked(
    mocker: plugin.MockerFixture,
) -> None:
    # Pinned: without package metadata, e.g. from a source checkout, the updater never calls PyPI.
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.31.0")
    mocker.patch(
        "ostorlab.auto_updater.httpx.get", side_effect=httpx.ConnectError("blocked")
    )
    _mock_processes(mocker, [])

    result = scanner_check.check_scanner(check.Context())

    assert result.status == check.Status.WARNING
    assert "could not check PyPI for a newer oxo version" in result.details
    assert result.fix is not None
    assert "Allow HTTPS to pypi.org" in result.fix


def testCheckScanner_inAContainerWithoutTheScannerProcess_saysItIsNotChecked(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=True)
    _mock_processes(mocker, [])

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert result.status == check.Status.WARNING
    assert (
        result.summary
        == "oxo 2.31.0 installed here, scanner abc-123 not checked from this container"
    )
    assert result.fix is not None
    assert (
        "docker exec <container> oxo scanner doctor --api-key <api-key> --scanner-id <scanner-id>"
        in result.fix
    )
    assert "Start the scanner" not in result.fix


def testCheckScanner_inTheScannerContainer_seesTheScannerRunning(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}.metadata.version", return_value="2.31.0")
    mocker.patch(
        f"{_MODULE}.auto_updater.AutoUpdater.get_available_update", return_value=None
    )
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=True)
    _mock_processes(mocker, [["oxo", "scanner", "--scanner-id", "abc-123"]])

    result = scanner_check.check_scanner(check.Context(scanner_id="abc-123"))

    assert result.status == check.Status.OK
    assert result.summary == "oxo 2.31.0 installed here, scanner abc-123 running"
