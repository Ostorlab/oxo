"""Doctor check of the API key and the scanner it runs."""

import json
from typing import Any

import httpx

from ostorlab import configuration_manager
from ostorlab.apis import scanner_config
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as api_runner
from ostorlab.doctor import check
from ostorlab.doctor import network

NAME = "Account"
_MAX_DETAIL_LENGTH = 300
_KEY_FIX = (
    "Use an API key of an administrator of the organization that owns the scanner: "
    "ostorlab --api-key=<key> scanner --scanner-id=<id>."
)


def _format_error_detail(error: Exception) -> str:
    """The GraphQL error or the HTTP status, never a whole error page."""
    message = str(error)
    # A body that is not JSON, or an error without a message: put in plain words, never a Python class name.
    if isinstance(error, json.JSONDecodeError) is True or len(message.strip()) == 0:
        return network.describe(error)
    if message.startswith("Response status code is ") is True:
        return message.partition(":")[0]
    return message[:_MAX_DETAIL_LENGTH]


def _build_unreadable_result(detail: str) -> check.CheckResult:
    return check.CheckResult(
        name=NAME,
        status=check.Status.ERROR,
        summary="could not read the scanner configuration",
        details=[detail],
        fix="Check the scanner identifier and the Ostorlab services check, then run the doctor again.",
    )


def _get_or_default(value: Any, default: Any) -> Any:
    return default if value is None else value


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

    # Fail fast: behind a firewall that drops traffic, the API call would wait for the runner's long timeout.
    api_url = context.api_url or authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT
    api_probe = network.probe_from_host(api_url)
    if api_probe.reachable is False and api_probe.tls_intercepted is False:
        return _build_unreadable_result(f"the API does not answer: {api_probe.error}")

    try:
        response = authenticated_runner.AuthenticatedAPIRunner(
            api_key=context.api_key,
            endpoint=context.api_url,
        ).execute(scanner_config.ScannerConfigAPIRequest(scanner_id=context.scanner_id))
    except api_runner.UnauthorizedError:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="the API key is refused",
            fix="The key is wrong, expired or revoked. " + _KEY_FIX,
        )
    # ValueError: a body that is not JSON, e.g. a proxy page answering 200. InvalidURL: a bad --api-url.
    except (api_runner.Error, httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
        return _build_unreadable_result(_format_error_detail(e))
    except AttributeError:
        # The runner reads "errors" from the body: JSON that is not an object, e.g. [] or null, fails there.
        return _build_unreadable_result("the answer is not a GraphQL answer")

    # A proxy can answer 200 with JSON that is not a GraphQL answer, e.g. [] or {"message": "blocked"}.
    data: Any = response.get("data") if isinstance(response, dict) is True else None
    # Only null means "nothing found": a falsy value of the wrong type, e.g. [], is a mangled answer.
    page: Any = (
        _get_or_default(data.get("scanners"), {})
        if isinstance(data, dict) is True
        else None
    )
    scanners: Any = (
        _get_or_default(page.get("scanners"), [])
        if isinstance(page, dict) is True
        else None
    )
    if isinstance(scanners, list) is False or any(
        isinstance(scanner, dict) is False for scanner in scanners
    ):
        return _build_unreadable_result("the answer is not a GraphQL answer")
    if len(scanners) == 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"scanner {context.scanner_id} not found",
            fix="Copy the scanner identifier from the Scanners page, and use an API key of the same organization.",
        )
    scanner = scanners[0]
    config = _get_or_default(scanner.get("config"), {})
    if isinstance(config, dict) is False:
        return _build_unreadable_result("the answer is not a GraphQL answer")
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
