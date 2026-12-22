"""Unit tests for the Ostorlab services doctor check."""

from pytest_mock import plugin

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
    assert result.summary == "5 endpoints reachable"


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
    assert result.summary == "2 of 5 endpoints not reachable"
    assert result.fix is not None
    assert "Allow outbound HTTPS to registry-1.docker.io:443" in result.fix
    assert "Exclude scanner.ostorlab.co:443 from HTTPS inspection" in result.fix


def testEndpoints_withCustomUrls_usesThem() -> None:
    context = check.Context(
        api_url="https://api.internal.example/graphql",
        scanner_url="https://scanner.internal.example/graphql",
    )

    urls = ostorlab_services_check.endpoints(context)

    assert urls["Ostorlab API"] == "https://api.internal.example/graphql"
    assert urls["Ostorlab scanner API"] == "https://scanner.internal.example/graphql"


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
    assert "Allow outbound HTTPS to 127.0.0.1:8443. " in result.fix
    assert result.summary == "2 of 5 endpoints not reachable"
