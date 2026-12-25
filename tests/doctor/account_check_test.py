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
_SCANNER_RUNNER = "ostorlab.doctor.account_check.scanner_runner.ScannerAPIRunner"
CONTEXT = check.Context(api_key="key", scanner_id="scanner-uuid")
_CAN_RUN = {
    "data": {
        "scanners": {
            "scanners": [{"name": "scanner-1", "config": {"apiKey": "scanner-secret"}}]
        }
    }
}


# The real one: the doctor tests mock it so that no test waits on the network.
_FIND_UNREACHABLE_API = account_check.find_unreachable_api


@pytest.fixture(autouse=True)
def _scanning_engine(mocker: plugin.MockerFixture) -> Any:
    """By default the scanning engine knows the scanner key as the scanner of CONTEXT."""
    runner = mocker.patch(_SCANNER_RUNNER)
    runner.return_value.execute.return_value = {
        "data": {"currentScanner": {"scannerId": "SCANNER-UUID"}}
    }
    return runner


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


def testCheckAccount_whenTheScanningEngineKnowsTheKey_saysTheScannerIsRegistered(
    mocker: plugin.MockerFixture, _scanning_engine: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)

    result = account_check.check_account(
        check.Context(
            api_key="key",
            scanner_id="scanner-uuid",
            scanner_url="https://scanner.example.com/graphql",
        )
    )

    assert result is not None
    assert result.status == check.Status.OK
    assert (
        result.summary == "scanner scanner-1 is registered and its API key can run it"
    )
    _scanning_engine.assert_called_once_with(
        api_key="scanner-secret",
        endpoint="https://scanner.example.com/graphql",
    )


@pytest.mark.parametrize("status_code", [401, 403])
def testCheckAccount_whenTheScanningEngineRefusesTheKey_returnsError(
    mocker: plugin.MockerFixture, _scanning_engine: Any, status_code: int
) -> None:
    _mock_response(mocker, _CAN_RUN)
    _scanning_engine.return_value.execute.side_effect = api_runner.ResponseError(
        f"Response status code is {status_code}", status_code=status_code
    )

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert (
        result.summary == "scanner scanner-1 is not registered with the scanning engine"
    )
    assert "scanner-secret" not in str(result.to_dict())


def testCheckAccount_whenTheKeyBelongsToAnotherScanner_returnsError(
    mocker: plugin.MockerFixture, _scanning_engine: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    _scanning_engine.return_value.execute.return_value = {
        "data": {"currentScanner": {"scannerId": "other-uuid"}}
    }

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert "another scanner" in result.summary


def testCheckAccount_whenTheScanningEngineDoesNotKnowTheQuery_staysOk(
    mocker: plugin.MockerFixture, _scanning_engine: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    _scanning_engine.return_value.execute.side_effect = api_runner.ResponseError(
        'Response errors: Cannot query field "currentScanner" on type "Query".'
    )

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.OK


def testCheckAccount_whenTheScanningEngineIsUnreachable_returnsWarning(
    mocker: plugin.MockerFixture, _scanning_engine: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    _scanning_engine.return_value.execute.side_effect = httpx.ConnectError("down")

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.details == ["could not connect to the scanning engine: down"]


def testCheckAccount_whenTheScanningEngineDoesNotAnswerTheProbe_returnsWarningWithoutCallingIt(
    mocker: plugin.MockerFixture, _scanning_engine: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    mocker.patch(
        "ostorlab.doctor.account_check.find_unreachable_api",
        side_effect=lambda url: (
            "the connection is refused"
            if url == "https://scanner.example.com/graphql"
            else None
        ),
    )
    context = check.Context(
        api_key="key",
        scanner_id="scanner-uuid",
        scanner_url="https://scanner.example.com/graphql",
    )

    result = account_check.check_account(context)

    _scanning_engine.assert_not_called()
    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.details == [
        "could not connect to the scanning engine: the connection is refused"
    ]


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
        (
            httpx.ConnectError("[Errno 111] Connection refused"),
            "the connection is refused",
        ),
        (httpx.ConnectError(""), "could not connect"),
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
        "ostorlab.doctor.account_check.find_unreachable_api",
        return_value="the connection times out",
    )
    runner = mocker.patch(_RUNNER)

    result = account_check.check_account(CONTEXT)

    runner.assert_not_called()
    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "could not read the scanner configuration"
    assert result.details == ["the API does not answer: the connection times out"]


def testFindUnreachableApi_whenTheProbeFails_returnsTheReason(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.account_check.network.probe_from_host",
        return_value=network.ProbeResult(
            url="https://api.example.com", reachable=False, error="refused"
        ),
    )

    reason = _FIND_UNREACHABLE_API("https://api.example.com")

    assert reason == "refused"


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


def testCheckAccount_whenTheKeyBelongsToNoScanner_saysTheEngineDoesNotKnowIt(
    mocker: plugin.MockerFixture, _scanning_engine: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    _scanning_engine.return_value.execute.return_value = {
        "data": {"currentScanner": None}
    }

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.ERROR
    assert (
        result.summary
        == "the scanning engine does not know the scanner key as any scanner"
    )


@pytest.mark.parametrize(
    "answer",
    [
        AttributeError("'list' object has no attribute 'get'"),
        httpx.InvalidURL("Invalid port: 'notaport'"),
        {"data": {"currentScanner": "blocked"}},
        {"data": ["blocked"]},
    ],
)
def testCheckAccount_whenTheScanningEngineAnswerIsMangled_returnsWarning(
    mocker: plugin.MockerFixture, _scanning_engine: Any, answer: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    if isinstance(answer, Exception):
        _scanning_engine.return_value.execute.side_effect = answer
    else:
        _scanning_engine.return_value.execute.return_value = answer

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert (
        result.summary
        == "could not confirm the scanner registration with the scanning engine"
    )


def testCheckAccount_whenTheRunnerFailsOnABodyThatIsNotAnObject_returnsUnreadable(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_response(mocker, AttributeError("'list' object has no attribute 'get'"))

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.summary == "could not read the scanner configuration"
    assert result.details == ["the answer is not a GraphQL answer"]


@pytest.mark.parametrize(
    "answer", [{"message": "blocked"}, {}, {"data": {}}, {"data": None}]
)
def testCheckAccount_whenTheScanningEngineAnswerHasNoCurrentScanner_returnsWarning(
    mocker: plugin.MockerFixture, _scanning_engine: Any, answer: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    _scanning_engine.return_value.execute.return_value = answer

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert (
        result.summary
        == "could not confirm the scanner registration with the scanning engine"
    )


def testCheckAccount_whenTheScanningEngineAnswersAnErrorPage_showsOnlyTheStatus(
    mocker: plugin.MockerFixture, _scanning_engine: Any
) -> None:
    _mock_response(mocker, _CAN_RUN)
    _scanning_engine.return_value.execute.side_effect = api_runner.ResponseError(
        "Response status code is 502: <html><body>Bad gateway</body></html>",
        status_code=502,
    )

    result = account_check.check_account(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.details == ["the scanning engine answers with an error (HTTP 502)"]
