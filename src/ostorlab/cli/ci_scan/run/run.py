"""Module for the command run inside the group ci_scan.
Example of usage:
- ostorlab --api-key='myKey' ci-scan run --scan-profile=full_scan \
           --break-on-risk-rating=medium --title=test_scan [asset] [options].
"""

import multiprocessing
import time
from collections.abc import Callable
from collections.abc import Sequence
from typing import BinaryIO
from typing import Optional

import click

from ostorlab.apis import scan_create as scan_create_api
from ostorlab.apis import scan_info as scan_info_api
from ostorlab.apis.runners import authenticated_runner
from ostorlab.cli.ci_scan.ci_scan import ci_scan
from ostorlab.cli.ci_scan.run.ci_logger import circleci_logger
from ostorlab.cli.ci_scan.run.ci_logger import console_logger
from ostorlab.cli.ci_scan.run.ci_logger import github_logger
from ostorlab.cli.ci_scan.run.ci_logger import logger
from ostorlab.utils import risk_rating

MINUTE = 60
WAIT_MINUTES = 30
SLEEP_CHECKS = 10  # seconds
SCAN_PROGRESS_NOT_STARTED = "not_started"
SCAN_PROGRESS_DONE = "done"
SCAN_PROGRESS_ERROR = "error"
SCAN_PROGRESS_STOPPED = "stopped"
SCAN_PROGRESS_FINISHED = frozenset(
    [SCAN_PROGRESS_DONE, SCAN_PROGRESS_ERROR, SCAN_PROGRESS_STOPPED]
)

REPOSITORY_ONLY_SCAN_PROFILES = frozenset(["source_code_deep_scan", "iac_scan"])

CI_LOGGER: dict[str, Callable[[], logger.Logger]] = {
    "console": console_logger.Logger,
    "github": github_logger.Logger,
    "circleci": circleci_logger.Logger,
}


@ci_scan.group()
@click.option("--scan-profile", help="Scan profile to execute.", required=True)
@click.option("--title", help="Scan title.")
@click.option(
    "--break-on-risk-rating",
    help="Fail if the scan risk rating is higher than the defined value.",
)
@click.option(
    "--max-wait-minutes",
    help="Time to wait for the scan results.",
    required=False,
    default=WAIT_MINUTES,
)
@click.option(
    "--log-flavor",
    help="Type of expected output based on the CI.",
    required=False,
    default="console",
)
@click.option(
    "--test-credentials-login",
    help="Test credentials login, composed of login, password, url (optional) and role (optional).",
    required=False,
    multiple=True,
)
@click.option(
    "--test-credentials-password",
    help="Test credentials login, composed of login, password, url (optional) and role (optional).",
    required=False,
    multiple=True,
)
@click.option(
    "--test-credentials-url",
    help="Test credentials login, composed of login, password, url (optional) and role (optional).",
    required=False,
    multiple=True,
)
@click.option(
    "--test-credentials-role",
    help="Test credentials login, composed of login, password, url (optional) and role (optional).",
    required=False,
    multiple=True,
)
@click.option(
    "--test-credentials-name",
    help="Test custom credentials, composed of name and value.",
    required=False,
    multiple=True,
)
@click.option(
    "--test-credentials-value",
    help="Test custom credentials, composed of name and value.",
    required=False,
    multiple=True,
)
@click.option(
    "--email-2fa-sender-email-address",
    help="Email 2FA sender email address.",
    required=False,
    multiple=True,
)
@click.option(
    "--email-2fa-email-address",
    help="Email 2FA email address.",
    required=False,
    multiple=True,
)
@click.option(
    "--email-2fa-password",
    help="Email 2FA password.",
    required=False,
    multiple=True,
)
@click.option(
    "--sms-2fa-sender",
    help="SMS 2FA sender.",
    required=False,
    multiple=True,
)
@click.option(
    "--totp-2fa-seed",
    help="TOTP 2FA seed.",
    required=False,
    multiple=True,
)
@click.option(
    "--sbom",
    "sboms",
    help="Path to sbom file.",
    type=click.File(mode="rb"),
    required=False,
    multiple=True,
    default=[],
)
@click.option(
    "--api-schema",
    help="Path to api schema file.",
    type=click.File(mode="rb"),
    required=False,
    default=None,
)
@click.option(
    "--filtered-url-regexes",
    help="List URLs to exclude.",
    required=False,
    multiple=True,
    default=None,
)
@click.option(
    "--scope-urls-regexes",
    help="List of URLs regexes.",
    required=False,
    multiple=True,
    default=None,
)
@click.option(
    "--proxy",
    "proxy",
    help="Proxy to use if defined.",
    required=False,
    default=None,
)
@click.option(
    "--qps",
    "qps",
    help="Max QPS to use if defined.",
    required=False,
    default=None,
)
@click.option(
    "--source",
    help="CI/CD source.",
    required=False,
    default=None,
)
@click.option(
    "--repository",
    help="Repository name.",
    required=False,
    default=None,
)
@click.option(
    "--pr-number",
    help="Pull request number.",
    required=False,
    default=None,
)
@click.option(
    "--branch",
    help="Branch name.",
    required=False,
    default=None,
)
@click.option(
    "--tokens",
    help="Number of wallet tokens to pay for a deep source code scan.",
    required=False,
    default=None,
    type=int,
)
@click.option(
    "--ai-provider-api-key-id",
    help="ID of an AI provider API key saved in the organisation for a deep source code scan.",
    required=False,
    default=None,
    type=int,
)
@click.option(
    "--max-risk",
    help="Maximum number of risks to report for a deep source code scan paid with an AI provider API key.",
    required=False,
    default=None,
    type=int,
)
@click.option(
    "--ui-prompt-id",
    "ui_prompt_ids",
    help="IDs of existing UI prompts to use during the scan.",
    required=False,
    multiple=True,
    default=[],
    type=int,
)
@click.option(
    "--ui-prompt-name",
    "ui_prompt_names",
    help="Names for UI prompts to create during the scan.",
    required=False,
    multiple=True,
    default=[],
)
@click.option(
    "--ui-prompt-action",
    "ui_prompt_actions",
    help="Actions/scripts for UI prompts to create during the scan.",
    required=False,
    multiple=True,
    default=[],
)
@click.pass_context
def run(
    ctx: click.core.Context,
    scan_profile: str,
    title: Optional[str],
    break_on_risk_rating: Optional[str],
    max_wait_minutes: int,
    log_flavor: str,
    test_credentials_login: Sequence[str],
    test_credentials_password: Sequence[str],
    test_credentials_url: Sequence[str],
    test_credentials_role: Sequence[str],
    test_credentials_name: Sequence[str],
    test_credentials_value: Sequence[str],
    email_2fa_sender_email_address: Sequence[str],
    email_2fa_email_address: Sequence[str],
    email_2fa_password: Sequence[str],
    sms_2fa_sender: Sequence[str],
    totp_2fa_seed: Sequence[str],
    sboms: Sequence[BinaryIO],
    api_schema: Optional[BinaryIO],
    filtered_url_regexes: Sequence[str],
    scope_urls_regexes: Sequence[str],
    proxy: Optional[str],
    qps: Optional[str],
    ui_prompt_ids: Sequence[int],
    ui_prompt_names: Sequence[str],
    ui_prompt_actions: Sequence[str],
    source: str | None = None,
    repository: str | None = None,
    pr_number: str | None = None,
    branch: str | None = None,
    tokens: int | None = None,
    ai_provider_api_key_id: int | None = None,
    max_risk: int | None = None,
) -> None:
    """Start a scan based on a scan profile in the CI.\n"""

    if log_flavor not in CI_LOGGER:
        CI_LOGGER["console"]().error(
            f"log_flavor value {log_flavor} not supported."
            f" Possible options: {CI_LOGGER.keys()}"
        )
        raise click.exceptions.Exit(2)

    ci_logger = CI_LOGGER[log_flavor]()

    if len(test_credentials_login) != len(test_credentials_password):
        ci_logger.error("Login and password credentials are not matching count.")
        raise click.exceptions.Exit(2)

    if len(test_credentials_name) != len(test_credentials_value):
        ci_logger.error("Name and value credentials are not matching count.")
        raise click.exceptions.Exit(2)

    if len(email_2fa_sender_email_address) != len(email_2fa_email_address) or len(
        email_2fa_sender_email_address
    ) != len(email_2fa_password):
        ci_logger.error("Email 2FA credentials are not matching count.")
        raise click.exceptions.Exit(2)

    if len(ui_prompt_names) != len(ui_prompt_actions):
        ci_logger.error("UI prompt names and actions are not matching count.")
        raise click.exceptions.Exit(2)

    if not ctx.obj.get("api_key"):
        ci_logger.error("API key not not provided.")
        raise click.exceptions.Exit(2)

    if scan_profile in scan_create_api.SCAN_PROFILES:
        ctx.obj["scan_profile"] = scan_create_api.SCAN_PROFILES[scan_profile]
    else:
        ci_logger.error(
            f"Scan profile {scan_profile} not supported. Possible options: {scan_create_api.SCAN_PROFILES.keys()}"
        )
        raise click.exceptions.Exit(2)

    is_repository_command = ctx.invoked_subcommand == "repository"
    has_payment_options = (
        tokens is not None or ai_provider_api_key_id is not None or max_risk is not None
    )
    if scan_profile in REPOSITORY_ONLY_SCAN_PROFILES and is_repository_command is False:
        ci_logger.error(
            f"The {scan_profile} profile is only supported for repository assets."
        )
        raise click.exceptions.Exit(2)
    if is_repository_command is True:
        if scan_profile == "source_code_deep_scan":
            _validate_deep_source_code_scan_options(
                tokens, ai_provider_api_key_id, max_risk, ci_logger
            )
        elif has_payment_options is True:
            ci_logger.error(
                "The --tokens, --ai-provider-api-key-id and --max-risk options are only supported with --scan-profile=source_code_deep_scan."
            )
            raise click.exceptions.Exit(2)
    elif has_payment_options is True:
        ci_logger.error(
            "The --tokens, --ai-provider-api-key-id and --max-risk options are only supported for repository assets."
        )
        raise click.exceptions.Exit(2)

    ctx.obj["title"] = title
    ctx.obj["break_on_risk_rating"] = break_on_risk_rating
    ctx.obj["max_wait_minutes"] = max_wait_minutes
    ctx.obj["ci_logger"] = ci_logger
    ctx.obj["test_credentials"] = {
        "test_credentials_login": test_credentials_login,
        "test_credentials_password": test_credentials_password,
        "test_credentials_url": test_credentials_url,
        "test_credentials_role": test_credentials_role,
        "test_credentials_name": test_credentials_name,
        "test_credentials_value": test_credentials_value,
        "email_2fa_sender_email_address": email_2fa_sender_email_address,
        "email_2fa_email_address": email_2fa_email_address,
        "email_2fa_password": email_2fa_password,
        "sms_2fa_sender": sms_2fa_sender,
        "totp_2fa_seed": totp_2fa_seed,
    }
    ctx.obj["sboms"] = sboms
    ctx.obj["api_schema"] = api_schema
    ctx.obj["filtered_url_regexes"] = filtered_url_regexes
    ctx.obj["scope_urls_regexes"] = scope_urls_regexes
    ctx.obj["proxy"] = proxy
    ctx.obj["qps"] = qps
    ctx.obj["source"] = source
    ctx.obj["repository"] = repository
    ctx.obj["pr_number"] = pr_number
    ctx.obj["branch"] = branch
    ctx.obj["tokens"] = tokens
    ctx.obj["ai_provider_api_key_id"] = ai_provider_api_key_id
    ctx.obj["max_risk"] = max_risk
    ctx.obj["ui_prompt_ids"] = ui_prompt_ids
    ctx.obj["ui_prompt_names"] = ui_prompt_names
    ctx.obj["ui_prompt_actions"] = ui_prompt_actions


def _validate_deep_source_code_scan_options(
    tokens: int | None,
    ai_provider_api_key_id: int | None,
    max_risk: int | None,
    ci_logger: logger.Logger,
) -> None:
    """Check the payment options required by a deep source code scan."""
    if tokens is not None and ai_provider_api_key_id is not None:
        ci_logger.error(
            "Choose either --tokens or --ai-provider-api-key-id with --max-risk, not both."
        )
        raise click.exceptions.Exit(2)
    if tokens is not None and max_risk is not None:
        ci_logger.error("--max-risk can only be used with --ai-provider-api-key-id.")
        raise click.exceptions.Exit(2)
    if tokens is None and ai_provider_api_key_id is None:
        ci_logger.error(
            "A deep source code scan requires --tokens, or --ai-provider-api-key-id with --max-risk."
        )
        raise click.exceptions.Exit(2)
    if ai_provider_api_key_id is not None and max_risk is None:
        ci_logger.error("--max-risk is required with --ai-provider-api-key-id.")
        raise click.exceptions.Exit(2)
    if tokens is not None and tokens <= 0:
        ci_logger.error("--tokens must be a positive integer.")
        raise click.exceptions.Exit(2)
    if ai_provider_api_key_id is not None and ai_provider_api_key_id <= 0:
        ci_logger.error("--ai-provider-api-key-id must be a positive integer.")
        raise click.exceptions.Exit(2)
    if max_risk is not None and max_risk <= 0:
        ci_logger.error("--max-risk must be a positive integer.")
        raise click.exceptions.Exit(2)


def apply_break_scan_risk_rating(
    break_on_risk_rating: str,
    scan_id: int | str,
    max_wait_minutes: int,
    runner: authenticated_runner.AuthenticatedAPIRunner,
    ci_logger: logger.Logger,
) -> None:
    """Wait for the scan to finish and raise an exception if its risk is higher than the defined value."""
    if risk_rating.RiskRating.has_value(break_on_risk_rating.upper()):
        # run the check on a separate process and join it with a timeout. An exception is raised after the timeout.
        check_scan_process = multiprocessing.Process(
            target=_check_scan_periodically, args=(runner, scan_id)
        )
        check_scan_process.start()
        check_scan_process.join(int(max_wait_minutes) * MINUTE)

        if check_scan_process.is_alive():
            check_scan_process.kill()
            check_scan_process.join()
            _handle_scan_timeout(runner, scan_id, break_on_risk_rating, ci_logger)

        scan_result = runner.execute(scan_info_api.ScanInfoAPIRequest(scan_id=scan_id))
        scan_progress = scan_result["data"]["scan"]["progress"]
        if scan_progress == SCAN_PROGRESS_DONE:
            scan_risk_rating = scan_result["data"]["scan"]["riskRating"]
            _check_scan_risk_rating(scan_risk_rating, break_on_risk_rating, ci_logger)
        elif scan_progress in (SCAN_PROGRESS_ERROR, SCAN_PROGRESS_STOPPED):
            ci_logger.error(
                f"The scan ended with status {scan_progress} before completing."
            )
            raise click.exceptions.Exit(2)
        else:
            ci_logger.error(
                f"The scan did not complete, its status is {scan_progress}."
            )
            raise click.exceptions.Exit(2)
    else:
        ci_logger.error(
            f"Incorrect risk rating value {break_on_risk_rating}. "
            f"It should be one of {', '.join(risk_rating.RiskRating.values())}"
        )
        raise click.exceptions.Exit(2)


def _check_scan_periodically(
    runner: authenticated_runner.AuthenticatedAPIRunner, scan_id: int | str
) -> None:
    """Retrieve the scan progress using the API and wait until the scan is done, errored or stopped."""
    scan_finished = False
    while scan_finished is False:
        scan_result = runner.execute(scan_info_api.ScanInfoAPIRequest(scan_id=scan_id))
        scan_progress = scan_result["data"]["scan"]["progress"]
        if scan_progress in SCAN_PROGRESS_FINISHED:
            scan_finished = True
        time.sleep(SLEEP_CHECKS)


def _check_scan_risk_rating(
    scan_risk_rating: str, break_on_risk_rating: str, ci_logger: logger.Logger
) -> None:
    """Compare the scan risk and raise an exception if the scan risk is higher than the defined value"""
    if _is_scan_risk_rating_higher(scan_risk_rating, break_on_risk_rating):
        ci_logger.error(f"The scan risk rating is {scan_risk_rating}.")
        raise click.exceptions.Exit(2)
    else:
        ci_logger.info(f"Scan done with risk rating {scan_risk_rating}.")


def _is_scan_risk_rating_higher(
    scan_risk_rating: str, break_on_risk_rating: str
) -> bool:
    """Returns a boolean of the scan risk Comparison with the defined break value"""
    return (
        scan_risk_rating.upper() in risk_rating.RATINGS_ORDER
        and risk_rating.RATINGS_ORDER[scan_risk_rating.upper()]
        < risk_rating.RATINGS_ORDER[break_on_risk_rating.upper()]
    )


def _handle_scan_timeout(
    runner: authenticated_runner.AuthenticatedAPIRunner,
    scan_id: int | str,
    break_on_risk_rating: str,
    ci_logger: logger.Logger,
) -> None:
    """when the scan triggers a timeout, we check if the scan has started and if the risk rating is higher
    than the defined break value. In this case we report the risk rating, and we exit code 2
    otherwise we raise the timeout exception
    """
    scan_result = runner.execute(scan_info_api.ScanInfoAPIRequest(scan_id=scan_id))
    if scan_result["data"]["scan"]["progress"] in SCAN_PROGRESS_FINISHED:
        return
    if scan_result["data"]["scan"]["progress"] != SCAN_PROGRESS_NOT_STARTED:
        scan_risk_rating = scan_result["data"]["scan"]["riskRating"]
        if scan_risk_rating is not None and _is_scan_risk_rating_higher(
            scan_risk_rating, break_on_risk_rating
        ):
            ci_logger.error(f"The scan risk rating is {scan_risk_rating}.")
            raise click.exceptions.Exit(2)
    raise TimeoutError()
