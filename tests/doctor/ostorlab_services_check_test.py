"""Unit tests for the Ostorlab services doctor check."""

import pytest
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
    assert result.summary == "17 services reachable"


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
    assert result.summary == "1 Ostorlab service and 1 Docker Hub service not reachable"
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
    return probed


def testCheckOstorlabServices_whenOnlyAThirdPartyIsBlocked_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, blocked=("osv.dev",))

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.status == check.Status.WARNING
    assert (
        result.summary
        == "1 third-party service not reachable, some agents will find less"
    )
    assert (
        "✗ Vulnerable dependencies lookup (OSV) (third party) (api.osv.dev:443): refused"
        in result.details
    )


def testCheckOstorlabServices_whenOnlyThirdPartiesAreBlocked_asksForAccessFromTheDockerNetworks(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.dict(
        "os.environ", {"HTTPS_PROXY": "http://proxy.corp.example:3128"}, clear=True
    )
    _mock_probes(mocker, blocked=("osv.dev", "github.com"))

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.fix == (
        "Allow outbound traffic to github.com:443, api.osv.dev:443 from the scan containers, meaning from the "
        "Docker networks."
    )


def testCheckOstorlabServices_whenAnOstorlabServiceIsBlocked_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, blocked=("storage.googleapis.com", "osv.dev"))

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.status == check.Status.ERROR
    assert (
        result.summary
        == "1 Ostorlab service and 1 third-party service not reachable: refused"
    )
    assert result.fix is not None
    assert "Allow outbound traffic to storage.googleapis.com:443. " in result.fix
    assert (
        "Allow outbound traffic to api.osv.dev:443 from the scan containers, meaning from the Docker "
        "networks." in result.fix
    )


def testCheckOstorlabServices_always_listsTheOstorlabServicesFirst(
    mocker: plugin.MockerFixture,
) -> None:
    probed = _mock_probes(mocker)

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert len(probed) == 17
    assert result.details[0] == "✓ Ostorlab API (api.ostorlab.co:443)"
    assert result.details.index(
        "✓ Scan files storage (Google Cloud Storage) (storage.googleapis.com:443)"
    ) < result.details.index("✓ oxo updates (PyPI) (third party) (pypi.org:443)")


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

    assert (
        result.summary
        == f"5 Ostorlab services, 3 Docker Hub services and 9 third-party services not reachable: {reason}"
    )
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

    assert (
        result.summary
        == "5 Ostorlab services, 3 Docker Hub services and 9 third-party services not reachable"
    )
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


def testListContainerEndpoints_always_returnsEveryServiceWithTheConfiguredEndpoints() -> (
    None
):
    context = check.Context(scanner_url="https://scanner.internal.example/graphql")

    urls = ostorlab_services_check.list_container_endpoints(context)

    assert len(urls) == 17
    assert urls["Ostorlab scanner API"] == "https://scanner.internal.example/graphql"
    assert (
        urls["Vulnerable dependencies lookup (OSV) (third party)"]
        == "https://api.osv.dev/"
    )


def testCheckOstorlabServices_whenCloudLoggingIsBlocked_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, blocked=("logging.googleapis.com",))

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.status == check.Status.WARNING
    assert result.fix is not None and "logging.googleapis.com:443" in result.fix


def testCheckOstorlabServices_whenUpdatesAreBlocked_reportsScannerAccess(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_probes(mocker, blocked=("pypi.org", "files.pythonhosted.org"))

    result = ostorlab_services_check.check_ostorlab_services(check.Context())

    assert result.status == check.Status.WARNING
    assert "some agents" not in result.summary
    assert result.fix is not None
    assert "pypi.org:443, files.pythonhosted.org:443" in result.fix
    assert "Docker" not in result.fix


def testCheckOstorlabServices_whenDockerHubIsBlocked_namesDockerHubAndReturnsError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.dict("os.environ", {}, clear=True)
    _mock_probes(mocker, blocked=("registry-1.docker.io",))
    result = ostorlab_services_check.check_ostorlab_services(check.Context())
    assert result.status == check.Status.ERROR
    assert result.summary == "1 Docker Hub service not reachable"
    assert result.fix is not None and "Docker daemon" in result.fix


@pytest.mark.parametrize(
    "setting",
    ["ftp://user:secret@proxy:3128", "http://proxy:bad", "http://:3128", "http://[bad"],
)
def testCheckOstorlabServices_whenProxyIsInvalid_requestsCorrectionWithoutCredentials(
    mocker: plugin.MockerFixture, setting: str
) -> None:
    mocker.patch.dict("os.environ", {"HTTPS_PROXY": setting}, clear=True)
    _mock_probes(mocker, blocked=("registry-1.docker.io",))
    result = ostorlab_services_check.check_ostorlab_services(check.Context())
    assert result.fix is not None
    assert "Correct the invalid HTTPS_PROXY" in result.fix
    assert "secret" not in result.fix
    assert "on that proxy" not in result.fix
