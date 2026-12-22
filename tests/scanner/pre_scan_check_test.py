"""Unit tests for the checks run before each scan."""

import logging

import pytest
from pytest_mock import plugin

from ostorlab.cli import agent_fetcher
from ostorlab.doctor import check
from ostorlab.scanner import pre_scan_check

_MODULE = "ostorlab.scanner.pre_scan_check"


def _definition(mocker: plugin.MockerFixture, keys: list[str]) -> None:
    definition = mocker.MagicMock()
    definition.agents = [mocker.MagicMock(key=key) for key in keys]
    mocker.patch(
        f"{_MODULE}.callbacks._extract_agent_group_definition", return_value=definition
    )


def testCheckAgents_whenOneAgentIsNotFound_returnsErrorListingIt(
    mocker: plugin.MockerFixture,
) -> None:
    _definition(mocker, ["agent/ostorlab/nmap", "agent/ostorlab/missing"])

    def details(key: str, **kwargs: object) -> dict[str, object]:
        if key == "agent/ostorlab/missing":
            raise agent_fetcher.AgentDetailsNotFound()
        return {}

    mocker.patch(f"{_MODULE}.agent_fetcher.get_details", side_effect=details)

    result = pre_scan_check.check_agents({"id": 1}, api_key="key", api_url=None)

    assert result.status == check.Status.ERROR
    assert result.details == ["✗ agent/ostorlab/missing"]


def testCheckAgents_whenAllFound_returnsOk(mocker: plugin.MockerFixture) -> None:
    _definition(mocker, ["agent/ostorlab/nmap"])
    mocker.patch(f"{_MODULE}.agent_fetcher.get_details", return_value={})

    result = pre_scan_check.check_agents({"id": 1}, api_key="key", api_url=None)

    assert result.status == check.Status.OK


def testCheckLeftovers_whenServicesOfTheSameScanExist_returnsWarningWithScopedFix(
    mocker: plugin.MockerFixture,
) -> None:
    client = mocker.MagicMock()
    client.services.list.return_value = [mocker.MagicMock()]
    client.networks.list.return_value = []
    mocker.patch(f"{_MODULE}.docker.from_env", return_value=client)

    result = pre_scan_check.check_leftovers(1234)

    assert result.status == check.Status.WARNING
    assert result.fix is not None
    assert "label=ostorlab.universe=1234" in result.fix
    client.services.list.assert_called_once_with(
        filters={"label": "ostorlab.universe=1234"}
    )


def testRun_whenACheckCrashes_returnsAWarningAndRunsTheOthers(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(f"{_MODULE}.check_agents", side_effect=RuntimeError("boom"))
    ok = check.CheckResult(name="x", status=check.Status.OK, summary="ok")
    mocker.patch(f"{_MODULE}.disk_check.check_disk", return_value=ok)
    mocker.patch(
        f"{_MODULE}.container_network_check.check_container_network", return_value=ok
    )
    mocker.patch(f"{_MODULE}.check_leftovers", return_value=ok)
    mocker.patch(f"{_MODULE}._scan_targets", return_value=[])

    results = pre_scan_check.run({"id": 7}, api_key="key", api_url=None)

    assert [result.status for result in results] == [
        check.Status.OK,
        check.Status.WARNING,
        check.Status.OK,
        check.Status.OK,
    ]


def testScanTargets_keepsLinksAndDomainsOnly(mocker: plugin.MockerFixture) -> None:
    from ostorlab.assets import domain_name
    from ostorlab.assets import ipv4
    from ostorlab.assets import link

    mocker.patch(
        f"{_MODULE}.callbacks._extract_assets",
        return_value=[
            link.Link(url="https://shop.example.com/login", method="GET"),
            domain_name.DomainName(name="api.example.com"),
            ipv4.IPv4(host="10.0.0.5", version=4, mask="32"),
        ],
    )

    targets = pre_scan_check._scan_targets({"asset": {}})

    assert targets == ["https://shop.example.com/login", "https://api.example.com/"]


def testScanTargets_withAnApiSchemaScan_returnsItsEndpoint() -> None:
    request = {
        "asset": {
            "__typename": "UrlAssetType",
            "urls": ["https://api.example.com/graphql"],
            "apiSchemaUrl": "https://storage.example.com/schema.graphql",
        }
    }

    targets = pre_scan_check._scan_targets(request)

    assert targets == ["https://api.example.com/graphql"]


def testRun_whenAProblemHasNoFix_logsItWithoutAFixClause(
    mocker: plugin.MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    mocker.patch(f"{_MODULE}.check_agents", side_effect=RuntimeError("boom"))
    ok = check.CheckResult(name="x", status=check.Status.OK, summary="ok")
    mocker.patch(f"{_MODULE}.disk_check.check_disk", return_value=ok)
    mocker.patch(
        f"{_MODULE}.container_network_check.check_container_network", return_value=ok
    )
    mocker.patch(f"{_MODULE}.check_leftovers", return_value=ok)
    mocker.patch(f"{_MODULE}._scan_targets", return_value=[])

    with caplog.at_level(logging.WARNING):
        pre_scan_check.run({"id": 7}, api_key="key", api_url=None)

    assert "Scan 7: Pre-scan check: could not run (RuntimeError)." in caplog.text
    assert "Fix:" not in caplog.text


def testRun_whenACheckDoesNotApply_leavesItOut(mocker: plugin.MockerFixture) -> None:
    ok = check.CheckResult(name="x", status=check.Status.OK, summary="ok")
    mocker.patch(f"{_MODULE}.check_agents", return_value=ok)
    mocker.patch(f"{_MODULE}.disk_check.check_disk", return_value=None)
    mocker.patch(
        f"{_MODULE}.container_network_check.check_container_network", return_value=ok
    )
    mocker.patch(f"{_MODULE}.check_leftovers", return_value=ok)
    mocker.patch(f"{_MODULE}._scan_targets", return_value=[])

    results = pre_scan_check.run({"id": 7}, api_key="key", api_url=None)

    assert len(results) == 3


def testRun_withAProblemAndAFix_logsOneLineWithTheFailedItemsAndTheFix(
    mocker: plugin.MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    ok = check.CheckResult(name="x", status=check.Status.OK, summary="ok")
    mocker.patch(f"{_MODULE}.check_leftovers", return_value=ok)
    mocker.patch(f"{_MODULE}.check_agents", return_value=ok)
    mocker.patch(f"{_MODULE}.disk_check.check_disk", return_value=ok)
    mocker.patch(
        f"{_MODULE}.container_network_check.check_container_network",
        return_value=check.CheckResult(
            name="Container network",
            status=check.Status.WARNING,
            summary="some addresses may not be reachable by the scans",
            details=["✓ Ostorlab API", "✗ Target http://10.0.0.1/: not reachable"],
            fix="Open access from this machine to 10.0.0.1:80.",
        ),
    )
    mocker.patch(f"{_MODULE}._scan_targets", return_value=[])

    with caplog.at_level(logging.WARNING):
        pre_scan_check.run({"id": 7}, api_key="key", api_url=None)

    assert caplog.messages == [
        (
            "Scan 7: Container network: some addresses may not be reachable by the scans "
            "(Target http://10.0.0.1/: not reachable). Fix: Open access from this machine to 10.0.0.1:80."
        )
    ]


def testRun_whenAllChecksPass_logsNothing(
    mocker: plugin.MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    ok = check.CheckResult(name="x", status=check.Status.OK, summary="ok")
    mocker.patch(f"{_MODULE}.check_leftovers", return_value=ok)
    mocker.patch(f"{_MODULE}.check_agents", return_value=ok)
    mocker.patch(f"{_MODULE}.disk_check.check_disk", return_value=ok)
    mocker.patch(
        f"{_MODULE}.container_network_check.check_container_network", return_value=ok
    )
    mocker.patch(f"{_MODULE}._scan_targets", return_value=[])

    with caplog.at_level(logging.WARNING):
        pre_scan_check.run({"id": 7}, api_key="key", api_url=None)

    assert caplog.messages == []
