"""Unit tests for the reachability task checks."""

import datetime
import http.server
import pathlib
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from typing import Any
from urllib import request as urllib_request

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509 import oid
from pytest_mock import plugin

from ostorlab.scanner import reachability_task


@pytest.fixture(autouse=True)
def _no_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the proxy variables of the host running the tests out of every check."""
    for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    # On macOS and Windows urllib falls back to the system proxy settings without these variables;
    # their proxy_bypass already uses the environment whenever it holds a proxy.
    monkeypatch.setattr(
        urllib_request, "getproxies", urllib_request.getproxies_environment
    )


def _mock_network(
    mocker: plugin.MockerFixture,
    closed: tuple[tuple[str, int], ...] = (),
    status_code: int = 200,
) -> None:
    def _resolve(host: str, *args: Any, **kwargs: Any) -> list[Any]:
        address = host if host == "10.0.0.1" else "93.184.215.14"
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)),
        ]

    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        side_effect=_resolve,
    )

    def _connect(address: tuple[str, int], timeout: float) -> Any:
        if address in closed:
            raise ConnectionRefusedError("Connection refused")
        return mocker.MagicMock()

    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection",
        side_effect=_connect,
    )
    client = _mock_client(mocker)
    client.stream.return_value.__enter__.return_value = httpx.Response(
        status_code=status_code
    )
    client.get.side_effect = AssertionError("The response body must not be buffered.")


def _mock_client(mocker: plugin.MockerFixture) -> Any:
    client_class = mocker.patch("ostorlab.scanner.reachability_task.httpx.Client")
    client = client_class.return_value
    client.__enter__.return_value = client
    return client


def testCheckTarget_whenUrl_checksDnsUrlPortAndHttp(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)

    result = reachability_task.check_target("https://example.com:8443/login")

    assert result["target"] == "https://example.com:8443/login"
    assert [check["check"] for check in result["checks"]] == ["dns", "tcp", "http"]
    assert result["checks"][0]["addresses"] == ["93.184.215.14"]
    assert result["checks"][1]["port"] == 8443
    assert result["checks"][2]["status_code"] == 200
    assert all(check["ok"] is True for check in result["checks"])


def testCheckTarget_whenBareHost_checksPorts80And443WithHttpOnOpenPorts(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker, closed=(("10.0.0.1", 80),))

    result = reachability_task.check_target("10.0.0.1")

    checks = result["checks"]
    assert [(check["check"], check.get("port")) for check in checks] == [
        ("dns", None),
        ("tcp", 80),
        ("tcp", 443),
        ("http", None),
    ]
    assert checks[1]["ok"] is False
    assert "Connection refused" in str(checks[1]["error"])
    assert checks[3]["url"] == "https://10.0.0.1"


def testCheckTarget_whenDnsFails_failsEveryCheckOfTheUrlWithoutARequest(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    client = _mock_client(mocker)
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        side_effect=socket.gaierror("Name or service not known"),
    )

    result = reachability_task.check_target("https://unknown.invalid")

    assert [
        (check["check"], check["ok"], check["error"]) for check in result["checks"]
    ] == [
        ("dns", False, "gaierror: Name or service not known"),
        ("tcp", False, "gaierror: Name or service not known"),
        ("http", False, "gaierror: Name or service not known"),
    ]
    client.stream.assert_not_called()


def testCheckTarget_whenThePortOfTheUrlIsClosed_failsTheHttpCheckWithoutARequest(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker, closed=(("93.184.215.14", 8443),))
    client = _mock_client(mocker)

    result = reachability_task.check_target("https://example.com:8443/login")

    assert [
        (check["check"], check["ok"], check["error"]) for check in result["checks"]
    ] == [
        ("dns", True, None),
        ("tcp", False, "ConnectionRefusedError: Connection refused"),
        ("http", False, "ConnectionRefusedError: Connection refused"),
    ]
    assert result["checks"][2]["url"] == "https://example.com:8443/login"
    client.stream.assert_not_called()


def testRunReachability_whenPlatformReachable_succeedsEvenIfTargetsFail(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker, closed=(("10.0.0.1", 80), ("10.0.0.1", 443)))

    result = reachability_task.run_reachability(
        platform_endpoints={"scanning_engine_api": "https://scanner.example.com"},
        targets=["10.0.0.1"],
    )

    assert result["platform"][0]["name"] == "scanning_engine_api"
    assert result["targets"][0]["checks"][1]["ok"] is False
    assert result["targets"][0]["checks"][2]["ok"] is False
    assert reachability_task.is_successful(result) is True


def testRunReachability_whenPlatformAnswersServerError_isNotSuccessful(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker, status_code=502)

    result = reachability_task.run_reachability(
        platform_endpoints={"scanning_engine_api": "https://scanner.example.com"},
        targets=[],
    )

    http_check = result["platform"][0]["checks"][2]
    assert http_check["status_code"] == 502
    assert http_check["ok"] is False
    assert reachability_task.is_successful(result) is False


def testRunReachability_whenProxyAnswersProxyAuthenticationRequired_isNotSuccessful(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker, status_code=407)

    result = reachability_task.run_reachability(
        platform_endpoints={"scanning_engine_api": "http://scanner.example.com"},
        targets=[],
    )

    http_check = result["platform"][0]["checks"][2]
    assert http_check["status_code"] == 407
    assert http_check["ok"] is False
    assert reachability_task.is_successful(result) is False


def testCheckTarget_whenUrlIsInvalidForHttpx_reportsAFailedHttpCheck(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    _mock_client(mocker).stream.side_effect = httpx.InvalidURL(
        "Invalid non-printable ASCII character in URL"
    )

    result = reachability_task.check_target("https://example.com/\x7f")

    http_check = result["checks"][2]
    assert http_check["check"] == "http"
    assert http_check["ok"] is False
    assert str(http_check["error"]).startswith("InvalidURL: ")


def testCheckTarget_whenUrlCannotBeParsed_reportsAFailedCheck() -> None:
    result = reachability_task.check_target("http://[::1")

    assert result["target"] == "http://[::1"
    assert result["checks"][0]["ok"] is False
    assert "Invalid IPv6 URL" in str(result["checks"][0]["error"])


def testCheckTarget_whenHttpAnswerIsSlow_failsTheCheckAtTheDeadline(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    mocker.patch.object(
        reachability_task, "CHECK_TIMEOUT", datetime.timedelta(seconds=0.2)
    )
    release = threading.Event()

    def _slow_answer() -> httpx.Response:
        release.wait(timeout=5)
        return httpx.Response(status_code=200)

    client = _mock_client(mocker)
    client.stream.return_value.__enter__.side_effect = _slow_answer

    result = reachability_task.check_target("https://example.com")
    release.set()

    http_check = result["checks"][2]
    assert http_check["ok"] is False
    assert str(http_check["error"]).startswith("TimeoutError: ")
    assert http_check["duration_seconds"] < 2
    client.__exit__.assert_called_once()


def testRunReachability_whenTargetHostCannotBeEncoded_failsItsChecksAndKeepsTheOthers(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        side_effect=UnicodeError("label empty or too long"),
    )
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection",
        side_effect=UnicodeError("label empty or too long"),
    )

    result = reachability_task.run_reachability(
        platform_endpoints={"api": "https://api.example.com"},
        targets=["example..com", "https://example..com"],
    )

    assert len(result["platform"]) == 1
    assert [target["target"] for target in result["targets"]] == [
        "example..com",
        "https://example..com",
    ]
    for target in result["targets"]:
        dns_and_tcp = [c for c in target["checks"] if c["check"] in ("dns", "tcp")]
        assert len(dns_and_tcp) > 0
        assert all(check["ok"] is False for check in dns_and_tcp)
        assert all(
            str(check["error"]).startswith("UnicodeError: ") for check in dns_and_tcp
        )


def testCheckTarget_whenHostLabelIsEmpty_reportsFailedChecksWithoutRaising() -> None:
    result = reachability_task.check_target("example..com")

    assert result["checks"][0]["check"] == "dns"
    assert all(check["ok"] is False for check in result["checks"])


def testCheckTarget_whenHttpRequestRaisesAnUnexpectedError_reportsThatError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    _mock_client(mocker).stream.side_effect = UnicodeError("label empty or too long")

    result = reachability_task.check_target("https://example.com")

    http_check = result["checks"][2]
    assert http_check["ok"] is False
    assert http_check["error"] == "UnicodeError: label empty or too long"


def testCheckTarget_whenDnsAnswerIsSlow_failsTheCheckAtTheDeadline(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    mocker.patch.object(
        reachability_task, "CHECK_TIMEOUT", datetime.timedelta(seconds=0.2)
    )
    release = threading.Event()

    def _slow_resolve(*args: Any, **kwargs: Any) -> list[Any]:
        release.wait(timeout=5)
        return []

    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        side_effect=_slow_resolve,
    )

    result = reachability_task.check_target("https://example.com")
    release.set()

    dns_check = result["checks"][0]
    assert dns_check["ok"] is False
    assert str(dns_check["error"]).startswith("TimeoutError: ")
    assert dns_check["duration_seconds"] < 2


@pytest.mark.parametrize("target", ["", "   "])
def testCheckTarget_whenTargetIsEmpty_failsWithoutProbing(
    mocker: plugin.MockerFixture, target: str
) -> None:
    _mock_network(mocker)
    getaddrinfo = mocker.patch("ostorlab.scanner.reachability_task.socket.getaddrinfo")

    result = reachability_task.check_target(target)

    getaddrinfo.assert_not_called()
    assert result["target"] == ""
    assert len(result["checks"]) == 1
    assert result["checks"][0]["ok"] is False
    assert result["checks"][0]["error"] == "ValueError: Empty target."


def testCheckTarget_whenDnsResolves_connectsToTheResolvedAddressWithoutResolvingAgain(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    getaddrinfo = mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 0))
        ],
    )
    create_connection = mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection"
    )

    result = reachability_task.check_target("https://example.com:8443")

    assert result["checks"][1]["ok"] is True
    getaddrinfo.assert_called_once()
    create_connection.assert_called_once_with(
        ("93.184.215.14", 8443), timeout=mocker.ANY
    )


def testCheckTarget_whenDnsFails_skipsTheTcpProbesAndFailsThemWithTheDnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        side_effect=socket.gaierror("Name or service not known"),
    )
    create_connection = mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection"
    )

    result = reachability_task.check_target("unknown.invalid")

    create_connection.assert_not_called()
    checks = result["checks"]
    assert [(check["check"], check.get("port")) for check in checks] == [
        ("dns", None),
        ("tcp", 80),
        ("tcp", 443),
    ]
    assert all(check["ok"] is False for check in checks)
    assert checks[1]["error"] == checks[0]["error"]


def testRunReachability_whenPlatformUrlSchemeIsUnsupported_isNotSuccessful(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)

    result = reachability_task.run_reachability(
        platform_endpoints={"scanning_engine_api": "htps://scanner.example.com"},
        targets=[],
    )

    http_check = result["platform"][0]["checks"][-1]
    assert http_check["check"] == "http"
    assert http_check["ok"] is False
    assert http_check["error"] == "ValueError: Unsupported scheme 'htps'."
    assert reachability_task.is_successful(result) is False


def testRunReachability_whenSeveralTargets_checksThemConcurrentlyAndKeepsTheirOrder(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    targets = [f"https://{index}.example.com" for index in range(5)]
    all_started = threading.Barrier(len(targets))

    def _resolve_once_all_started(*args: Any, **kwargs: Any) -> list[Any]:
        try:
            all_started.wait(timeout=2)
        except threading.BrokenBarrierError as e:
            raise OSError("The other targets were not checked meanwhile.") from e
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 0))]

    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        side_effect=_resolve_once_all_started,
    )

    result = reachability_task.run_reachability(platform_endpoints={}, targets=targets)

    assert [target["target"] for target in result["targets"]] == targets
    assert all(target["checks"][0]["ok"] is True for target in result["targets"])


def testRunReachability_whenTheTaskDeadlinePasses_reportsUncheckedOnesAsFailed(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        reachability_task, "TASK_TIMEOUT", datetime.timedelta(seconds=1)
    )
    release = threading.Event()

    def _check_target(target: str) -> dict[str, Any]:
        if "slow" in target:
            release.wait(timeout=8)
        return {"target": target, "checks": [{"check": "dns", "ok": True}]}

    def _check_endpoint(name: str, url: str) -> dict[str, Any]:
        release.wait(timeout=8)
        return {"name": name, "url": url, "checks": []}

    mocker.patch.object(reachability_task, "check_target", side_effect=_check_target)
    mocker.patch.object(
        reachability_task, "check_endpoint", side_effect=_check_endpoint
    )
    started = time.monotonic()

    result = reachability_task.run_reachability(
        platform_endpoints={"api": "https://slow-api.example.com"},
        targets=[" slow.example.com ", "https://fast.example.com"],
    )
    duration = time.monotonic() - started
    release.set()

    assert duration < 5
    assert result["platform"][0]["name"] == "api"
    assert result["platform"][0]["url"] == "https://slow-api.example.com"
    assert result["platform"][0]["checks"][0]["ok"] is False
    assert reachability_task.is_successful(result) is False
    slow, fast = result["targets"]
    assert slow["target"] == "slow.example.com"
    assert len(slow["checks"]) == 1
    assert slow["checks"][0]["ok"] is False
    assert slow["checks"][0]["error"] == (
        "TimeoutError: Not checked within the 1 seconds allowed for the task."
    )
    assert slow["checks"][0]["duration_seconds"] >= 0.9
    assert fast["checks"] == [{"check": "dns", "ok": True}]


def testRunReachability_whenTheScannerStops_returnsWhatIsCheckedAndTellsTheRest(
    mocker: plugin.MockerFixture,
) -> None:
    release = threading.Event()
    stopped = threading.Event()

    def _check_target(target: str) -> dict[str, Any]:
        if "slow" in target:
            stopped.set()
            release.wait(timeout=8)
        return {"target": target, "checks": [{"check": "dns", "ok": True}]}

    mocker.patch.object(reachability_task, "MAX_CONCURRENT_CHECKS", 1)
    mocker.patch.object(reachability_task, "check_target", side_effect=_check_target)
    started = time.monotonic()

    result = reachability_task.run_reachability(
        platform_endpoints={},
        targets=["fast.example.com", "slow.example.com", "queued.example.com"],
        stopped=stopped,
    )
    duration = time.monotonic() - started
    release.set()

    assert duration < 3
    fast, slow, queued = result["targets"]
    assert fast["checks"] == [{"check": "dns", "ok": True}]
    assert [
        (target["target"], target["checks"][0]["ok"], target["checks"][0]["error"])
        for target in (slow, queued)
    ] == [
        ("slow.example.com", False, "Not checked: the scanner stopped."),
        ("queued.example.com", False, "Not checked: the scanner stopped."),
    ]


def testRunReachability_whenTheScannerStops_doesNotStartTheQueuedChecks(
    mocker: plugin.MockerFixture,
) -> None:
    stopped = threading.Event()

    def _check_target(target: str) -> dict[str, Any]:
        stopped.set()
        return {"target": target, "checks": [{"check": "dns", "ok": True}]}

    mocker.patch.object(reachability_task, "MAX_CONCURRENT_CHECKS", 1)
    check_target = mocker.patch.object(
        reachability_task, "check_target", side_effect=_check_target
    )

    result = reachability_task.run_reachability(
        platform_endpoints={}, targets=["first", "queued"], stopped=stopped
    )

    check_target.assert_called_once_with("first")
    [queued_check] = result["targets"][1]["checks"]
    assert queued_check["error"] == "Not checked: the scanner stopped."


def testRunReachability_whenACheckRaises_doesNotStartTheQueuedChecks(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(reachability_task, "MAX_CONCURRENT_CHECKS", 1)
    queued_started = threading.Event()

    def _check_target(target: str) -> dict[str, Any]:
        if target == "queued":
            queued_started.set()
            return {"target": target, "checks": []}
        raise ImportError("No socksio")

    mocker.patch.object(reachability_task, "check_target", side_effect=_check_target)

    with pytest.raises(ImportError, match="No socksio"):
        reachability_task.run_reachability(
            platform_endpoints={}, targets=["failing", "queued"]
        )

    assert queued_started.wait(timeout=0.3) is False


def testRunReachability_whenChecksRun_neverHoldBackTheInterpreterExit(
    mocker: plugin.MockerFixture,
) -> None:
    daemons = []

    def _check_target(target: str) -> dict[str, Any]:
        daemons.append(threading.current_thread().daemon)
        return {"target": target, "checks": []}

    mocker.patch.object(reachability_task, "check_target", side_effect=_check_target)

    reachability_task.run_reachability(platform_endpoints={}, targets=["a", "b"])

    assert daemons == [True, True]


def testRunReachability_whenACheckRaises_raisesTheErrorWithoutWaitingForTheOthers(
    mocker: plugin.MockerFixture,
) -> None:
    release = threading.Event()

    def _check_target(target: str) -> dict[str, Any]:
        if target == "slow":
            release.wait(timeout=8)
            return {"target": target, "checks": []}
        raise ImportError("No socksio")

    mocker.patch.object(reachability_task, "check_target", side_effect=_check_target)
    started = time.monotonic()

    with pytest.raises(ImportError, match="No socksio"):
        reachability_task.run_reachability(
            platform_endpoints={}, targets=["slow", "failing"]
        )
    duration = time.monotonic() - started
    release.set()

    assert duration < 5


class _OkHandler(http.server.BaseHTTPRequestHandler):
    """Answers every GET request with an empty 200."""

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def self_signed_url(tmp_path: pathlib.Path) -> Iterator[str]:
    """URL of a local HTTPS server with a self-signed certificate."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(oid.NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem_path = tmp_path / "server.pem"
    pem_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem_path)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"https://127.0.0.1:{server.server_port}"
        server.shutdown()


def testRunReachability_whenCertificateIsSelfSigned_failsThePlatformButNotTheTarget(
    self_signed_url: str,
) -> None:
    result = reachability_task.run_reachability(
        platform_endpoints={"api": self_signed_url}, targets=[self_signed_url]
    )

    target_check = result["targets"][0]["checks"][2]
    assert target_check["check"] == "http"
    assert target_check["ok"] is True
    assert target_check["status_code"] == 200
    platform_check = result["platform"][0]["checks"][2]
    assert platform_check["ok"] is False
    assert "CERTIFICATE_VERIFY_FAILED" in str(platform_check["error"])
    assert reachability_task.is_successful(result) is False


@pytest.fixture
def local_url() -> Iterator[str]:
    """URL of a local HTTP server, which also answers as a proxy for `http://` URLs."""
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()


def _set_proxy(
    monkeypatch: pytest.MonkeyPatch,
    proxy: str,
    no_proxy: str = "",
    scheme: str = "http",
) -> None:
    monkeypatch.setenv(f"{scheme.upper()}_PROXY", proxy)
    monkeypatch.setenv("NO_PROXY", no_proxy)


@pytest.mark.parametrize(
    "variable, proxy_scheme",
    [("HTTP_PROXY", "http://"), ("HTTP_PROXY", ""), ("ALL_PROXY", "http://")],
)
def testRunReachability_whenThePlatformIsOnlyReachableThroughAProxy_isSuccessful(
    monkeypatch: pytest.MonkeyPatch, local_url: str, variable: str, proxy_scheme: str
) -> None:
    monkeypatch.setenv(variable, local_url.replace("http://", proxy_scheme))

    result = reachability_task.run_reachability(
        platform_endpoints={"api": "http://platform.invalid"}, targets=[]
    )

    checks = result["platform"][0]["checks"]
    assert [(check["check"], check["ok"]) for check in checks] == [("http", True)]
    assert reachability_task.is_successful(result) is True


def testRunReachability_whenTheProxyIsUnusable_isNotSuccessful(
    monkeypatch: pytest.MonkeyPatch, local_url: str
) -> None:
    _set_proxy(monkeypatch, proxy="http://127.0.0.1:1")

    result = reachability_task.run_reachability(
        platform_endpoints={"api": local_url}, targets=[]
    )

    checks = result["platform"][0]["checks"]
    assert [(check["check"], check["ok"]) for check in checks] == [("http", False)]
    assert reachability_task.is_successful(result) is False


def testRunReachability_whenNoProxyCoversThePlatform_checksItDirectly(
    monkeypatch: pytest.MonkeyPatch, local_url: str
) -> None:
    _set_proxy(monkeypatch, proxy="http://127.0.0.1:1", no_proxy="127.0.0.1")

    result = reachability_task.run_reachability(
        platform_endpoints={"api": local_url}, targets=[]
    )

    checks = result["platform"][0]["checks"]
    assert [check["check"] for check in checks] == ["dns", "tcp", "http"]
    assert reachability_task.is_successful(result) is True


def testCheckTarget_whenAProxyIsConfigured_connectsDirectly(
    monkeypatch: pytest.MonkeyPatch, local_url: str
) -> None:
    _set_proxy(monkeypatch, proxy="http://127.0.0.1:1")

    result = reachability_task.check_target(local_url)

    assert [(check["check"], check["ok"]) for check in result["checks"]] == [
        ("dns", True),
        ("tcp", True),
        ("http", True),
    ]


def testRunReachability_whenAnHttpsProxyIsUnusable_isNotSuccessful(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_proxy(monkeypatch, proxy="http://127.0.0.1:1", scheme="https")

    result = reachability_task.run_reachability(
        platform_endpoints={"api": "https://platform.invalid"}, targets=[]
    )

    checks = result["platform"][0]["checks"]
    assert [(check["check"], check["ok"]) for check in checks] == [("http", False)]
    assert reachability_task.is_successful(result) is False


def testRunReachability_whenAnHttpsProxyAnswers_requestsThePlatformThroughIt(
    monkeypatch: pytest.MonkeyPatch, mocker: plugin.MockerFixture
) -> None:
    _set_proxy(monkeypatch, proxy="http://proxy.invalid:3128", scheme="https")
    transport_class = mocker.patch(
        "ostorlab.scanner.reachability_task.httpx.HTTPTransport"
    )
    client = _mock_client(mocker)
    client.stream.return_value.__enter__.return_value = httpx.Response(200)

    result = reachability_task.run_reachability(
        platform_endpoints={"api": "https://platform.invalid"}, targets=[]
    )

    checks = result["platform"][0]["checks"]
    assert [(check["check"], check["ok"]) for check in checks] == [("http", True)]
    assert transport_class.call_args.kwargs["proxy"] == "http://proxy.invalid:3128"
    assert reachability_task.is_successful(result) is True


def testRunReachability_whenNoProxyCoversTheApexOfADomain_checksAndRequestsItDirectly(
    monkeypatch: pytest.MonkeyPatch, local_url: str
) -> None:
    _set_proxy(monkeypatch, proxy="http://127.0.0.1:1", no_proxy=".localhost")
    platform_url = local_url.replace("127.0.0.1", "localhost")

    result = reachability_task.run_reachability(
        platform_endpoints={"api": platform_url}, targets=[]
    )

    checks = result["platform"][0]["checks"]
    assert [(check["check"], check["ok"]) for check in checks] == [
        ("dns", True),
        ("tcp", True),
        ("http", True),
    ]


def testCheckTarget_whenHostIsABracketedIpv6_resolvesTheAddressInside(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    getaddrinfo = mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 0, 0, 0))],
    )

    result = reachability_task.check_target("[::1]")

    assert result["target"] == "[::1]"
    assert getaddrinfo.call_args.args[0] == "::1"
    assert result["checks"][0]["ok"] is True
    assert result["checks"][2]["url"] == "http://[::1]"


def testCheckTarget_whenHostIsAnIpv6WithoutBrackets_checksPorts80And443(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)

    result = reachability_task.check_target("fd00::5")

    assert [check.get("port") for check in result["checks"]] == [
        None,
        80,
        None,
        443,
        None,
    ]


@pytest.mark.parametrize(
    "target, host", [("db.internal:5432", "db.internal"), ("[fd00::5]:5432", "fd00::5")]
)
def testCheckTarget_whenHostHasAPort_connectsOnlyToThatPort(
    mocker: plugin.MockerFixture, target: str, host: str
) -> None:
    _mock_network(mocker)
    getaddrinfo = mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0))],
    )

    result = reachability_task.check_target(target)

    assert result["target"] == target
    assert getaddrinfo.call_args.args[0] == host
    assert [
        (check["check"], check["ok"], check.get("port")) for check in result["checks"]
    ] == [("dns", True, None), ("tcp", True, 5432)]


@pytest.mark.parametrize(
    "target, check, error",
    [
        ("db.internal:70000", "tcp", "Port 70000 is out of range."),
        ("db.internal:0", "tcp", "Port 0 is out of range."),
        ("https://db.internal:0/login", "tcp", "Port 0 is out of range."),
        ("https://db.internal:70000/login", "tcp", "Port out of range 0-65535"),
        ("https://", "dns", "No host in https://."),
    ],
)
def testCheckTarget_whenTheHostOrPortIsInvalid_failsWithoutProbing(
    mocker: plugin.MockerFixture, target: str, check: str, error: str
) -> None:
    _mock_network(mocker)
    create_connection = mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection"
    )

    result = reachability_task.check_target(target)

    create_connection.assert_not_called()
    assert [
        (result_check["check"], result_check["ok"], result_check["error"])
        for result_check in result["checks"]
    ] == [(check, False, f"ValueError: {error}")]


def testCheckTarget_whenHostHasSeveralAddresses_triesThemInTheOrderOfTheResolver(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))
            for address in ("10.0.0.9", "10.0.0.5", "10.0.0.9")
        ],
    )
    create_connection = mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection"
    )

    result = reachability_task.check_target("db.internal:5432")

    assert result["checks"][0]["addresses"] == ["10.0.0.9", "10.0.0.5"]
    create_connection.assert_called_once_with(("10.0.0.9", 5432), timeout=mocker.ANY)


def testCheckTarget_whenTheFirstAddressDoesNotAnswer_leavesTimeForTheOthers(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        return_value=[
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 0, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 0)),
        ],
    )
    mocker.patch.object(
        reachability_task, "CHECK_TIMEOUT", datetime.timedelta(seconds=0.4)
    )

    def _connect(address: tuple[str, int], timeout: float) -> Any:
        if address[0] == "2001:db8::1":
            time.sleep(timeout)
            raise TimeoutError("timed out")
        return mocker.MagicMock()

    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection",
        side_effect=_connect,
    )

    result = reachability_task.check_target("db.example.com:5432")

    assert [(check["check"], check["ok"]) for check in result["checks"]] == [
        ("dns", True),
        ("tcp", True),
    ]


def testRunReachability_whenNoPlatformEndpoint_isNotSuccessful(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)

    result = reachability_task.run_reachability(
        platform_endpoints={}, targets=["example.com"]
    )

    assert reachability_task.is_successful(result) is False


def testCheckTarget_whenTheRequestThreadCannotStart_closesTheClient(
    mocker: plugin.MockerFixture, self_signed_url: str
) -> None:
    clients: list[httpx.Client] = []
    client_class = httpx.Client

    def _client(*args: Any, **kwargs: Any) -> httpx.Client:
        clients.append(client_class(*args, **kwargs))
        return clients[-1]

    mocker.patch("ostorlab.scanner.reachability_task.httpx.Client", side_effect=_client)
    thread_start = threading.Thread.start

    def _start(thread: threading.Thread) -> None:
        if thread.name.endswith("(_request_status)"):
            raise RuntimeError("can't start new thread")
        thread_start(thread)

    mocker.patch.object(threading.Thread, "start", _start)

    with pytest.raises(RuntimeError, match="can't start new thread"):
        reachability_task.check_target(self_signed_url)

    assert len(clients) == 1
    assert clients[0].is_closed is True


@pytest.mark.parametrize(
    "proxy",
    [
        "socks9://proxyuser:proxysecret@proxy.invalid:1080",
        "socks5://proxyuser:proxysecret@proxy.invalid:1080",
        "http://proxyuser:proxysecret@proxy.invalid:notaport",
    ],
)
def testRunReachability_whenTheProxyCannotBeUsed_failsTheHttpCheckWithoutItsCredentials(
    monkeypatch: pytest.MonkeyPatch, proxy: str
) -> None:
    _set_proxy(monkeypatch, proxy=proxy)

    result = reachability_task.run_reachability(
        platform_endpoints={"api": "http://platform.invalid"}, targets=[]
    )

    checks = result["platform"][0]["checks"]
    assert [(check["check"], check["ok"]) for check in checks] == [("http", False)]
    assert checks[0]["url"] == "http://platform.invalid"
    assert "proxyuser" not in str(checks[0]["error"])
    assert "proxysecret" not in str(checks[0]["error"])
    assert reachability_task.is_successful(result) is False


def testRunReachability_whenTheCertificatesOfTheEnvironmentAreMissing_failsOnlyTheHttpCheck(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, self_signed_url: str
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing.pem"))

    result = reachability_task.run_reachability(
        platform_endpoints={"api": self_signed_url}, targets=["127.0.0.1:1"]
    )

    http_check = result["platform"][0]["checks"][-1]
    assert (http_check["check"], http_check["ok"]) == ("http", False)
    assert str(http_check["error"]).startswith("FileNotFoundError: ")
    assert result["targets"][0]["checks"][0]["ok"] is True
    assert reachability_task.is_successful(result) is False
