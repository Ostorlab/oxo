"""Unit tests for the Account doctor check."""

import json
from typing import Any

import httpx
import pytest
from pytest_mock import plugin

from ostorlab.apis.runners import runner as api_runner
from ostorlab.doctor import account_check
from ostorlab.doctor import check
from ostorlab.doctor import network

_RUNNER = "ostorlab.doctor.account_check.authenticated_runner.AuthenticatedAPIRunner"
CONTEXT = check.Context(api_key="key", scanner_id="scanner-uuid")


@pytest.fixture(autouse=True)
def _mock_api_probe(mocker: plugin.MockerFixture) -> None:
    """The API answers, unless a test says otherwise: no real network in unit tests."""
    mocker.patch(
        "ostorlab.doctor.account_check.network.probe_from_host",
        side_effect=lambda url: network.ProbeResult(url=url, reachable=True),
    )


def _mock_response(mocker: plugin.MockerFixture, response: Any) -> None:
    runner = mocker.patch(_RUNNER)
    if isinstance(response, Exception):
        runner.return_value.execute.side_effect = response
    else:
        runner.return_value.execute.return_value = response


def testCheckAccount_withoutScannerId_doesNotApply() -> None:
    result = account_check.check_account(check.Context(api_key="key"))

    assert result is None


def _mock_token(mocker: plugin.MockerFixture, token: str | None) -> None:
    mocker.patch(
        "ostorlab.doctor.account_check.configuration_manager.ConfigurationManager.authorization_token",
        new_callable=mocker.PropertyMock,
        return_value=token,
    )


def testCheckAccount_withoutApiKey_returnsError(mocker: plugin.MockerFixture) -> None:
    _mock_token(mocker, None)

    result = account_check.check_account(check.Context(scanner_id="scanner-uuid"))

    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "no API key"


def testCheckAccount_whenKeyRefused_returnsError(mocker: plugin.MockerFixture) -> None:
    _mock_response(mocker, api_runner.UnauthorizedError("401"))

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "the API key is refused"


def testCheckAccount_whenScannerNotFound_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_response(mocker, {"data": {"scanners": {"scanners": []}}})

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "scanner scanner-uuid not found"


def testCheckAccount_whenKeyIsNotAdminOfTheOwner_returnsErrorWithoutLeakingKeys(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_response(
        mocker,
        {
            "data": {
                "scanners": {
                    "scanners": [
                        {
                            "name": "scanner-1",
                            "config": {"apiKey": None, "loggingCredential": "secret"},
                        }
                    ]
                }
            }
        },
    )

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "the API key cannot run scanner scanner-1"
    assert "secret" not in str(result.to_dict())


def testCheckAccount_whenKeyCanRunTheScanner_returnsOkWithoutLeakingKeys(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_response(
        mocker,
        {
            "data": {
                "scanners": {
                    "scanners": [
                        {"name": "scanner-1", "config": {"apiKey": "scanner-secret"}}
                    ]
                }
            }
        },
    )

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.OK
    assert "scanner-secret" not in str(result.to_dict())


def testCheckAccount_withoutApiKeyButLoggedIn_usesTheToken(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_token(mocker, "token")
    _mock_response(
        mocker,
        {
            "data": {
                "scanners": {
                    "scanners": [{"name": "scanner-1", "config": {"apiKey": "k"}}]
                }
            }
        },
    )

    result = account_check.check_account(check.Context(scanner_id="scanner-uuid"))

    assert result is not None
    assert result.status == check.Status.OK


@pytest.mark.parametrize(
    "error",
    [
        api_runner.ResponseError("Response errors: boom"),
        httpx.ConnectError("refused"),
        json.JSONDecodeError("Expecting value", "<html>", 0),
        httpx.InvalidURL("Invalid port: 'notaport'"),
    ],
)
def testCheckAccount_whenTheConfigCannotBeRead_returnsError(
    mocker: plugin.MockerFixture, error: Exception
) -> None:
    _mock_response(mocker, error)

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "could not read the scanner configuration"


def testCheckAccount_whenTheResponseHasNoScanners_returnsNotFound(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_response(mocker, {"data": {"scanners": None}})

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "scanner scanner-uuid not found"


@pytest.mark.parametrize(
    "error,detail",
    [
        (
            api_runner.ResponseError(
                "Response errors: Variable '$scannerUuid' got invalid value 'abc'"
            ),
            "Response errors: Variable '$scannerUuid' got invalid value 'abc'",
        ),
        (
            api_runner.ResponseError(
                "Response status code is 502: <html><body>Bad gateway</body></html>"
            ),
            "Response status code is 502",
        ),
        (
            json.JSONDecodeError("Expecting value", "<html>", 0),
            "the answer is not valid JSON",
        ),
        (
            httpx.LocalProtocolError("Illegal header value b'test-secret '"),
            "the API request is malformed, check the API key",
        ),
        (httpx.ConnectError(""), "could not connect"),
        (
            httpx.ConnectError("[Errno 111] Connection refused"),
            "the connection is refused",
        ),
        (
            ValueError("Unknown scheme for proxy URL URL('ftp://proxy:3128')"),
            "Unknown scheme for proxy URL URL('ftp://proxy:3128')",
        ),
    ],
)
def testCheckAccount_whenTheConfigCannotBeRead_showsTheReason(
    mocker: plugin.MockerFixture, error: Exception, detail: str
) -> None:
    _mock_response(mocker, error)

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.details == [detail]


def testCheckAccount_whenTheApiDoesNotAnswer_failsFastWithoutCallingIt(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.account_check.network.probe_from_host",
        return_value=network.ProbeResult(
            url="https://api.ostorlab.co/apis/graphql",
            reachable=False,
            error="the connection times out",
        ),
    )
    runner = mocker.patch(_RUNNER)

    result = account_check.check_account(CONTEXT)

    runner.assert_not_called()
    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "could not read the scanner configuration"
    assert result.details == ["the API does not answer: the connection times out"]


@pytest.mark.parametrize(
    "response",
    [
        [],
        {"message": "blocked"},
        {"data": {"scanners": {"scanners": "blocked"}}},
        {"data": {"scanners": {"scanners": ["blocked"]}}},
        {"data": {"scanners": {"scanners": [{"name": "s", "config": "blocked"}]}}},
        {"data": {"scanners": []}},
        {"data": {"scanners": {"scanners": [{"name": "s", "config": []}]}}},
    ],
)
def testCheckAccount_whenTheAnswerIsNotAGraphqlAnswer_returnsUnreadable(
    mocker: plugin.MockerFixture, response: Any
) -> None:
    _mock_response(mocker, response)

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.summary == "could not read the scanner configuration"
    assert result.details == ["the answer is not a GraphQL answer"]


def testCheckAccount_whenTheRunnerFailsOnABodyThatIsNotAnObject_returnsUnreadable(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_response(mocker, AttributeError("'list' object has no attribute 'get'"))

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.summary == "could not read the scanner configuration"
    assert result.details == ["the answer is not a GraphQL answer"]
