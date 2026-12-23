"""Unit tests for the Ostorlab services doctor check."""

from typing import Any

import httpx
import pytest
from pytest_mock import plugin

from ostorlab.apis.runners import runner as api_runner
from ostorlab.doctor import check
from ostorlab.doctor import network
from ostorlab.doctor import ostorlab_services_check


def testCheckOstorlabServices_whenAllReachable_returnsOk(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_from_host",
        side_effect=lambda url: network.ProbeResult(url=url, reachable=True),
    )

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.status == check.Status.OK
    assert result.summary == "5 services reachable"


def testCheckOstorlabServices_whenOneBlockedAndOneIntercepted_listsBothFixes(
    mocker: plugin.MockerFixture,
) -> None:
    def probe(url: str) -> network.ProbeResult:
        if "registry-1" in url:
            return network.ProbeResult(
                url=url, reachable=False, error="the connection times out"
            )
        if "scanner" in url:
            return network.ProbeResult(
                url=url, reachable=False, error="not trusted", tls_intercepted=True
            )
        return network.ProbeResult(url=url, reachable=True)

    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_from_host",
        side_effect=probe,
    )

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.status == check.Status.ERROR
    assert result.summary == "2 Ostorlab services not reachable"
    assert result.fix is not None
    assert "Allow outbound traffic to registry-1.docker.io:443" in result.fix
    assert "Exclude scanner.ostorlab.co:443 from HTTPS inspection" in result.fix


def testEndpoints_withCustomUrls_usesThem() -> None:
    context = check.Context(
        api_url="https://api.internal.example/graphql",
        scanner_url="https://scanner.internal.example/graphql",
    )

    urls = ostorlab_services_check.endpoints(context)

    assert urls["Ostorlab API"] == "https://api.internal.example/graphql"
    assert urls["Ostorlab scanner API"] == "https://scanner.internal.example/graphql"


_RUNNER = "ostorlab.doctor.ostorlab_services_check.authenticated_runner.AuthenticatedAPIRunner"
_SCANNER = check.Context(api_key="key", scanner_id="scanner-uuid")
_PLATFORM_HOSTS = [
    {
        "host": "api.ostorlab.co",
        "port": 443,
        "scheme": "https",
        "owner": "OSTORLAB",
        "purpose": "Ostorlab API",
    },
    {
        "host": "bus.example.com",
        "port": 30222,
        "scheme": "tcp",
        "owner": "OSTORLAB",
        "purpose": "Stop scan bus",
    },
    {
        "host": "api.osv.dev",
        "port": 443,
        "scheme": "https",
        "owner": "THIRD_PARTY",
        "purpose": "OSV vulnerability data",
    },
]


def _mock_platform(mocker: plugin.MockerFixture, response: Any) -> None:
    runner = mocker.patch(_RUNNER)
    if isinstance(response, Exception):
        runner.return_value.execute.side_effect = response
    else:
        runner.return_value.execute.return_value = {
            "data": {"scanners": {"scanners": [{"config": {"doctorHosts": response}}]}}
        }


def _mock_probes(
    mocker: plugin.MockerFixture, blocked: tuple[str, ...] = ()
) -> list[str]:
    probed: list[str] = []

    def probe(url: str) -> network.ProbeResult:
        probed.append(url)
        if any(host in url for host in blocked):
            return network.ProbeResult(url=url, reachable=False, error="refused")
        return network.ProbeResult(url=url, reachable=True)

    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_from_host",
        side_effect=probe,
    )
    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_tcp",
        side_effect=lambda host, port: probe(f"tcp://{host}:{port}"),
    )
    return probed


def testCheckOstorlabServices_withThePlatformList_probesEveryHostWithItsProtocol(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, _PLATFORM_HOSTS)
    probed = _mock_probes(mocker)

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.status == check.Status.OK
    assert "tcp://bus.example.com:30222" in probed
    assert "https://api.osv.dev:443/" in probed
    # The scanner endpoint and Docker Hub are always tested, even when the platform list misses them.
    assert "https://registry-1.docker.io/v2/" in probed
    assert "✓ OSV vulnerability data (third party) (api.osv.dev:443)" in result.details


def testCheckOstorlabServices_whenOnlyAThirdPartyIsBlocked_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, _PLATFORM_HOSTS)
    _mock_probes(mocker, blocked=("osv.dev",))

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.status == check.Status.WARNING
    assert (
        result.summary
        == "1 third-party service not reachable, some agents will find less"
    )


def testCheckOstorlabServices_whenAnOstorlabServiceIsBlocked_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, _PLATFORM_HOSTS)
    _mock_probes(mocker, blocked=("bus.example.com", "osv.dev"))

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.status == check.Status.ERROR
    assert (
        result.summary
        == "1 Ostorlab service and 1 third-party service not reachable: refused"
    )
    assert result.fix is not None
    assert "bus.example.com:30222, api.osv.dev:443" in result.fix


def testCheckOstorlabServices_whenThePlatformDoesNotKnowTheField_usesTheBuiltInList(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(
        mocker,
        api_runner.ResponseError(
            'Cannot query field "doctorHosts" on type "ScannerConfigType".'
        ),
    )
    probed = _mock_probes(mocker)

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.summary == "5 services reachable"
    assert len(probed) == 5


def testCheckOstorlabServices_whenThePlatformIsUnreachable_usesTheBuiltInList(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, httpx.ConnectError("down"))
    _mock_probes(mocker, blocked=("api.ostorlab.co",))

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.status == check.Status.ERROR
    assert result.summary == "1 Ostorlab service not reachable"


def testCheckOstorlabServices_withAHostInAnUnknownShape_skipsIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, [*_PLATFORM_HOSTS, {"host": "x", "owner": "SOMEONE"}])
    probed = _mock_probes(mocker)

    ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert all("://x" not in url for url in probed)


_AI_GATEWAY = {
    "host": "ai.example.com",
    "port": 443,
    "scheme": "https",
    "owner": "OSTORLAB",
    "purpose": "AI gateway",
    "ipAllowlist": True,
}


def _mock_status_codes(
    mocker: plugin.MockerFixture, status_codes: dict[str, int]
) -> None:
    def probe(url: str) -> network.ProbeResult:
        status_code = next(
            (code for host, code in status_codes.items() if host in url), 200
        )
        return network.ProbeResult(url=url, reachable=True, status_code=status_code)

    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_from_host",
        side_effect=probe,
    )
    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_tcp",
        side_effect=lambda host, port: network.ProbeResult(
            url=f"tcp://{host}:{port}", reachable=True
        ),
    )


def testCheckOstorlabServices_whenAnAllowlistedHostAnswers403_returnsErrorWithTheAllowlistFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, [*_PLATFORM_HOSTS, _AI_GATEWAY])
    _mock_status_codes(mocker, {"ai.example.com": 403})

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.status == check.Status.ERROR
    assert (
        "✗ AI gateway (ai.example.com:443): this machine's public IP is not allowed"
        in result.details
    )
    assert result.fix == "Ask Ostorlab support to allow this machine's public IP."


def testCheckOstorlabServices_whenAHostWithoutAllowlistAnswers403_isReachable(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, [*_PLATFORM_HOSTS, {**_AI_GATEWAY, "ipAllowlist": False}])
    _mock_status_codes(mocker, {"ai.example.com": 403, "docker.io": 403})

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.status == check.Status.OK


def testCheckOstorlabServices_whenThePlatformDoesNotKnowIpAllowlist_asksAgainWithoutIt(
    mocker: plugin.MockerFixture,
) -> None:
    runner = mocker.patch(_RUNNER)
    runner.return_value.execute.side_effect = [
        api_runner.ResponseError(
            'Response errors: Cannot query field "ipAllowlist" on type "DoctorHostType".'
        ),
        {
            "data": {
                "scanners": {"scanners": [{"config": {"doctorHosts": _PLATFORM_HOSTS}}]}
            }
        },
    ]
    probed = _mock_probes(mocker)

    ostorlab_services_check.check_ostorlab_services(_SCANNER)

    retry = runner.return_value.execute.call_args_list[1].args[0]
    assert retry.query is not None and "ipAllowlist" not in retry.query
    assert "tcp://bus.example.com:30222" in probed


def testCheckOstorlabServices_whenTwoBlockedEndpointsShareAHost_namesItOnceInTheFix(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_from_host",
        side_effect=lambda url: network.ProbeResult(
            url=url, reachable="127.0.0.1" not in url, error="the connection is refused"
        ),
    )
    context = check.Context(
        api_url="https://127.0.0.1:8443/apis/graphql",
        scanner_url="https://127.0.0.1:8443/scanner/graphql",
    )

    result = ostorlab_services_check.check_ostorlab_services(context)

    assert result.fix is not None
    assert "Allow outbound traffic to 127.0.0.1:8443. " in result.fix
    assert (
        result.summary == "2 Ostorlab services not reachable: the connection is refused"
    )


@pytest.mark.parametrize(
    "answer",
    [
        httpx.InvalidURL("Invalid port: 'notaport'"),
        AttributeError("'list' object has no attribute 'get'"),
        {"data": ["blocked"]},
        {"data": {"scanners": {"scanners": "blocked"}}},
    ],
)
def testCheckOstorlabServices_whenThePlatformAnswerIsMangled_usesTheBuiltInList(
    mocker: plugin.MockerFixture, answer: Any
) -> None:
    runner = mocker.patch(_RUNNER)
    if isinstance(answer, Exception):
        runner.return_value.execute.side_effect = answer
    else:
        runner.return_value.execute.return_value = answer
    probed = _mock_probes(mocker)

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.summary == "5 services reachable"
    assert len(probed) == 5


def testCheckOstorlabServices_whenTheTokenFileIsCorrupt_usesTheBuiltInList(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.configuration_manager.ConfigurationManager",
        side_effect=ValueError("Expecting value: line 1 column 1 (char 0)"),
    )
    probed = _mock_probes(mocker)

    result = ostorlab_services_check.check_ostorlab_services(
        check.Context(scanner_id="scanner-uuid")
    )

    assert result.summary == "5 services reachable"
    assert len(probed) == 5


@pytest.mark.parametrize(
    "host",
    [
        {
            "host": "big.example.com",
            "port": 70000,
            "scheme": "https",
            "owner": "OSTORLAB",
        },
        {"host": "ftp.example.com", "port": 21, "scheme": "ftp", "owner": "OSTORLAB"},
    ],
)
def testCheckOstorlabServices_withAHostOfAnUnsupportedPortOrScheme_skipsIt(
    mocker: plugin.MockerFixture, host: dict[str, Any]
) -> None:
    _mock_platform(mocker, [*_PLATFORM_HOSTS, host])
    probed = _mock_probes(mocker)

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert all(str(host["host"]) not in url for url in probed)
    assert result.status == check.Status.OK


def testCheckOstorlabServices_whenThePlatformListsAHostTwice_probesAndShowsItOnce(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, [_PLATFORM_HOSTS[0], _PLATFORM_HOSTS[0]])
    probed = _mock_probes(mocker)

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert len([url for url in probed if "api.ostorlab.co" in url]) == 1
    assert len([line for line in result.details if "Ostorlab API (" in line]) == 1
    assert result.summary == "5 services reachable"


def testCheckOstorlabServices_whenEveryServiceFailsForOneReason_saysItOnce(
    mocker: plugin.MockerFixture,
) -> None:
    reason = "the certificate is not trusted, HTTPS is likely inspected by a proxy"
    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_from_host",
        side_effect=lambda url: network.ProbeResult(
            url=url, reachable=False, error=reason, tls_intercepted=True
        ),
    )

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.summary == f"5 Ostorlab services not reachable: {reason}"
    assert result.details[0] == "✗ Ostorlab API (api.ostorlab.co:443)"
    assert all(reason not in line for line in result.details)


def testCheckOstorlabServices_whenServicesFailForDifferentReasons_givesEachReason(
    mocker: plugin.MockerFixture,
) -> None:
    def probe(url: str) -> network.ProbeResult:
        if "docker" in url:
            return network.ProbeResult(
                url=url, reachable=False, error="the connection times out"
            )
        return network.ProbeResult(
            url=url, reachable=False, error="the connection is refused"
        )

    mocker.patch(
        "ostorlab.doctor.ostorlab_services_check.network.probe_from_host",
        side_effect=probe,
    )

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.summary == "5 Ostorlab services not reachable"
    assert (
        "✗ Ostorlab API (api.ostorlab.co:443): the connection is refused"
        in result.details
    )


def testCheckOstorlabServices_whenAProxyIsSet_namesItWithoutItsCredentials(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.dict(
        "os.environ",
        {"HTTPS_PROXY": "http://alice:s3cret@proxy.corp.example:3128"},
        clear=True,
    )
    _mock_probes(mocker, blocked=("registry-1.docker.io",))

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.fix is not None
    assert (
        "The scanner uses the proxy proxy.corp.example:3128: allow these addresses on that proxy, and "
        "configure the same proxy for the Docker daemon." in result.fix
    )
    assert "Behind a proxy" not in result.fix
    assert "alice" not in result.fix and "s3cret" not in result.fix


def testCheckOstorlabServices_whenNoProxyIsSet_asksToSetOne(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.dict("os.environ", {}, clear=True)
    _mock_probes(mocker, blocked=("registry-1.docker.io",))

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.fix is not None
    assert (
        "Behind a proxy, set HTTPS_PROXY for the scanner and configure the same proxy for the Docker daemon."
        in result.fix
    )


def testCheckOstorlabServices_whenTwoAllowlistedHostsRefuseTheIp_saysTheReasonOnce(
    mocker: plugin.MockerFixture,
) -> None:
    gateways = [
        {**_AI_GATEWAY, "host": "ai.example.com", "purpose": "AI gateway"},
        {**_AI_GATEWAY, "host": "ai2.example.com", "purpose": "AI gateway 2"},
    ]
    _mock_platform(mocker, gateways)
    _mock_status_codes(mocker, {"ai.example.com": 403, "ai2.example.com": 403})

    result = ostorlab_services_check.check_ostorlab_services(_SCANNER)

    assert result.summary == (
        "2 Ostorlab services not reachable: this machine's public IP is not allowed"
    )


def testContainerEndpoints_withThePlatformList_returnsTheHttpHostsAndTheConfiguredEndpoints(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(mocker, _PLATFORM_HOSTS)

    urls = ostorlab_services_check.container_endpoints(_SCANNER)

    assert urls["Ostorlab API"] == "https://api.ostorlab.co:443/"
    assert urls["OSV vulnerability data (third party)"] == "https://api.osv.dev:443/"
    assert "Ostorlab scanner API" in urls
    assert "Docker Hub downloads" in urls
    assert all(url.startswith("tcp://") is False for url in urls.values())


def testContainerEndpoints_whenTwoHostsShareAPurpose_keepsBoth(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_platform(
        mocker,
        [
            {
                "host": "gw1.example.com",
                "port": 443,
                "scheme": "https",
                "owner": "OSTORLAB",
                "purpose": "AI gateway",
            },
            {
                "host": "gw2.example.com",
                "port": 443,
                "scheme": "https",
                "owner": "OSTORLAB",
                "purpose": "AI gateway",
            },
        ],
    )

    urls = ostorlab_services_check.container_endpoints(_SCANNER)

    assert urls["AI gateway"] == "https://gw1.example.com:443/"
    assert urls["AI gateway (gw2.example.com:443)"] == "https://gw2.example.com:443/"
