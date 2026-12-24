"""Unit tests for the doctor network probes."""

import json
import socket
import ssl
from unittest import mock

import httpx
import pytest
from docker import errors
from pytest_mock import plugin
from requests import exceptions as requests_exceptions

from ostorlab.doctor import network


def testProbeFromHost_whenServerAnswers_isReachable(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.doctor.network.httpx.get", return_value=mocker.MagicMock())

    result = network.probe_from_host("https://api.example.com/graphql")

    assert result.reachable is True


def testProbeFromHost_whenCertificateNotTrusted_reportsTlsInterception(
    mocker: plugin.MockerFixture,
) -> None:
    error = httpx.ConnectError("handshake failed")
    error.__cause__ = ssl.SSLCertVerificationError("CERTIFICATE_VERIFY_FAILED")
    mocker.patch("ostorlab.doctor.network.httpx.get", side_effect=error)

    result = network.probe_from_host("https://api.example.com/graphql")

    assert result.reachable is False
    assert result.tls_intercepted is True


def testProbeFromHost_whenTimeout_reportsIt(mocker: plugin.MockerFixture) -> None:
    mocker.patch(
        "ostorlab.doctor.network.httpx.get",
        side_effect=httpx.ConnectTimeout("timed out"),
    )

    result = network.probe_from_host("https://api.example.com/graphql")

    assert result.reachable is False
    assert result.error == "the connection times out"
    assert result.tls_intercepted is False


def testHostPort_withAndWithoutPort_returnsFirewallNotation() -> None:
    assert network.host_port("https://api.example.com/graphql") == "api.example.com:443"
    assert network.host_port("http://10.0.0.5:8080/") == "10.0.0.5:8080"


def _mock_container(mocker: plugin.MockerFixture, logs: bytes) -> mock.MagicMock:
    client = mock.MagicMock()
    client.containers.run.return_value.logs.return_value = logs
    mocker.patch("ostorlab.doctor.network.docker.from_env", return_value=client)
    return client


def testProbeFromContainer_parsesCurlExitCodes(mocker: plugin.MockerFixture) -> None:
    client = _mock_container(
        mocker, b"0 https://api.example.com/\n28 http://10.0.0.5/\n"
    )

    results = network.probe_from_container(
        ["https://api.example.com/", "http://10.0.0.5/"]
    )

    assert results["https://api.example.com/"].reachable is True
    assert results["http://10.0.0.5/"].reachable is False
    assert results["http://10.0.0.5/"].error == "the connection times out"
    entrypoint = client.containers.run.call_args.kwargs["entrypoint"]
    assert entrypoint[-2:] == ["https://api.example.com/", "http://10.0.0.5/"]


def testProbeFromContainer_whenDockerFails_raisesContainerProbeError(
    mocker: plugin.MockerFixture,
) -> None:
    client = mocker.MagicMock()
    client.containers.run.side_effect = errors.ImageNotFound("no image")
    mocker.patch("ostorlab.doctor.network.docker.from_env", return_value=client)

    with pytest.raises(network.ContainerProbeError):
        network.probe_from_container(["https://api.example.com/"])


def testProbeFromContainer_whenAUrlHasNoResult_raisesWithTheOutput(
    mocker: plugin.MockerFixture,
) -> None:
    client = _mock_container(mocker, b"sh: curl: not found\n")

    with pytest.raises(network.ContainerProbeError, match="curl: not found"):
        network.probe_from_container(["https://api.example.com/"])

    client.containers.run.return_value.remove.assert_called_once_with(force=True)


def testProbeFromHost_whenTheProxySchemeIsNotSupported_returnsUnreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("https_proxy", "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "ftp://proxy.example.com:3128")

    result = network.probe_from_host("https://api.example.com/graphql")

    assert result.reachable is False
    assert result.error is not None and "Unknown scheme for proxy URL" in result.error


def testProbeTcp_whenThePortListens_returnsReachable() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]

        result = network.probe_tcp("127.0.0.1", port)

    assert result.reachable is True


def testProbeTcp_whenNothingListens_returnsTheError() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]

    result = network.probe_tcp("127.0.0.1", port)

    assert result.reachable is False
    assert result.error is not None


def testProbeFromHost_whenServerAnswers_returnsTheStatusCode(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.network.httpx.get",
        return_value=httpx.Response(status_code=403),
    )

    result = network.probe_from_host("https://ai.example.com/")

    assert result.reachable is True
    assert result.status_code == 403


def testProbeFromContainer_whenTheContainerNeverEnds_raisesAndRemovesIt(
    mocker: plugin.MockerFixture,
) -> None:
    client = _mock_container(mocker, b"")
    container = client.containers.run.return_value
    container.wait.side_effect = requests_exceptions.ReadTimeout("read timed out")

    with pytest.raises(network.ContainerProbeError, match="the connection times out"):
        network.probe_from_container(["https://api.example.com/", "http://10.0.0.5/"])

    assert container.wait.call_args.kwargs["timeout"] == 2 * 20 + 30
    container.remove.assert_called_once_with(force=True)


def testProbeFromContainer_withoutUrls_runsNoContainer(
    mocker: plugin.MockerFixture,
) -> None:
    from_env = mocker.patch("ostorlab.doctor.network.docker.from_env")

    results = network.probe_from_container([])

    assert results == {}
    from_env.assert_not_called()


def testProbeFromContainer_withAnUnknownCurlCode_showsIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_container(mocker, b"52 https://api.example.com/\n")

    results = network.probe_from_container(["https://api.example.com/"])

    assert results["https://api.example.com/"].error == "curl exits with code 52"


def testProbeFromHost_whenTheConnectionIsRefused_returnsTheErrorWithoutInterception(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.network.httpx.get",
        side_effect=httpx.ConnectError("connection refused"),
    )

    result = network.probe_from_host("https://api.example.com/graphql")

    assert result.reachable is False
    assert result.error == "the connection is refused"
    assert result.tls_intercepted is False


@pytest.mark.parametrize(
    "error,plain",
    [
        ("[Errno 111] Connection refused", "the connection is refused"),
        ("[Errno 113] No route to host", "no route to the host"),
        ("[Errno -2] Name or service not known", "the name does not resolve"),
        ("No route to host", "no route to the host"),
        ("the connection times out", "the connection times out"),
    ],
)
def testPlainError_always_givesPlainWords(error: str, plain: str) -> None:
    result = network.format_plain_error(error)

    assert result == plain


@pytest.mark.parametrize(
    "error,plain",
    [
        (
            json.JSONDecodeError("Expecting value", "<html>", 0),
            "the answer is not valid JSON",
        ),
        (
            httpx.ConnectError("[Errno 111] Connection refused"),
            "the connection is refused",
        ),
        (httpx.ConnectTimeout("timed out"), "the connection times out"),
        (httpx.ReadTimeout("timed out"), "the connection times out"),
        (
            requests_exceptions.ConnectionError(
                "HTTPConnectionPool(host='x', port=80): Max retries exceeded with url: / (Caused by "
                "NewConnectionError('<urllib3.connection.HTTPConnection object>: Failed to establish a new "
                "connection: [Errno 113] No route to host'))"
            ),
            "no route to the host",
        ),
        (
            ConnectionRefusedError(111, "Connection refused"),
            "the connection is refused",
        ),
        (httpx.ConnectError(""), "could not connect"),
        (ValueError("Unknown scheme for proxy URL"), "Unknown scheme for proxy URL"),
        (KeyError(), "KeyError"),
    ],
)
def testDescribe_always_givesPlainWords(error: BaseException, plain: str) -> None:
    result = network.describe(error)

    assert result == plain


def testCreateScanNetwork_whenSwarmIsActive_createsAnAttachableOverlayAndRemovesIt(
    mocker: plugin.MockerFixture,
) -> None:
    client = mock.MagicMock()
    mocker.patch("ostorlab.doctor.network.docker.from_env", return_value=client)

    with network.create_scan_network() as name:
        created = client.networks.create.call_args

    assert name is not None and name.startswith("ostorlab_doctor_")
    assert created.kwargs["name"] == name
    assert created.kwargs["driver"] == "overlay"
    assert created.kwargs["attachable"] is True
    client.networks.get.assert_called_once_with(name)
    client.networks.get.return_value.remove.assert_called_once()


def testCreateScanNetwork_whenSwarmIsNotActive_yieldsNone(
    mocker: plugin.MockerFixture,
) -> None:
    client = mock.MagicMock()
    client.networks.create.side_effect = errors.APIError(
        "This node is not a swarm manager."
    )
    mocker.patch("ostorlab.doctor.network.docker.from_env", return_value=client)

    with network.create_scan_network() as name:
        pass

    assert name is None
    client.networks.get.assert_not_called()


def testIsInContainer_inTheOxoImage_returnsTrue(mocker: plugin.MockerFixture) -> None:
    mocker.patch.dict("os.environ", {"OXO_DOCKER_IMAGE": "true"})
    mocker.patch("os.path.exists", return_value=False)

    in_container = network.is_in_container()

    assert in_container is True


def testIsInContainer_inAnotherDockerImage_returnsTrue(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.dict("os.environ", {"OXO_DOCKER_IMAGE": ""})
    mocker.patch("os.path.exists", side_effect=lambda path: path == "/.dockerenv")

    in_container = network.is_in_container()

    assert in_container is True


def testIsInContainer_onTheMachine_returnsFalse(mocker: plugin.MockerFixture) -> None:
    mocker.patch.dict("os.environ", {"OXO_DOCKER_IMAGE": ""})
    mocker.patch("os.path.exists", return_value=False)

    in_container = network.is_in_container()

    assert in_container is False
