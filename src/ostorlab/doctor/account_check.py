"""Doctor check of the API key and the scanner it runs."""

import json

import httpx

from ostorlab import configuration_manager
from ostorlab.apis import scanner_config
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as api_runner
from ostorlab.doctor import check

NAME = "Account"
# The API calls of the doctor fail fast: behind a firewall that drops traffic, the default would wait 80 seconds.
API_TIMEOUT_SECONDS = 15
_MAX_DETAIL_LENGTH = 300
_KEY_FIX = (
    "Use an API key of an administrator of the organization that owns the scanner: "
    "ostorlab --api-key=<key> scanner --scanner-id=<id>."
)


def _error_detail(error: Exception) -> str:
    """The GraphQL error or the HTTP status, never a whole error page."""
    message = str(error)
    # A body that is not JSON: its message names no cause. Other errors, e.g. a bad proxy scheme, keep theirs.
    if isinstance(error, json.JSONDecodeError) is True or len(message) == 0:
        return type(error).__name__
    if message.startswith("Response status code is ") is True:
        return message.partition(":")[0]
    return message[:_MAX_DETAIL_LENGTH]


def check_account(context: check.Context) -> check.CheckResult | None:
    """Check that the API key works and can run the scanner. Only applies when a scanner id is given.

    The keys returned by the platform are only tested for presence, never shown.
    """
    if context.scanner_id is None:
        return None
    if (
        context.api_key is None
        and configuration_manager.ConfigurationManager().authorization_token is None
    ):
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="no API key",
            fix=_KEY_FIX,
        )

    try:
        response = authenticated_runner.AuthenticatedAPIRunner(
            api_key=context.api_key,
            endpoint=context.api_url,
            timeout=API_TIMEOUT_SECONDS,
        ).execute(scanner_config.ScannerConfigAPIRequest(scanner_id=context.scanner_id))
    except api_runner.UnauthorizedError:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="the API key is refused",
            fix="The key is wrong, expired or revoked. " + _KEY_FIX,
        )
    # ValueError: a body that is not JSON, e.g. a proxy page answering 200.
    except (api_runner.Error, httpx.HTTPError, ValueError) as e:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="could not read the scanner configuration",
            details=[_error_detail(e)],
            fix="Check the scanner identifier and the Ostorlab services check, then run the doctor again.",
        )

    scanners = ((response.get("data") or {}).get("scanners") or {}).get(
        "scanners"
    ) or []
    if len(scanners) == 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"scanner {context.scanner_id} not found",
            fix="Copy the scanner identifier from the Scanners page, and use an API key of the same organization.",
        )
    scanner = scanners[0]
    config = scanner.get("config") or {}
    if config.get("apiKey") is None:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"the API key cannot run scanner {scanner.get('name')}",
            details=[
                "The scanner credentials are only given to administrators of the organization that owns it."
            ],
            fix=_KEY_FIX,
        )
    return check.CheckResult(
        name=NAME,
        status=check.Status.OK,
        summary=f"API key can run scanner {scanner.get('name')}",
    )
