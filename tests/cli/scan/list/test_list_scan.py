"""Tests for scan list command."""

from typing import TypedDict
from unittest import mock

import pytest_httpx
from click.testing import CliRunner
from pytest_mock import plugin

from ostorlab.apis.runners import authenticated_runner
from ostorlab.cli import console
from ostorlab.cli import rootcli
from ostorlab.cli.scan.list import list as list_scan
from ostorlab.runtimes import runtime
from ostorlab.runtimes.local import runtime as local_runtime
from ostorlab.runtimes.local.models import models


class _ServiceSpec(TypedDict):
    Labels: dict[str, str]


class _Service(TypedDict):
    CreatedAt: str
    Spec: _ServiceSpec


@mock.patch.object(local_runtime.LocalRuntime, "list")
def testOstorlabScanListCLI_whenRuntimeIsLocal_showsListOfScans(
    mock_scan_list: mock.MagicMock, mocker: plugin.MockerFixture
) -> None:
    """Test ostorlab scan list command with local as the runtime option.
    Should show list of scans.
    """

    services: list[_Service] = [
        {
            "CreatedAt": "2021-12-27T13:37:02.795789947Z",
            "Spec": {"Labels": {"ostorlab.universe": "qmwjef"}},
        },
        {
            "CreatedAt": "2021-12-27T13:37:02.095789947Z",
            "Spec": {"Labels": {"ostorlab.universe": "klwjfh"}},
        },
    ]
    scans = [
        runtime.Scan(
            id=service["Spec"]["Labels"]["ostorlab.universe"],
            asset="File(/tmp/test)",
            created_time=service["CreatedAt"],
            progress=None,
        )
        for service in services
    ]

    mock_scan_list.return_value = scans
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    runner = CliRunner()
    result = runner.invoke(rootcli.rootcli, ["scan", "--runtime=local", "list"])

    assert all(str(scan.id) in result.output for scan in scans)
    mock_scan_list.assert_called()


@mock.patch.object(local_runtime.LocalRuntime, "list")
def testOstorlabScanListCLI_whenRuntimeIsLocalAndStateIsProvided_showsFilteredListOfScans(
    mock_scan_list: mock.MagicMock, mocker: plugin.MockerFixture
) -> None:
    """Test ostorlab scan list command with local runtime and state filter.
    Should show list of scans filtered by state.
    """

    scans = [
        runtime.Scan(
            id="1",
            asset="File(/tmp/test)",
            created_time="2021-12-27T13:37:02.795789947Z",
            progress="done",
        ),
    ]

    mock_scan_list.return_value = scans
    mocker.patch("ostorlab.runtimes.local.LocalRuntime.__init__", return_value=None)
    runner = CliRunner()
    result = runner.invoke(
        rootcli.rootcli, ["scan", "--runtime=local", "list", "--state=done"]
    )

    assert all(str(scan.id) in result.output for scan in scans)
    mock_scan_list.assert_called_with(page=1, number_elements=10, state="done")


def testPrepareAssetStr_whenASNScan_returnsASN(asn_scan: models.Scan) -> None:
    """Ensure the asset of an ASN scan is shown in the local scan list."""
    assert list_scan._prepare_asset_str(asn_scan.id) == "ASN: 15169"
