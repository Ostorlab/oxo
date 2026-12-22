"""Scanner module that run scanner command in daemon mode."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import sys
import threading
import time
from collections.abc import Callable
from typing import Any
from typing import NoReturn
from typing import cast

import click

from ostorlab.cli import types as cli_types

try:
    from google.api_core import exceptions as google_api_exceptions
    from google.auth import exceptions as google_auth_exceptions
    from google.cloud import logging as gcp_logging
    from google.cloud.logging import handlers as gcp_logging_handlers
    from google.oauth2 import service_account
except ImportError:
    _GCP_LOGGING_AVAILABLE = False
else:
    _GCP_LOGGING_AVAILABLE = True

import httpx

from ostorlab import configuration_manager as config_manager
from ostorlab.apis import scanner_config
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as api_runner
from ostorlab.cli import console as cli_console
from ostorlab.cli import input_validators
from ostorlab.cli.rootcli import rootcli
from ostorlab.doctor import check as doctor_check
from ostorlab.doctor import doctor
from ostorlab.runtimes import definitions
from ostorlab.scanner import scan_handler
from ostorlab.utils import ip
from ostorlab.utils import scanner_state_reporter

console = cli_console.Console()

logger = logging.getLogger(__name__)

WAIT_CAPTURE_INTERVAL = 300
DEFAULT_SCANNER_LOG_FILE = "~/.ostorlab/scanner.log"
DEFAULT_SCANNER_LOG_LEVEL = "INFO"
SCANNER_FILE_HANDLER_NAME = "ostorlab-scanner-file"
SCANNER_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def _configure_file_logging(
    log_file: str | None, log_level: int = logging.INFO
) -> logging.FileHandler | None:
    """Persist scanner logs to a file when requested.

    Returns:
        The handler writing the scanner logs, the existing one if already set up, None when no file is requested.
    """
    if log_file is None:
        return None

    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        if handler.name == SCANNER_FILE_HANDLER_NAME:
            return cast(logging.FileHandler, handler)

    log_file_path = os.path.abspath(os.path.expanduser(log_file))
    os.makedirs(os.path.dirname(log_file_path), exist_ok=True)

    file_handler = logging.FileHandler(log_file_path)
    file_handler.name = SCANNER_FILE_HANDLER_NAME
    file_handler.setLevel(log_level)
    file_handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)s [%(process)d] %(name)s: %(message)s"
        )
    )
    root_logger.addHandler(file_handler)
    if root_logger.level > log_level:
        root_logger.setLevel(log_level)
    logger.info("Persisting on-prem scanner logs to %s.", log_file_path)
    return file_handler


def _fetch_scan_logging_credential(
    api_key: str, scanner_id: str, api_url: str | None = None
) -> str | None:
    """Fetch the GCP Cloud Logging service account credential from the scanner configuration.

    Used when the scanner runs with an API key but no explicit GCP logging credential: the
    credential, carried by the scanner configuration, lets the scanner and its agents ship
    their logs to GCP. Failures are logged and swallowed so that logging stays best-effort
    and never blocks the scan.

    Args:
        api_key: The API key.
        scanner_id: The scanner identifier.
        api_url: The Ostorlab API GraphQL endpoint, None for the default one.

    Returns:
        The service account JSON as a string, or None when it could not be fetched.
    """
    try:
        runner = authenticated_runner.AuthenticatedAPIRunner(
            api_key=api_key, endpoint=api_url
        )
        response = runner.execute(
            scanner_config.ScannerConfigAPIRequest(scanner_id=scanner_id)
        )
    except (api_runner.Error, httpx.HTTPError, ValueError) as e:
        logger.warning("Could not fetch the scan logging credential: %s", e)
        return None
    data = response.get("data") or {}
    scanners = (data.get("scanners") or {}).get("scanners") or []
    if len(scanners) == 0:
        return None
    config = scanners[0].get("config") or {}
    credential = config.get("loggingCredential")
    if credential is None:
        return None
    return cast(str, credential)


def _configure_gcp_logging(gcp_logging_credential: str | None, scanner_id: str) -> None:
    """Attach a labeled Cloud Logging handler to the calling process.

    The root CLI already sets up Cloud Logging, but its background transport thread does not survive the fork
    performed to run in the background, so the scanner sets up its own handler.
    """
    if gcp_logging_credential is None:
        return

    if _GCP_LOGGING_AVAILABLE is False:
        logger.error(
            "Could not import Google Cloud Logging, install it with `pip install 'ostorlab[google-cloud-logging]'"
        )
        return

    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        if isinstance(handler, gcp_logging_handlers.CloudLoggingHandler):
            root_logger.removeHandler(handler)

    try:
        credentials = cast(
            Callable[[dict[str, Any]], object],
            service_account.Credentials.from_service_account_info,
        )(json.loads(gcp_logging_credential))
        # The gRPC channel opened before the fork does not survive it, and reusing it silently drops every
        # record, so the scanner ships over HTTP instead.
        client = cast(cli_types.CloudLoggingClientFactory, gcp_logging.Client)(
            credentials=credentials, _use_grpc=False
        )
        client.setup_logging(
            labels={
                "scanner_id": scanner_id,
                "hostname": socket.gethostname(),
                "pid": str(os.getpid()),
            }
        )
    except (
        ValueError,
        google_auth_exceptions.GoogleAuthError,
        google_api_exceptions.GoogleAPIError,
    ):
        logger.exception(
            "Could not configure Cloud Logging, scanner logs will only be persisted locally."
        )
        return

    logger.info("Cloud Logging configured for scanner %s.", scanner_id)


def _start_periodic_persist_state(
    state_reporter: scanner_state_reporter.ScannerStateReporter,
    api_key: str | None = None,
    api_url: str | None = None,
    scanner_url: str | None = None,
) -> NoReturn:
    # Runs in this background thread so that a slow check never delays the scan loop.
    try:
        _run_doctor_at_start(
            state_reporter, api_key=api_key, api_url=api_url, scanner_url=scanner_url
        )
    except Exception:
        logger.exception("The doctor could not run, the scanner goes on without it.")
    while True:
        try:
            state_reporter.report()
            logger.debug("Reporting the scanner state.")
        except Exception:
            logger.exception("Failed to report scanner state, will retry.")
        time.sleep(WAIT_CAPTURE_INTERVAL)


@rootcli.command()
@click.option("--scanner-id", help="The scanner identifier.", required=True)
@click.option("--daemon/--no-daemon", help="Run in daemon mode.", default=True)
@click.option(
    "--persist-logs",
    help="Persist on-prem scanner logs to a log file.",
    is_flag=True,
    flag_value=True,
    default=True,
)
@click.option(
    "--log-file",
    help="Path to the scanner log file used with --persist-logs.",
    default=DEFAULT_SCANNER_LOG_FILE,
    show_default=True,
)
@click.option(
    "--log-level",
    help="Scanner log file verbosity used with --persist-logs.",
    type=click.Choice(SCANNER_LOG_LEVELS, case_sensitive=False),
    default=DEFAULT_SCANNER_LOG_LEVEL,
    show_default=True,
)
@click.option(
    "--parallel",
    help="Number of scans to run in parallel.",
    default=1,
    type=click.IntRange(1, None),
)
@click.option(
    "--snapshot-bucket",
    help="Bucket storing the snapshots of paused scans. Requires --snapshot-service-account; "
    "without both, the scans of this scanner cannot be paused or resumed.",
    required=False,
)
@click.option(
    "--snapshot-service-account",
    help="Path of the JSON key of a service account allowed to read and write objects in the snapshot bucket.",
    type=click.Path(exists=True, dir_okay=False),
    required=False,
)
@click.option(
    "--api-url",
    help="Ostorlab API GraphQL endpoint. Defaults to https://api.ostorlab.co/apis/graphql.",
    required=False,
    callback=input_validators.validate_endpoint_url,
)
@click.option(
    "--scanner-url",
    help="Ostorlab scanner GraphQL endpoint. Defaults to https://scanner.ostorlab.co/orchestrator/graphql.",
    required=False,
    callback=input_validators.validate_endpoint_url,
)
@click.pass_context
def scanner(
    ctx: click.core.Context,
    daemon: bool,
    scanner_id: str,
    persist_logs: bool,
    log_file: str,
    log_level: str,
    parallel: int,
    snapshot_bucket: str | None,
    snapshot_service_account: str | None,
    api_url: str | None = None,
    scanner_url: str | None = None,
) -> None:
    """Oxo scanner enables running custom instances of scanners.
    Scanner polls the API to receive start scan messages.\n
    """
    if sys.platform != "linux" and sys.platform != "darwin":
        console.error("oxo scanner sub-command is only supported on Unix systems.")
        raise click.exceptions.Exit(2)

    api_key = config_manager.ConfigurationManager().api_key or ctx.obj.get("api_key")
    gcp_logging_credential = ctx.obj.get("gcp_logging_credential")
    if gcp_logging_credential is None and api_key is not None:
        gcp_logging_credential = _fetch_scan_logging_credential(
            api_key=api_key, scanner_id=scanner_id, api_url=api_url
        )
    snapshot_settings = _load_snapshot_settings(
        snapshot_bucket, snapshot_service_account
    )
    scanner_log_file = log_file if persist_logs is True else None
    scanner_log_level = logging.getLevelNamesMapping()[log_level.upper()]
    file_handler = _configure_file_logging(
        log_file=scanner_log_file, log_level=scanner_log_level
    )

    # The import is done for Windows compatibility.
    import daemon as dm

    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id=scanner_id,
        hostname=socket.gethostname(),
        ip=ip.get_ip(),
        reporting_engine_api_key=api_key,
        api_url=api_url,
    )
    preserved_files = [] if file_handler is None else [file_handler.stream]
    run_context: contextlib.AbstractContextManager[object] = (
        dm.DaemonContext(files_preserve=preserved_files)
        if daemon is True
        else contextlib.nullcontext()
    )
    with run_context:
        start_scanner(
            api_key=api_key,
            scanner_id=scanner_id,
            state_reporter=state_reporter,
            log_file=scanner_log_file,
            log_level=scanner_log_level,
            gcp_logging_credential=gcp_logging_credential,
            max_concurrent_scans=parallel,
            snapshot_settings=snapshot_settings,
            api_url=api_url,
            scanner_url=scanner_url,
            auto_update=ctx.obj.get("auto_update") is True,
        )


def _load_snapshot_settings(
    snapshot_bucket: str | None, snapshot_service_account: str | None
) -> definitions.SnapshotSettings | None:
    """Snapshot storage of the scanner, None when its scans cannot be paused or resumed."""
    if snapshot_bucket is None and snapshot_service_account is None:
        return None
    if snapshot_bucket is None or snapshot_service_account is None:
        console.error(
            "--snapshot-bucket and --snapshot-service-account must be set together."
        )
        raise click.exceptions.Exit(2)
    with open(snapshot_service_account, "rb") as service_account_file:
        return definitions.SnapshotSettings(
            bucket=snapshot_bucket, service_account=service_account_file.read()
        )


def _run_doctor_at_start(
    state_reporter: scanner_state_reporter.ScannerStateReporter,
    api_key: str | None,
    api_url: str | None,
    scanner_url: str | None = None,
) -> None:
    """Check the machine when the scanner starts, log what is wrong and send the results with the states.

    Report only: a problem found here never stops the scanner from taking scans.
    """
    results = doctor.run_checks(
        doctor_check.Context(
            api_key=api_key,
            scanner_id=state_reporter.scanner_id,
            api_url=api_url,
            scanner_url=scanner_url,
        )
    )
    state_reporter.doctor_results = [result.to_dict() for result in results]
    for result in results:
        if result.status == doctor_check.Status.OK:
            logger.info("Doctor: %s: %s.", result.name, result.summary)
        elif result.fix is None:
            logger.warning("Doctor: %s: %s.", result.name, result.summary)
        else:
            logger.warning(
                "Doctor: %s: %s. Fix: %s", result.name, result.summary, result.fix
            )


def start_scanner(
    api_key: str | None,
    scanner_id: str,
    state_reporter: scanner_state_reporter.ScannerStateReporter,
    log_file: str | None = None,
    log_level: int = logging.INFO,
    gcp_logging_credential: str | None = None,
    max_concurrent_scans: int = 1,
    snapshot_settings: definitions.SnapshotSettings | None = None,
    api_url: str | None = None,
    scanner_url: str | None = None,
    auto_update: bool = False,
) -> None:
    """Run the API polling loop reserving and starting scans.

    Args:
        api_key: The api key to login to the platform.
        scanner_id: The id of the scanner.
        state_reporter: instance responsible for reporting the scanner state.
        log_file: Optional path to persist scanner logs.
        log_level: Logging level used for persisted scanner logs.
        gcp_logging_credential: GCP Logging JSON credentials for agent containers.
        max_concurrent_scans: Number of universes the host may run at once.
        snapshot_settings: Snapshot storage of the paused scans, None when scans cannot be paused or resumed.
        api_url: Ostorlab API GraphQL endpoint, None for the default one.
        scanner_url: Ostorlab scanner GraphQL endpoint, None for the default one.
        auto_update: Whether to update to the latest ostorlab version (oxo tool) on PyPI.
    """
    _configure_file_logging(log_file, log_level)
    _configure_gcp_logging(gcp_logging_credential, scanner_id)
    if api_key is None:
        logger.error("No api key provided.")

    persist_thread = threading.Thread(
        target=_start_periodic_persist_state,
        args=(state_reporter, api_key, api_url, scanner_url),
        daemon=True,
    )
    persist_thread.start()

    scan_handler.start_scan_loop(
        api_key=api_key,
        scanner_id=scanner_id,
        state_reporter=state_reporter,
        gcp_logging_credential=gcp_logging_credential,
        max_concurrent_scans=max_concurrent_scans,
        snapshot_settings=snapshot_settings,
        api_url=api_url,
        scanner_url=scanner_url,
        auto_update=auto_update,
    )
