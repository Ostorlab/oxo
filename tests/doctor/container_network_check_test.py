"""Unit tests for the Container network doctor check."""

import contextlib
import ipaddress
from unittest import mock

import pytest
from pytest_mock import plugin

from ostorlab.apis.runners import authenticated_runner
from ostorlab.doctor import check
from ostorlab.doctor import container_network_check
from ostorlab.doctor import network
from ostorlab.doctor import ostorlab_services_check

_MODULE = "ostorlab.doctor.container_network_check"
TARGET = "https://intranet.example.com/"
SCAN_NETWORK = "ostorlab_doctor_test"


@pytest.fixture(autouse=True)
def _mock_scan_network(mocker: plugin.MockerFixture) -> None:
    """No real Docker network in unit tests."""
    mocker.patch(
        f"{_MODULE}.network.create_scan_network",
        side_effect=lambda: contextlib.nullcontext(SCAN_NETWORK),
    )


@pytest.fixture(autouse=True)
def _mock_services(mocker: plugin.MockerFixture) -> None:
    """Only the Ostorlab endpoints, to keep the counts small."""
    mocker.patch(
        f"{_MODULE}.ostorlab_services_check.list_container_endpoints",
        side_effect=ostorlab_services_check.endpoints,
    )


def _mock_probes(
    mocker: plugin.MockerFixture,
    container_blocked: set[str] | None = None,
    host_blocked: set[str] | None = None,
) -> mock.MagicMock:
    container_blocked = container_blocked or set()
    host_blocked = host_blocked or set()

    def from_container(
        urls: list[str], **kwargs: str | None
    ) -> dict[str, network.ProbeResult]:
        return {
            url: network.ProbeResult(
                url=url,
                reachable=url not in container_blocked,
                error=None
                if url not in container_blocked
                else "the connection times out",
            )
            for url in urls
        }

    def from_host(url: str) -> network.ProbeResult:
        return network.ProbeResult(
            url=url,
            reachable=url not in host_blocked,
            error=None if url not in host_blocked else "the connection times out",
        )

    container_probe = mocker.patch(
        f"{_MODULE}.network.probe_from_container", side_effect=from_container
    )
    mocker.patch(f"{_MODULE}.network.probe_from_host", side_effect=from_host)
    mocker.patch(f"{_MODULE}._find_overlaps", return_value=([], []))
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=False)
    mocker.patch(f"{_MODULE}.sys.platform", "linux")
    return container_probe


def testCheckContainerNetwork_whenAllReachable_returnsOk(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.status == check.Status.OK
    assert result.summary == "3 addresses reachable from containers"


def testCheckContainerNetwork_whenTargetBlockedOnlyForContainers_returnsFirewallError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, container_blocked={TARGET})

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.status == check.Status.ERROR
    assert (
        f"✗ Target {TARGET}: reachable from this machine, not from a container "
        "(the connection times out)" in result.details
    )
    assert result.fix is not None
    assert "firewall rule" in result.fix
    assert "intranet.example.com:443" in result.fix


def testCheckContainerNetwork_whenTargetUnreachableEverywhere_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, container_blocked={TARGET}, host_blocked={TARGET})

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.status == check.Status.WARNING
    assert result.fix is not None
    assert "intranet.example.com:443" in result.fix


def testCheckContainerNetwork_whenAnEndpointIsUnreachableEverywhere_doesNotCountIt(
    mocker: plugin.MockerFixture,
) -> None:
    api = authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT
    _mock_probes(mocker, container_blocked={api}, host_blocked={api})

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.OK
    assert result.summary == "1 of 2 addresses reachable from containers"
    assert (
        "✗ Ostorlab API: not reachable from this machine "
        "(the connection times out) nor from a container (the connection times out)"
        in result.details
    )


def testCheckContainerNetwork_whenOnlyADockerNetworkOverlaps_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)
    mocker.patch(
        f"{_MODULE}._find_overlaps",
        return_value=(
            ["Docker network ostorlab (172.18.0.0/16) overlaps 172.18.4.0/24"],
            [],
        ),
    )

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.WARNING
    assert result.fix is not None and "default-address-pools" in result.fix


def testCheckContainerNetwork_whenTestContainerCannotRun_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)
    mocker.patch(
        f"{_MODULE}.network.probe_from_container",
        side_effect=network.ContainerProbeError("pull access denied"),
    )

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.WARNING
    assert result.summary == "could not start a test container"
    assert result.fix is not None and "Fix Docker first" in result.fix


def testOverlaps_whenDockerSubnetsCoverCompanyRoutes_reportsEachOne(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}._read_host_routes",
        return_value=[
            ipaddress.IPv4Network("172.18.4.0/24"),
            ipaddress.IPv4Network("172.19.8.0/24"),
        ],
    )
    mocker.patch(
        f"{_MODULE}._list_docker_subnets",
        side_effect=lambda swarm: (
            {}
            if swarm is True
            else {
                "bridge": [ipaddress.IPv4Network("172.17.0.0/16")],
                "ostorlab": [
                    ipaddress.IPv4Network("172.18.0.0/16"),
                    ipaddress.IPv4Network("172.19.0.0/16"),
                ],
            }
        ),
    )

    local_overlaps, swarm_overlaps = container_network_check._find_overlaps()

    assert local_overlaps == [
        "Docker network ostorlab (172.18.0.0/16) overlaps 172.18.4.0/24",
        "Docker network ostorlab (172.19.0.0/16) overlaps 172.19.8.0/24",
    ]
    assert swarm_overlaps == []


def testHostRoutes_skipsDefaultRouteAndDockerInterfaces(
    mocker: plugin.MockerFixture, tmp_path: object
) -> None:
    routes = (
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "eth0\t00000000\t0101A8C0\t0003\t0\t0\t100\t00000000\n"
        "eth0\t0000A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\n"
        "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\n"
    )
    mocker.patch(f"{_MODULE}.sys.platform", "linux")
    mocker.patch("builtins.open", mocker.mock_open(read_data=routes))

    result = container_network_check._read_host_routes()

    assert result == [ipaddress.IPv4Network("192.168.0.0/24")]


def testCheckContainerNetwork_whenOneTargetIsBlockedForContainersAndOneEverywhere_fixesBoth(
    mocker: plugin.MockerFixture,
) -> None:
    unreachable = "https://unreachable.example.com/"
    _mock_probes(
        mocker,
        container_blocked={TARGET, unreachable},
        host_blocked={unreachable},
    )

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET, unreachable))
    )

    assert result.status == check.Status.ERROR
    assert result.fix is not None
    assert "blocks container traffic to intranet.example.com:443" in result.fix
    assert "Open access from this machine to unreachable.example.com:443." in result.fix


def testCheckContainerNetwork_whenAProxyIsSet_saysContainersDoNotUseIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, container_blocked={TARGET})
    mocker.patch.dict(
        f"{_MODULE}.os.environ", {"HTTPS_PROXY": "http://proxy:3128"}, clear=True
    )

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.fix is not None
    assert "HTTPS_PROXY is set on this machine, the scan containers do not use it" in (
        result.fix
    )


def testCheckContainerNetwork_whenATargetHasNoScheme_probesItOverHttps(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)

    result = container_network_check.check_container_network(
        check.Context(targets=("intranet.example.com",))
    )

    assert result.status == check.Status.OK
    assert "✓ Target https://intranet.example.com" in result.details


@pytest.mark.parametrize(
    "target",
    ["https://example.com:bad", "https://[::1"],
)
def testCheckContainerNetwork_whenATargetIsNotAUrl_reportsItWithoutProbingIt(
    mocker: plugin.MockerFixture, target: str
) -> None:
    _mock_probes(mocker)

    result = container_network_check.check_container_network(
        check.Context(targets=(target,))
    )

    assert result.status == check.Status.WARNING
    assert f"✗ Target {target}: not a URL" in result.details
    assert result.fix is not None
    assert "None:" not in result.fix


def testCheckContainerNetwork_whenRunInTheOxoImage_skipsTheOverlaps(
    mocker: plugin.MockerFixture,
) -> None:
    in_container = network.is_in_container
    _mock_probes(mocker)
    mocker.patch(f"{_MODULE}.network.is_in_container", new=in_container)
    mocker.patch.dict(f"{_MODULE}.os.environ", {"OXO_DOCKER_IMAGE": "true"})
    overlaps = mocker.patch(f"{_MODULE}._find_overlaps")

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.OK
    assert result.summary.endswith(", Docker network overlaps not checked")
    overlaps.assert_not_called()
    assert (
        "Overlaps with the machine's networks not checked: the doctor runs in a container and sees only "
        "the container's routes." in result.details
    )


def testCheckContainerNetwork_whenTheMachineGetsThroughOnlyByIgnoringTheCertificate_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, container_blocked={TARGET})
    mocker.patch(
        f"{_MODULE}.network.probe_from_host",
        side_effect=lambda url: network.ProbeResult(
            url=url,
            reachable=False,
            error="the certificate is not trusted",
            tls_intercepted=True,
        ),
    )

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.status == check.Status.ERROR
    assert (
        f"✗ Target {TARGET}: reachable from this machine, not from a container "
        "(the connection times out)" in result.details
    )
    assert result.fix is not None
    assert "blocks container traffic to intranet.example.com:443" in result.fix


def testCheckContainerNetwork_whenNotOnLinux_saysTheOverlapsAreNotChecked(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)
    mocker.patch(f"{_MODULE}.sys.platform", "darwin")
    overlaps = mocker.patch(f"{_MODULE}._find_overlaps")

    result = container_network_check.check_container_network(check.Context())

    assert result.summary == (
        "2 addresses reachable from containers, Docker network overlaps not checked"
    )
    assert (
        "Overlaps with the machine's networks not checked: Linux only."
        in result.details
    )
    overlaps.assert_not_called()


def testCheckContainerNetwork_whenATargetIsAnOstorlabEndpoint_probesItOnce(
    mocker: plugin.MockerFixture,
) -> None:
    probe = mocker.patch(
        f"{_MODULE}.network.probe_from_container",
        side_effect=lambda urls, **kwargs: {
            url: network.ProbeResult(url=url, reachable=True) for url in urls
        },
    )
    mocker.patch(f"{_MODULE}._find_overlaps", return_value=([], []))
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=False)
    mocker.patch(f"{_MODULE}.sys.platform", "linux")
    endpoint = "https://api.ostorlab.co/apis/graphql"

    result = container_network_check.check_container_network(
        check.Context(targets=(endpoint,))
    )

    assert probe.call_args.args[0].count(endpoint) == 1
    assert result.summary == "2 addresses reachable from containers"


def testCheckContainerNetwork_whenTwoBlockedEndpointsShareAHost_namesItOnceInTheFix(
    mocker: plugin.MockerFixture,
) -> None:
    api = "http://127.0.0.1:8765/apis/graphql"
    scanner_api = "http://127.0.0.1:8765/scanner/graphql"
    _mock_probes(mocker, container_blocked={api, scanner_api})

    result = container_network_check.check_container_network(
        check.Context(api_url=api, scanner_url=scanner_api)
    )

    assert result.fix is not None
    assert "blocks container traffic to 127.0.0.1:8765. " in result.fix


def testCheckContainerNetwork_whenTwoUnreachableTargetsShareAHost_namesItOnceInTheFix(
    mocker: plugin.MockerFixture,
) -> None:
    first = "https://intranet.example.com/a"
    second = "https://intranet.example.com/b"
    _mock_probes(
        mocker, container_blocked={first, second}, host_blocked={first, second}
    )

    result = container_network_check.check_container_network(
        check.Context(targets=(first, second))
    )

    assert result.fix is not None
    assert "Open access from this machine to intranet.example.com:443." in result.fix


def testCheckContainerNetwork_whenTestContainerCannotRunWithAMalformedTarget_reportsBoth(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)
    mocker.patch(
        f"{_MODULE}.network.probe_from_container",
        side_effect=network.ContainerProbeError("pull access denied"),
    )

    result = container_network_check.check_container_network(
        check.Context(targets=("http://[bad",))
    )

    assert result.details == ["✗ Target http://[bad: not a URL", "pull access denied"]
    assert result.fix is not None
    assert "Pass http://[bad as a URL" in result.fix


def testHostRoutes_withACompanyVxlanInterface_keepsItsRoute(
    mocker: plugin.MockerFixture,
) -> None:
    routes = (
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "vxlan0\t00000A0A\t00000000\t0001\t0\t0\t0\t0000FFFF\n"
    )
    mocker.patch(f"{_MODULE}.sys.platform", "linux")
    mocker.patch("builtins.open", mocker.mock_open(read_data=routes))

    result = container_network_check._read_host_routes()

    assert result == [ipaddress.IPv4Network("10.10.0.0/16")]


def testCheckContainerNetwork_withAnFtpTarget_saysOnlyHttpTargetsAreChecked(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)

    result = container_network_check.check_container_network(
        check.Context(targets=("ftp://files.example.com",))
    )

    assert result.status == check.Status.OK
    assert result.summary == (
        "2 addresses reachable from containers, ftp://files.example.com not checked "
        "(only http and https targets are)"
    )
    assert result.details[0] == (
        "! Target ftp://files.example.com: not checked, only http and https targets are checked"
    )


def testCheckContainerNetwork_whenOneAddressIsBlockedForContainers_saysAddressInTheSingular(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, container_blocked={TARGET})

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.summary == (
        "1 address reachable from this machine but not from containers"
    )


def testHostRoutes_withTwoRoutesToTheSameNetwork_listsItOnce(
    mocker: plugin.MockerFixture,
) -> None:
    routes = (
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "eth0\t0000A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\n"
        "wlan0\t0000A8C0\t00000000\t0001\t0\t0\t600\t00FFFFFF\n"
    )
    mocker.patch(f"{_MODULE}.sys.platform", "linux")
    mocker.patch("builtins.open", mocker.mock_open(read_data=routes))

    result = container_network_check._read_host_routes()

    assert result == [ipaddress.IPv4Network("192.168.0.0/24")]


def testCheckContainerNetwork_whenOnlyAThirdPartyServiceIsBlockedForContainers_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.ostorlab_services_check.list_container_endpoints",
        return_value={
            "Ostorlab API": "https://api.ostorlab.co:443/",
            "Agent tools and exploits (GitHub) (third party)": "https://github.com/",
        },
    )
    _mock_probes(mocker, container_blocked={"https://github.com/"})

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.WARNING
    assert "✓ Ostorlab API" in result.details
    assert any(
        detail.startswith(
            "✗ Agent tools and exploits (GitHub) (third party): reachable from this machine, not from a container"
        )
        for detail in result.details
    )
    assert "github.com:443" in (result.fix or "")


def testCheckContainerNetwork_whenAnOstorlabAndAThirdPartyServiceAreBlockedForContainers_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.ostorlab_services_check.list_container_endpoints",
        return_value={
            "Ostorlab API": "https://api.ostorlab.co:443/",
            "Agent tools and exploits (GitHub) (third party)": "https://github.com/",
        },
    )
    _mock_probes(
        mocker,
        container_blocked={"https://api.ostorlab.co:443/", "https://github.com/"},
    )

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.ERROR


def testCheckContainerNetwork_whenATargetSharesAHostWithABlockedThirdPartyService_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.ostorlab_services_check.list_container_endpoints",
        return_value={
            "Agent tools and exploits (GitHub) (third party)": "https://github.com/",
        },
    )
    target = "https://github.com/org/repo"
    _mock_probes(mocker, container_blocked={"https://github.com/", target})

    result = container_network_check.check_container_network(
        check.Context(targets=(target,))
    )

    assert result.status == check.Status.ERROR
    assert "github.com:443" in (result.fix or "")


def testCheckContainerNetwork_always_probesFromAScanNetwork(
    mocker: plugin.MockerFixture,
) -> None:
    probe = _mock_probes(mocker)

    container_network_check.check_container_network(check.Context())

    assert probe.call_args.kwargs["network"] == SCAN_NETWORK


def testCheckContainerNetwork_whenNoScanNetworkCanBeCreated_saysItTestedTheDefaultNetwork(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)
    mocker.patch(
        f"{_MODULE}.network.create_scan_network",
        side_effect=lambda: contextlib.nullcontext(None),
    )

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.OK
    assert (
        result.summary
        == "2 addresses reachable from containers, tested from Docker's default network, not a scan network"
    )
    assert (
        "Tested from Docker's default network, not a scan network: Docker could not create one (is Swarm active?)."
        in result.details
    )


def testFindOverlaps_whenTheScanNetworkSubnetCoversACompanyRoute_reportsItAsSwarm(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}._read_host_routes",
        return_value=[ipaddress.IPv4Network("10.0.1.0/24")],
    )
    mocker.patch(
        f"{_MODULE}._list_docker_subnets",
        side_effect=lambda swarm: (
            {
                SCAN_NETWORK: [ipaddress.IPv4Network("10.0.1.0/24")],
                "ingress": [ipaddress.IPv4Network("10.0.0.0/24")],
            }
            if swarm is True
            else {}
        ),
    )

    local_overlaps, swarm_overlaps = container_network_check._find_overlaps(
        SCAN_NETWORK
    )

    assert local_overlaps == []
    assert swarm_overlaps == [
        "A new scan network gets 10.0.1.0/24, which overlaps 10.0.1.0/24"
    ]


def testListDockerSubnets_withSwarmAndLocalNetworks_keepsOnlyTheAskedScope(
    mocker: plugin.MockerFixture,
) -> None:
    bridge = mock.MagicMock()
    bridge.name = "bridge"
    bridge.attrs = {"Scope": "local", "IPAM": {"Config": [{"Subnet": "172.17.0.0/16"}]}}
    ingress = mock.MagicMock()
    ingress.name = "ingress"
    ingress.attrs = {"Scope": "swarm", "IPAM": {"Config": [{"Subnet": "10.0.0.0/24"}]}}
    client = mocker.patch(f"{_MODULE}.docker.from_env").return_value
    client.networks.list.return_value = [bridge, ingress]

    swarm_subnets = container_network_check._list_docker_subnets(swarm=True)

    assert swarm_subnets == {"ingress": [ipaddress.IPv4Network("10.0.0.0/24")]}
    assert container_network_check._list_docker_subnets(swarm=False) == {
        "bridge": [ipaddress.IPv4Network("172.17.0.0/16")]
    }


def testCheckContainerNetwork_whenAScanNetworkOverlaps_givesTheSwarmPoolFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)
    overlaps = mocker.patch(
        f"{_MODULE}._find_overlaps",
        return_value=(
            [],
            ["A new scan network gets 10.0.1.0/24, which overlaps 10.0.1.0/24"],
        ),
    )

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.WARNING
    assert result.fix is not None
    assert "docker swarm init --default-addr-pool" in result.fix
    assert "daemon.json" not in result.fix
    overlaps.assert_called_once_with(SCAN_NETWORK)


def testHostRoutes_withAFullTunnelVpn_skipsItsHalfRoutes(
    mocker: plugin.MockerFixture,
) -> None:
    routes = (
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "tun0\t00000000\t0100080A\t0003\t0\t0\t0\t00000080\n"
        "tun0\t00000080\t0100080A\t0003\t0\t0\t0\t00000080\n"
        "eth0\t0000A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\n"
    )
    mocker.patch(f"{_MODULE}.sys.platform", "linux")
    mocker.patch("builtins.open", mocker.mock_open(read_data=routes))

    result = container_network_check._read_host_routes()

    assert result == [ipaddress.IPv4Network("192.168.0.0/24")]


def testFindOverlaps_whenTheMachineIsOnTheIngressRange_doesNotReportIngress(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}._read_host_routes",
        return_value=[ipaddress.IPv4Network("10.0.0.0/24")],
    )
    mocker.patch(
        f"{_MODULE}._list_docker_subnets",
        side_effect=lambda swarm: (
            {"ingress": [ipaddress.IPv4Network("10.0.0.0/24")]} if swarm is True else {}
        ),
    )

    local_overlaps, swarm_overlaps = container_network_check._find_overlaps(
        SCAN_NETWORK
    )

    assert local_overlaps == []
    assert swarm_overlaps == []


def testCheckContainerNetwork_always_leavesDockerHubToTheMachine(
    mocker: plugin.MockerFixture,
) -> None:
    probe = _mock_probes(mocker)

    container_network_check.check_container_network(check.Context())

    probed = probe.call_args.args[0]
    assert all("docker" not in url for url in probed)
    assert authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT in probed


def testCheckContainerNetwork_whenAnAddressFailsOnceThenAnswers_reportsItReachable(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker)
    api = authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT
    calls: list[list[str]] = []

    def flaky(urls: list[str], **kwargs: str | None) -> dict[str, network.ProbeResult]:
        calls.append(urls)
        first = len(calls) == 1
        return {
            url: network.ProbeResult(
                url=url,
                reachable=(url == api and first) is False,
                error=network._CURL_ERRORS[6] if url == api and first else None,
            )
            for url in urls
        }

    mocker.patch(f"{_MODULE}.network.probe_from_container", side_effect=flaky)

    result = container_network_check.check_container_network(check.Context())

    assert calls[1] == [api]
    assert result.status == check.Status.OK
    assert result.summary == "2 addresses reachable from containers"


def testCheckContainerNetwork_whenNoNameResolvesFromContainers_pointsAtTheFirewallAndTheDns(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.network.probe_from_container",
        side_effect=lambda urls, **kwargs: {
            url: network.ProbeResult(
                url=url, reachable=False, error="the name does not resolve"
            )
            for url in urls
        },
    )
    mocker.patch(
        f"{_MODULE}.network.probe_from_host",
        side_effect=lambda url: network.ProbeResult(url=url, reachable=True),
    )
    mocker.patch(f"{_MODULE}._find_overlaps", return_value=([], []))
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=False)
    mocker.patch(f"{_MODULE}.sys.platform", "linux")

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.status == check.Status.ERROR
    assert "Containers cannot resolve any name" in (result.fix or "")
    assert "a firewall rule may block their DNS traffic" in (result.fix or "")
    assert "intranet.example.com:443" in (result.fix or "")


def testCheckContainerNetwork_whenRunInAContainer_doesNotCompareWithTheMachine(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, container_blocked={TARGET})
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=True)
    host_probe = mocker.patch(f"{_MODULE}.network.probe_from_host")

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    host_probe.assert_not_called()
    assert result.status == check.Status.WARNING
    assert (
        "✗ Target https://intranet.example.com/: not reachable from a container (the connection times out)"
        in result.details
    )
    assert any(
        detail.startswith("This machine could not be compared")
        for detail in result.details
    )
    assert "Open access from the scan containers to intranet.example.com:443." in (
        result.fix or ""
    )


def testCheckContainerNetwork_whenTestContainerCannotRunAndANetworkOverlaps_stillReportsTheOverlap(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.network.probe_from_container",
        side_effect=network.ContainerProbeError("cannot pull the image"),
    )
    mocker.patch(
        f"{_MODULE}._find_overlaps",
        return_value=(
            ["Docker network office-lan (192.168.0.0/24) overlaps 192.168.0.0/24"],
            [],
        ),
    )
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=False)
    mocker.patch(f"{_MODULE}.sys.platform", "linux")

    result = container_network_check.check_container_network(check.Context())

    assert result.summary == "could not start a test container"
    assert (
        "Docker network office-lan (192.168.0.0/24) overlaps 192.168.0.0/24"
        in result.details
    )
    assert "default-address-pools" in (result.fix or "")


def testCheckContainerNetwork_withDockerHubFromThePlatformList_leavesItToTheMachine(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.ostorlab_services_check.list_container_endpoints",
        return_value={
            "Ostorlab API": "https://api.ostorlab.co:443/",
            "Docker Hub registry": "https://registry-1.docker.io:443/",
            "Docker Hub authentication": "https://auth.docker.io:443/",
            "Docker Hub downloads": "https://production.cloudflare.docker.com:443/",
        },
    )
    probe = _mock_probes(mocker)

    result = container_network_check.check_container_network(check.Context())

    assert probe.call_args_list[0].args[0] == ["https://api.ostorlab.co:443/"]
    assert result.summary == "1 address reachable from containers"


def testCheckContainerNetwork_whenRunInAContainerAndAnApiIsBlocked_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    api = authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT
    _mock_probes(mocker, container_blocked={api})
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=True)

    result = container_network_check.check_container_network(check.Context())

    assert result.status == check.Status.WARNING
    assert "Open access from the scan containers to api.ostorlab.co:443." in (
        result.fix or ""
    )


def testCheckContainerNetwork_whenOnlyOneNameDoesNotResolve_tellsToGiveDockerADnsServer(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        f"{_MODULE}.network.probe_from_container",
        side_effect=lambda urls, **kwargs: {
            url: network.ProbeResult(
                url=url,
                reachable=url != TARGET,
                error="the name does not resolve" if url == TARGET else None,
            )
            for url in urls
        },
    )
    mocker.patch(
        f"{_MODULE}.network.probe_from_host",
        side_effect=lambda url: network.ProbeResult(url=url, reachable=True),
    )
    mocker.patch(f"{_MODULE}._find_overlaps", return_value=([], []))
    mocker.patch(f"{_MODULE}.network.is_in_container", return_value=False)
    mocker.patch(f"{_MODULE}.sys.platform", "linux")

    result = container_network_check.check_container_network(
        check.Context(targets=(TARGET,))
    )

    assert result.status == check.Status.ERROR
    assert "Docker cannot resolve intranet.example.com:443 while this machine can" in (
        result.fix or ""
    )
    assert "firewall" not in (result.fix or "")


def testBuildOverlapFixes_withEachKindOfNetwork_givesEachItsOwnFix() -> None:
    fixes = container_network_check._build_overlap_fixes(
        [
            "Docker network bridge (172.17.0.0/16) overlaps 172.17.0.0/16",
            "Docker network office-lan (192.168.0.0/24) overlaps 192.168.0.0/24",
        ],
        [
            "A new scan network gets 10.0.1.0/24, which overlaps 10.0.1.0/24",
            "Swarm network my-overlay (10.0.2.0/24) overlaps 10.0.2.0/24",
        ],
    )

    assert fixes[0].startswith("Move Docker's default bridge off your network (bip")
    assert fixes[1].startswith("Remove office-lan (docker network rm)")
    assert "docker swarm leave --force removes every running service" in fixes[2]
    assert fixes[3].startswith("Remove my-overlay (docker network rm)")
    assert (
        fixes[4] == "Otherwise scans cannot reach the hosts in the overlapping range."
    )


def testBuildOverlapFixes_withOnlyASwarmOverlay_doesNotSuggestLeavingTheSwarm() -> None:
    fixes = container_network_check._build_overlap_fixes(
        [], ["Swarm network my-overlay (10.0.2.0/24) overlaps 10.0.2.0/24"]
    )

    assert all("swarm leave" not in fix for fix in fixes)
    assert fixes[0].startswith("Remove my-overlay (docker network rm)")
