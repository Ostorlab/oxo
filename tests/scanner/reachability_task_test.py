"""Unit tests for the reachability task checks."""

import datetime
import socket
import threading
from typing import Any

import httpx
from pytest_mock import plugin

from ostorlab.scanner import reachability_task


def _mock_network(
    mocker: plugin.MockerFixture,
    closed: tuple[tuple[str, int], ...] = (),
    status_code: int = 200,
) -> None:
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 0)),
        ],
    )

    def _connect(address: tuple[str, int], timeout: float) -> Any:
        if address in closed:
            raise ConnectionRefusedError("Connection refused")
        return mocker.MagicMock()

    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.create_connection",
        side_effect=_connect,
    )
    stream = mocker.patch("ostorlab.scanner.reachability_task.httpx.stream")
    stream.return_value.__enter__.return_value = httpx.Response(status_code=status_code)
    mocker.patch(
        "ostorlab.scanner.reachability_task.httpx.get",
        side_effect=AssertionError("The response body must not be buffered."),
    )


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
    assert "Connection refused" in checks[1]["error"]
    assert checks[3]["url"] == "https://10.0.0.1"


def testCheckTarget_whenDnsFails_reportsTheError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    mocker.patch(
        "ostorlab.scanner.reachability_task.socket.getaddrinfo",
        side_effect=socket.gaierror("Name or service not known"),
    )

    result = reachability_task.check_target("https://unknown.invalid")

    assert result["checks"][0]["ok"] is False
    assert "Name or service not known" in result["checks"][0]["error"]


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


def testCheckTarget_whenUrlIsInvalidForHttpx_reportsAFailedHttpCheck(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_network(mocker)
    mocker.patch(
        "ostorlab.scanner.reachability_task.httpx.stream",
        side_effect=httpx.InvalidURL("Invalid non-printable ASCII character in URL"),
    )

    result = reachability_task.check_target("https://example.com/\x7f")

    http_check = result["checks"][2]
    assert http_check["check"] == "http"
    assert http_check["ok"] is False
    assert http_check["error"].startswith("InvalidURL: ")


def testCheckTarget_whenUrlCannotBeParsed_reportsAFailedCheck() -> None:
    result = reachability_task.check_target("http://[::1")

    assert result["target"] == "http://[::1"
    assert result["checks"][0]["ok"] is False
    assert "Invalid IPv6 URL" in result["checks"][0]["error"]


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

    stream = mocker.patch("ostorlab.scanner.reachability_task.httpx.stream")
    stream.return_value.__enter__.side_effect = _slow_answer

    result = reachability_task.check_target("https://example.com")
    release.set()

    http_check = result["checks"][2]
    assert http_check["ok"] is False
    assert http_check["error"].startswith("TimeoutError: ")
    assert http_check["duration_seconds"] < 2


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
        assert all(check["error"].startswith("UnicodeError: ") for check in dns_and_tcp)


def testCheckTarget_whenHostLabelIsEmpty_reportsFailedChecksWithoutRaising() -> None:
    result = reachability_task.check_target("example..com")

    assert result["checks"][0]["check"] == "dns"
    assert all(check["ok"] is False for check in result["checks"])
