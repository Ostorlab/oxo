"""Doctor check that the scanner can send its logs to Ostorlab, so support can see what went wrong in a scan."""

import json
import socket
import threading
from collections.abc import Callable
from typing import Any
from typing import cast

import httpx

from ostorlab import configuration_manager
from ostorlab.apis import scanner_config
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as api_runner
from ostorlab.doctor import account_check
from ostorlab.doctor import check
from ostorlab.doctor import network

try:
    from google.api_core import exceptions as google_api_exceptions
    from google.auth import exceptions as google_auth_exceptions
    from google.cloud import logging as gcp_logging
    from google.oauth2 import service_account
except ImportError:
    _GCP_LOGGING_AVAILABLE = False
else:
    _GCP_LOGGING_AVAILABLE = True

NAME = "Logs to Ostorlab"
# The log name used by the scanner itself, so the test entry shows next to its logs.
LOG_NAME = "python"
WRITE_TIMEOUT_SECONDS = 30
_IMPACT = "Ostorlab cannot see the logs of this scanner to help when a scan fails."


def _fetch_logging_credential(context: check.Context) -> str | None:
    api_error = account_check.find_unreachable_api(
        context.api_url or authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT
    )
    if api_error is not None:
        raise httpx.ConnectError(api_error)
    response = authenticated_runner.AuthenticatedAPIRunner(
        api_key=context.api_key,
        endpoint=context.api_url,
    ).execute(
        scanner_config.ScannerConfigAPIRequest(scanner_id=str(context.scanner_id))
    )
    scanners = ((response.get("data") or {}).get("scanners") or {}).get(
        "scanners"
    ) or []
    if len(scanners) == 0:
        return None
    credential = (scanners[0].get("config") or {}).get("loggingCredential")
    return None if credential is None else str(credential)


def _write_test_entry(credential: str, scanner_id: str) -> None:
    credentials = cast(
        Callable[[dict[str, Any]], object],
        service_account.Credentials.from_service_account_info,
    )(json.loads(credential))
    client = gcp_logging.Client(credentials=credentials, _use_grpc=False)  # type: ignore[no-untyped-call]
    client.logger(LOG_NAME).log_text(  # type: ignore[no-untyped-call]
        f"oxo scanner doctor: test entry of scanner {scanner_id}.",
        severity="INFO",
        labels={"scanner_id": scanner_id, "hostname": socket.gethostname()},
    )


def check_logs(context: check.Context) -> check.CheckResult | None:
    """Write one entry to Ostorlab's Cloud Logging with the scanner's logging credential.

    Only applies to a scanner. Never blocks scans: a failure is a warning. The credential is never shown.
    """
    if context.scanner_id is None:
        return None
    if _GCP_LOGGING_AVAILABLE is False:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="Google Cloud Logging is not installed",
            details=[_IMPACT],
            fix='pip install -U "ostorlab[google-cloud-logging]", then restart the scanner.',
        )
    try:
        # A corrupt token file raises a ValueError here.
        if (
            context.api_key is None
            and configuration_manager.ConfigurationManager().authorization_token is None
        ):
            return _build_no_credential_result()
        credential = _fetch_logging_credential(context)
    # The Account check reports why the scanner configuration cannot be read. AttributeError, TypeError and
    # IndexError: an answer that is not a GraphQL answer, e.g. from a proxy.
    except (
        api_runner.Error,
        httpx.HTTPError,
        httpx.InvalidURL,
        ValueError,
        AttributeError,
        TypeError,
        IndexError,
    ):
        return _build_no_credential_result()
    if credential is None:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="the platform gave no logging credential for this scanner",
            details=[_IMPACT],
            fix="Contact Ostorlab support with the scanner identifier.",
        )

    errors: list[Exception] = []

    def write() -> None:
        try:
            _write_test_entry(credential, str(context.scanner_id))
        # Raised again below, out of the thread.
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    # A daemon thread: a write that hangs on a blocked network must not keep the doctor from exiting.
    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    writer.join(timeout=WRITE_TIMEOUT_SECONDS)
    if writer.is_alive() is True:
        return _build_write_failed_result(TimeoutError())
    if len(errors) > 0:
        if isinstance(
            errors[0],
            (
                ValueError,
                google_auth_exceptions.GoogleAuthError,
                google_api_exceptions.GoogleAPIError,
                OSError,
            ),
        ):
            return _build_write_failed_result(errors[0])
        raise errors[0]
    return check.CheckResult(
        name=NAME,
        status=check.Status.OK,
        summary="test entry sent to Ostorlab",
    )


def _build_no_credential_result() -> check.CheckResult:
    return check.CheckResult(
        name=NAME,
        status=check.Status.WARNING,
        summary="could not read the logging credential of the scanner",
        details=[_IMPACT],
        fix="Fix the Account check first.",
    )


def _build_write_failed_result(error: Exception) -> check.CheckResult:
    # A refused or unreadable credential is not a network problem. TransportError is a GoogleAuthError raised
    # when oauth2.googleapis.com cannot be reached.
    credential_refused = isinstance(
        error, google_auth_exceptions.TransportError
    ) is False and isinstance(
        error,
        (google_auth_exceptions.GoogleAuthError, google_api_exceptions.ClientError),
    )
    if isinstance(error, json.JSONDecodeError) is True:
        reason = "the logging credential is not valid JSON"
        fix = "The logging credential of this scanner cannot be read: contact Ostorlab support with the scanner identifier."
    elif isinstance(error, ValueError) is True:
        reason = "the logging credential is not a valid service account key"
        fix = "The logging credential of this scanner cannot be read: contact Ostorlab support with the scanner identifier."
    elif credential_refused is True:
        reason = "Google Cloud Logging refuses the logging credential"
        fix = "The logging credential of this scanner is refused: contact Ostorlab support with the scanner identifier."
    elif isinstance(error, TimeoutError) is True:
        reason = "the write times out"
        fix = "Allow HTTPS to logging.googleapis.com and oauth2.googleapis.com from this machine."
    else:
        reason = f"could not reach Google Cloud Logging: {network.describe(error)}"
        fix = "Allow HTTPS to logging.googleapis.com and oauth2.googleapis.com from this machine."
    return check.CheckResult(
        name=NAME,
        status=check.Status.WARNING,
        summary="could not send logs to Ostorlab",
        details=[_IMPACT, reason],
        fix=fix,
    )
