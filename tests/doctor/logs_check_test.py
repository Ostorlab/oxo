"""Unit tests for the Logs to Ostorlab doctor check."""

import json
import time
from typing import Any

import httpx
from google.auth import exceptions as google_auth_exceptions
from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import logs_check

_RUNNER = "ostorlab.doctor.logs_check.authenticated_runner.AuthenticatedAPIRunner"
CONTEXT = check.Context(api_key="key", scanner_id="scanner-uuid")
_CREDENTIAL = json.dumps({"type": "service_account", "private_key": "secret"})


def _mock_credential(mocker: plugin.MockerFixture, credential: Any) -> None:
    runner = mocker.patch(_RUNNER)
    if isinstance(credential, Exception):
        runner.return_value.execute.side_effect = credential
        return
    runner.return_value.execute.return_value = {
        "data": {
            "scanners": {"scanners": [{"config": {"loggingCredential": credential}}]}
        }
    }


def testCheckLogs_withoutScannerId_doesNotApply() -> None:
    result = logs_check.check_logs(check.Context())

    assert result is None


def testCheckLogs_whenTheEntryIsWritten_returnsOk(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    write_mock = mocker.patch("ostorlab.doctor.logs_check._write_test_entry")

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.OK
    write_mock.assert_called_once_with(_CREDENTIAL, "scanner-uuid")


def testCheckLogs_whenTheWriteIsRefused_returnsWarningWithoutLeakingTheCredential(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    mocker.patch(
        "ostorlab.doctor.logs_check._write_test_entry",
        side_effect=google_auth_exceptions.RefreshError("denied"),  # type: ignore[no-untyped-call]
    )

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.summary == "could not send logs to Ostorlab"
    assert "RefreshError" in result.details
    assert "secret" not in str(result.to_dict())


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


def testCheckLogs_whenTheWriteHangs_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_credential(mocker, _CREDENTIAL)
    mocker.patch("ostorlab.doctor.logs_check.WRITE_TIMEOUT_SECONDS", 0.1)
    mocker.patch(
        "ostorlab.doctor.logs_check._write_test_entry",
        side_effect=lambda *_: time.sleep(1),
    )

    result = logs_check.check_logs(CONTEXT)

    assert result is not None
    assert result.details[-1] == "TimeoutError"


def testWriteTestEntry_always_writesALabeledEntryOverHttp(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.logs_check.service_account.Credentials.from_service_account_info"
    )
    client_mock = mocker.patch("ostorlab.doctor.logs_check.gcp_logging.Client")

    logs_check._write_test_entry(_CREDENTIAL, "scanner-uuid")

    assert client_mock.call_args.kwargs["_use_grpc"] is False
    log_call = client_mock.return_value.logger.return_value.log_text.call_args
    assert log_call.kwargs["labels"]["scanner_id"] == "scanner-uuid"
