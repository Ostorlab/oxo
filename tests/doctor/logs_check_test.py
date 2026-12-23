"""Unit tests for the Logs to Ostorlab doctor check."""

import json
import time
from typing import Any
from unittest import mock

import httpx
import pytest
from google.api_core import exceptions as google_api_exceptions
from google.auth import exceptions as google_auth_exceptions
from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import logs_check

_RUNNER = "ostorlab.doctor.logs_check.authenticated_runner.AuthenticatedAPIRunner"
CONTEXT = check.Context(api_key="key", scanner_id="scanner-uuid")
_CREDENTIAL = json.dumps({"type": "service_account", "private_key": "secret"})


def _mock_credential(mocker: plugin.MockerFixture, credential: Any) -> mock.MagicMock:
    runner = mocker.patch(_RUNNER)
    if isinstance(credential, Exception):
        runner.return_value.execute.side_effect = credential
        return runner
    runner.return_value.execute.return_value = {
        "data": {
            "scanners": {"scanners": [{"config": {"loggingCredential": credential}}]}
        }
    }
    return runner


def _mock_gcp(mocker: plugin.MockerFixture) -> tuple[mock.MagicMock, mock.MagicMock]:
    """The Google service account and Cloud Logging client, the boundary of the check."""
    from_info = mocker.patch(
        "ostorlab.doctor.logs_check.service_account.Credentials.from_service_account_info"
    )
    client = mocker.patch("ostorlab.doctor.logs_check.gcp_logging.Client")
    return from_info, client


def testCheckLogs_withoutScannerId_doesNotApply() -> None:
    result = logs_check.check_logs(check.Context())

    assert result is None


def testCheckLogs_whenTheEntryIsWritten_returnsOkAndWritesALabeledEntryOverHttp(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    from_info, client = _mock_gcp(mocker)

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.OK
    from_info.assert_called_once_with(json.loads(_CREDENTIAL))
    assert client.call_args.kwargs["credentials"] == from_info.return_value
    assert client.call_args.kwargs["_use_grpc"] is False
    client.return_value.logger.assert_called_once_with(logs_check.LOG_NAME)
    log_call = client.return_value.logger.return_value.log_text.call_args
    assert log_call.kwargs["labels"]["scanner_id"] == "scanner-uuid"


def testCheckLogs_whenTheWriteIsRefused_returnsWarningWithoutLeakingTheCredential(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    _, client = _mock_gcp(mocker)
    client.return_value.logger.return_value.log_text.side_effect = (
        google_auth_exceptions.RefreshError("denied")  # type: ignore[no-untyped-call]
    )

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.summary == "could not send logs to Ostorlab"
    assert "Google Cloud Logging refuses the logging credential" in result.details
    assert (
        result.fix is not None and "credential of this scanner is refused" in result.fix
    )
    assert "secret" not in str(result.to_dict())


def testCheckLogs_whenTheWriteFailsUnexpectedly_raisesIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    _, client = _mock_gcp(mocker)
    client.return_value.logger.return_value.log_text.side_effect = RuntimeError("bug")

    with pytest.raises(RuntimeError, match="bug"):
        logs_check.check_logs(CONTEXT)


def testCheckLogs_whenTheWriteHangs_returnsWarningWithoutWaitingForIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    _, client = _mock_gcp(mocker)
    client.return_value.logger.return_value.log_text.side_effect = lambda *_, **__: (
        time.sleep(5)
    )
    mocker.patch("ostorlab.doctor.logs_check.WRITE_TIMEOUT_SECONDS", 0.1)
    start = time.monotonic()

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.details[-1] == "the write times out"
    assert time.monotonic() - start < 2


def testCheckLogs_whenNoCredential_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, None)

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.summary == "the platform gave no logging credential for this scanner"


def testCheckLogs_whenTheConfigCannotBeRead_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, httpx.ConnectError("down"))

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.fix == "Fix the Account check first."


def testCheckLogs_withoutAnyApiKey_doesNotCallTheApi(
    mocker: plugin.MockerFixture,
) -> None:
    runner = _mock_credential(mocker, _CREDENTIAL)
    mocker.patch(
        "ostorlab.doctor.logs_check.configuration_manager.ConfigurationManager"
    ).return_value.authorization_token = None

    result = logs_check.check_logs(check.Context(scanner_id="scanner-uuid"))

    assert result is not None
    assert result.fix == "Fix the Account check first."
    runner.assert_not_called()


def testCheckLogs_whenTheApiDoesNotAnswer_doesNotCallIt(
    mocker: plugin.MockerFixture,
) -> None:
    runner = _mock_credential(mocker, None)
    mocker.patch(
        "ostorlab.doctor.account_check.find_unreachable_api",
        return_value="the connection times out",
    )

    result = logs_check.check_logs(CONTEXT)

    runner.assert_not_called()
    assert result is not None
    assert result.fix == "Fix the Account check first."


def testCheckLogs_whenGoogleCloudLoggingIsMissing_givesTheMatchingExtra(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.doctor.logs_check._GCP_LOGGING_AVAILABLE", False)

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.fix is not None
    assert 'pip install -U "ostorlab[google-cloud-logging]"' in result.fix


def testCheckLogs_whenLoggingIsBlocked_asksToAllowHttps(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    _, client = _mock_gcp(mocker)
    client.return_value.logger.return_value.log_text.side_effect = (
        google_auth_exceptions.TransportError("connection refused")  # type: ignore[no-untyped-call]
    )

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.fix == (
        "Allow HTTPS to logging.googleapis.com and oauth2.googleapis.com from this machine."
    )


@pytest.mark.parametrize(
    "answer",
    [
        {"data": ["blocked"]},
        {"data": {"scanners": {"scanners": "blocked"}}},
        {"data": {"scanners": {"scanners": [{"config": "blocked"}]}}},
    ],
)
def testCheckLogs_whenTheAnswerIsNotAGraphqlAnswer_returnsWarning(
    mocker: plugin.MockerFixture, answer: Any
) -> None:
    mocker.patch(_RUNNER).return_value.execute.return_value = answer

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.fix == "Fix the Account check first."


def testCheckLogs_whenTheTokenFileIsCorrupt_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.logs_check.configuration_manager.ConfigurationManager",
        side_effect=ValueError("Expecting value: line 1 column 1 (char 0)"),
    )

    result = logs_check.check_logs(check.Context(scanner_id="scanner-uuid"))

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.fix == "Fix the Account check first."


def testCheckLogs_whenTheCredentialCannotBeRead_saysSoInsteadOfRefused(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, "not json")

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.details[-1] == "the logging credential is not valid JSON"
    assert result.fix == (
        "The logging credential of this scanner cannot be read: contact Ostorlab support with the scanner "
        "identifier."
    )


def testCheckLogs_whenTheLoggingApiRefusesTheCredential_saysItIsRefused(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    _, client = _mock_gcp(mocker)
    client.return_value.logger.return_value.log_text.side_effect = (
        google_api_exceptions.Forbidden(  # type: ignore[no-untyped-call]
            "Permission denied on logging.logEntries.create"
        )
    )

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.details[-1] == "Google Cloud Logging refuses the logging credential"
    assert result.fix is not None
    assert "credential of this scanner is refused" in result.fix


def testCheckLogs_whenTheCredentialIsNotAServiceAccountKey_saysSoInPlainWords(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    from_info, _ = _mock_gcp(mocker)
    from_info.side_effect = ValueError("missing fields token_uri, client_email")

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert (
        result.details[-1]
        == "the logging credential is not a valid service account key"
    )
