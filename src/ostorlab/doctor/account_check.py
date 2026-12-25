"""Doctor check of the API key and the scanner it runs."""

from typing import Any

import httpx

from ostorlab import configuration_manager
from ostorlab.apis import current_scanner
from ostorlab.apis import scanner_config
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as api_runner
from ostorlab.apis.runners import scanner_runner
from ostorlab.doctor import check
from ostorlab.doctor import network

NAME = "Account"
_MAX_DETAIL_LENGTH = 300
_KEY_FIX = (
    "Use an API key of an administrator of the organization that owns the scanner: "
    "ostorlab --api-key=<key> scanner --scanner-id=<id>."
)


def find_unreachable_api(url: str) -> str | None:
    """Why the API at url does not answer, None when it answers.

    Probed before each API call: behind a firewall that drops traffic, the call would wait for the runner's long
    timeout.
    """
    probe = network.probe_from_host(url)
    if probe.reachable is False and probe.tls_intercepted is False:
        return probe.error or "no answer"
    return None


def _format_error_detail(error: Exception) -> str:
    """The GraphQL error or the HTTP status, never a whole error page."""
    if isinstance(error, httpx.LocalProtocolError):
        return "the API request is malformed, check the API key"
    message = str(error)
    if message.startswith("Response status code is ") is True:
        return message.partition(":")[0]
    return network.describe(error)[:_MAX_DETAIL_LENGTH]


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

    api_error = find_unreachable_api(
        context.api_url or authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT
    )
    if api_error is not None:
        return _build_unreadable_result(f"the API does not answer: {api_error}")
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
    return _check_registration(context, scanner.get("name"), config["apiKey"])


def _check_registration(
    context: check.Context, scanner_name: str | None, scanner_key: str
) -> check.CheckResult:
    """Check that the scanning engine accepts the scanner key and knows it as this scanner."""
    engine_error = find_unreachable_api(
        context.scanner_url or scanner_runner.SCANNER_GRAPHQL_ENDPOINT
    )
    if engine_error is not None:
        return _build_unreachable_engine_result(ConnectionError(engine_error))
    try:
        response = scanner_runner.ScannerAPIRunner(
            api_key=scanner_key,
            endpoint=context.scanner_url,
        ).execute(current_scanner.CurrentScannerAPIRequest())
    except api_runner.ResponseError as e:
        if e.status_code in (401, 403):
            return check.CheckResult(
                name=NAME,
                status=check.Status.ERROR,
                summary=f"scanner {scanner_name} is not registered with the scanning engine",
                details=[
                    "The scanning engine refuses the scanner key, so no scan can start."
                ],
                fix="Contact Ostorlab support with the scanner identifier.",
            )
        if "currentScanner" in str(e):
            # A scanning engine that does not answer this query yet: the key could not be confirmed.
            return check.CheckResult(
                name=NAME,
                status=check.Status.OK,
                summary=f"API key can run scanner {scanner_name}",
            )
        return _build_unreachable_engine_result(e)
    # ValueError: a body that is not JSON, e.g. a proxy page answering 200. AttributeError: JSON that is
    # not an object. InvalidURL: a bad --scanner-url.
    except (
        api_runner.Error,
        httpx.HTTPError,
        httpx.InvalidURL,
        ValueError,
        AttributeError,
    ) as e:
        return _build_unreachable_engine_result(e)

    # Only currentScanner null means the key is unknown: a missing data or key is a mangled answer, e.g. a
    # proxy page answering {"message": "blocked"}.
    data: Any = response.get("data")
    if isinstance(data, dict) is False or ("currentScanner" in data) is False:
        return _build_unreachable_engine_result(
            ValueError("the answer is not a GraphQL answer")
        )
    current: Any = _get_or_default(data["currentScanner"], {})
    if isinstance(current, dict) is False:
        return _build_unreachable_engine_result(
            ValueError("the answer is not a GraphQL answer")
        )
    registered_id = current.get("scannerId")
    if registered_id is None:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="the scanning engine does not know the scanner key as any scanner",
            fix="Contact Ostorlab support with the scanner identifier.",
        )
    if str(registered_id).lower() != str(context.scanner_id).lower():
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"the scanner key is registered for another scanner than {context.scanner_id}",
            fix="Contact Ostorlab support with the scanner identifier.",
        )
    return check.CheckResult(
        name=NAME,
        status=check.Status.OK,
        summary=f"scanner {scanner_name} is registered and its API key can run it",
    )


def _format_engine_error(error: Exception) -> str:
    if isinstance(error, (httpx.TransportError, OSError)) is True:
        return f"could not connect to the scanning engine: {network.describe(error)}"
    # e.g. a proxy's 502 page: the status, never the whole page.
    prefix = "Response status code is "
    message = str(error)
    if message.startswith(prefix) is True:
        status = message[len(prefix) :].partition(":")[0]
        return f"the scanning engine answers with an error (HTTP {status})"
    return _format_error_detail(error)


def _build_unreachable_engine_result(error: Exception) -> check.CheckResult:
    return check.CheckResult(
        name=NAME,
        status=check.Status.WARNING,
        summary="could not confirm the scanner registration with the scanning engine",
        details=[_format_engine_error(error)],
        fix="Check the Ostorlab services check, then run the doctor again.",
    )
