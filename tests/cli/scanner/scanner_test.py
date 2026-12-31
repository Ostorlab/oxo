"""Unit tests for the ostorlab scanner subcommand."""

import inspect
import logging
import os
import pathlib
import sys
from typing import Any
from typing import Optional
from typing import TypedDict
from typing import Unpack
from typing import cast

import httpx
import pytest
import requests
from click import testing as click_testing
from docker import errors as docker_errors
from google.cloud import logging as gcp_logging
from google.cloud.logging import handlers as gcp_logging_handlers
from pytest_mock import plugin

from ostorlab import auto_updater
from ostorlab.apis.runners import runner as api_runner
from ostorlab.cli import rootcli
from ostorlab.cli.scanner import scanner as scanner_cli
from ostorlab.runtimes import definitions

pytestmark = pytest.mark.usefixtures("unreachable_docker")

_FETCH_RUNNER_TARGET = (
    "ostorlab.cli.scanner.scanner.authenticated_runner.AuthenticatedAPIRunner"
)


def _remove_scanner_file_handlers() -> None:
    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        if handler.name == scanner_cli.SCANNER_FILE_HANDLER_NAME:
            root_logger.removeHandler(handler)
            handler.close()


class _ScannerOptions(TypedDict, total=False):
    log_file: Optional[str]
    log_level: int
    gcp_logging_credential: Optional[str]
    max_concurrent_scans: int


def _start_scanner_sync(
    mocker: plugin.MockerFixture, **kwargs: Unpack[_ScannerOptions]
) -> None:
    mocker.patch("ostorlab.cli.scanner.scanner.scan_handler.start_scan_loop")

    scanner_cli.start_scanner(
        api_key=None,
        scanner_id="11226DS",
        state_reporter=mocker.Mock(),
        **kwargs,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenDaemonCommandIsProvided_runsBackground(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    """The scanner runs in the daemonized process, after it detached, so nothing is left waiting on it."""
    calls = mocker.Mock()
    daemon_context_open = mocker.patch("daemon.DaemonContext.open", return_value=None)
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    calls.attach_mock(daemon_context_open, "daemon_context_open")
    calls.attach_mock(start_scanner_mock, "start_scanner")
    runner_mock = mocker.patch(_FETCH_RUNNER_TARGET)
    runner_mock.return_value.execute.return_value = {
        "data": {"scanners": {"scanners": []}}
    }
    runner = click_testing.CliRunner()
    try:
        runner.invoke(
            rootcli.rootcli,
            [
                "--api-key",
                "test",
                "scanner",
                "--daemon",
                "--scanner-id",
                "11226",
                "--log-file",
                str(tmp_path / "scanner.log"),
            ],
        )
    finally:
        _remove_scanner_file_handlers()

    assert [call[0] for call in calls.mock_calls] == [
        "daemon_context_open",
        "start_scanner",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenDaemonCommandIsProvided_keepsTheLogFileOpenInTheDaemon(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    """The log file is opened before detaching, so the daemon must keep it open for the early and later logs."""
    daemon_context_mock = mocker.patch("daemon.DaemonContext")
    mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    runner_mock = mocker.patch(_FETCH_RUNNER_TARGET)
    runner_mock.return_value.execute.return_value = {
        "data": {"scanners": {"scanners": []}}
    }
    log_file = tmp_path / "scanner.log"

    try:
        result = click_testing.CliRunner().invoke(
            rootcli.rootcli,
            [
                "--api-key",
                "test",
                "scanner",
                "--daemon",
                "--scanner-id",
                "11226",
                "--log-file",
                str(log_file),
            ],
        )
        scanner_handler = next(
            handler
            for handler in logging.getLogger().handlers
            if handler.name == scanner_cli.SCANNER_FILE_HANDLER_NAME
        )
        assert result.exit_code == 0, result.output
        assert daemon_context_mock.call_args.kwargs["files_preserve"] == [
            cast(logging.FileHandler, scanner_handler).stream
        ]
        assert "Persisting on-prem scanner logs" in log_file.read_text()
    finally:
        _remove_scanner_file_handlers()


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testStartScanner_whenLogFileIsAlreadyOpenAndDirectoryChanged_keepsWritingToIt(
    mocker: plugin.MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The daemon moves to the root directory after the log file is opened, so a relative path must not be resolved again."""
    mocker.patch("ostorlab.cli.scanner.scanner.scan_handler.start_scan_loop")
    launch_directory = tmp_path / "launch"
    launch_directory.mkdir()
    daemon_directory = tmp_path / "daemon"
    daemon_directory.mkdir()
    (daemon_directory / "logs").write_text("a file where the log directory would go")
    _remove_scanner_file_handlers()

    try:
        monkeypatch.chdir(launch_directory)
        scanner_cli.start_scanner(
            api_key=None,
            scanner_id="11226DS",
            state_reporter=mocker.Mock(),
            log_file="logs/scanner.log",
        )
        monkeypatch.chdir(daemon_directory)
        scanner_cli.start_scanner(
            api_key=None,
            scanner_id="11226DS",
            state_reporter=mocker.Mock(),
            log_file="logs/scanner.log",
        )
        logging.getLogger("ostorlab").warning("written after the directory changed")
        scanner_handlers = [
            handler
            for handler in logging.getLogger().handlers
            if handler.name == scanner_cli.SCANNER_FILE_HANDLER_NAME
        ]
        for handler in scanner_handlers:
            handler.flush()
        assert len(scanner_handlers) == 1
        assert (
            "written after the directory changed"
            in (launch_directory / "logs" / "scanner.log").read_text()
        )
    finally:
        _remove_scanner_file_handlers()


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenDaemonCommandIsDisabled_runsConnection(
    mocker: plugin.MockerFixture,
) -> None:
    """Run CLI with --no-daemon command."""
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    runner = click_testing.CliRunner()
    runner.invoke(
        rootcli.rootcli,
        ["scanner", "--no-daemon", "--scanner-id", "11226DS"],
    )

    assert start_scanner_mock.call_count == 1


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenApiKeyProvided_passesItToStateReporter(
    mocker: plugin.MockerFixture,
) -> None:
    """The state reporter must authenticate RE requests with the CLI API key."""
    mocker.patch.object(scanner_cli, "_configure_file_logging")
    runner_mock = mocker.patch(_FETCH_RUNNER_TARGET)
    runner_mock.return_value.execute.return_value = {
        "data": {"scanners": {"scanners": []}}
    }
    mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    state_reporter_mock = mocker.patch(
        "ostorlab.cli.scanner.scanner.scanner_state_reporter.ScannerStateReporter"
    )

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        [
            "--api-key",
            "reporting-engine-api-key",
            "scanner",
            "--no-daemon",
            "--scanner-id",
            "11226DS",
        ],
    )

    assert result.exit_code == 0
    state_reporter_mock.assert_called_once_with(
        scanner_id="11226DS",
        hostname=mocker.ANY,
        ip=mocker.ANY,
        reporting_engine_api_key="reporting-engine-api-key",
        api_url=None,
    )


def _report_scanner_ip(mocker: plugin.MockerFixture) -> str:
    """The IP address the scanner command gives to the state reporter, on a host name resolving to 10.0.1.5."""
    mocker.patch("socket.gethostbyname", return_value="10.0.1.5")
    mocker.patch.object(scanner_cli, "_configure_file_logging")
    mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    state_reporter_mock = mocker.patch(
        "ostorlab.cli.scanner.scanner.scanner_state_reporter.ScannerStateReporter"
    )

    click_testing.CliRunner().invoke(
        rootcli.rootcli,
        ["scanner", "--no-daemon", "--scanner-id", "11226DS"],
    )

    return cast(str, state_reporter_mock.call_args.kwargs["ip"])


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenDockerIsInASwarm_reportsTheNodeAddress(
    mocker: plugin.MockerFixture,
) -> None:
    """In a container, the host name resolves to the container, the swarm knows the address of the machine."""
    docker_mock = mocker.patch("docker.from_env")
    docker_mock.return_value.info.return_value = {"Swarm": {"NodeAddr": "192.168.1.20"}}

    assert _report_scanner_ip(mocker) == "192.168.1.20"


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenDockerIsNotInASwarm_reportsTheHostNameAddress(
    mocker: plugin.MockerFixture,
) -> None:
    """Docker reports an empty node address outside a swarm."""
    docker_mock = mocker.patch("docker.from_env")
    docker_mock.return_value.info.return_value = {
        "Swarm": {"LocalNodeState": "inactive", "NodeAddr": ""}
    }

    assert _report_scanner_ip(mocker) == "10.0.1.5"


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenDockerClientCannotBeCreated_reportsTheHostNameAddress(
    mocker: plugin.MockerFixture,
) -> None:
    """The Docker client connects to the daemon when it is created."""
    mocker.patch("docker.from_env", side_effect=docker_errors.DockerException())

    assert _report_scanner_ip(mocker) == "10.0.1.5"


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
@pytest.mark.parametrize(
    "error",
    [docker_errors.DockerException(), requests.exceptions.ConnectionError()],
)
def testScannerCommandInvocation_whenDockerIsUnreachable_reportsTheHostNameAddress(
    mocker: plugin.MockerFixture, error: Exception
) -> None:
    """The scanner starts when the Docker daemon does not answer."""
    docker_mock = mocker.patch("docker.from_env")
    docker_mock.return_value.info.side_effect = error

    assert _report_scanner_ip(mocker) == "10.0.1.5"


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
@pytest.mark.parametrize("node_address", ["127.0.0.1", "0.0.0.0", "node-1", None])
def testScannerCommandInvocation_whenNodeAddressIsNotUsable_reportsTheHostNameAddress(
    mocker: plugin.MockerFixture, node_address: str | None
) -> None:
    """The scanner starts when the swarm has no address that identifies the machine."""
    docker_mock = mocker.patch("docker.from_env")
    docker_mock.return_value.info.return_value = {"Swarm": {"NodeAddr": node_address}}

    assert _report_scanner_ip(mocker) == "10.0.1.5"


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenGcpCredentialProvided_forwardsItToScanner(
    mocker: plugin.MockerFixture,
) -> None:
    """Forward GCP logging credentials to the scanner."""
    mocker.patch.object(scanner_cli, "_configure_file_logging")
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    mocker.patch(
        "ostorlab.cli.rootcli.open",
        mocker.mock_open(read_data='{"project_id": "test-project"}'),
    )
    mocker.patch("google.oauth2.service_account.Credentials.from_service_account_info")
    mocker.patch("google.cloud.logging.Client")

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        [
            "--gcp-logging-credential",
            __file__,
            "scanner",
            "--no-daemon",
            "--scanner-id",
            "11226DS",
        ],
    )

    assert result.exit_code == 0
    scanner_kwargs = start_scanner_mock.call_args.kwargs
    assert scanner_kwargs["gcp_logging_credential"] == '{"project_id": "test-project"}'


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenParallelScanNumberIsGiven_runsScannerWithThatLimit(
    mocker: plugin.MockerFixture,
) -> None:
    """The scanner runs once, in the command process, with the parallel scan number as its limit."""
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        ["scanner", "--no-daemon", "--scanner-id", "11226DS", "--parallel", "42"],
    )

    assert result.exit_code == 0, result.output
    assert start_scanner_mock.call_count == 1
    assert start_scanner_mock.call_args.kwargs["max_concurrent_scans"] == 42


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
@pytest.mark.parametrize(
    ("flags", "auto_update"),
    [([], False), (["--auto-update"], True), (["--no-auto-update"], False)],
)
def testScannerCommandInvocation_whenAutoUpdateFlagIsGiven_forwardsItToScanner(
    mocker: plugin.MockerFixture, flags: list[str], auto_update: bool
) -> None:
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value=None
    )

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        [*flags, "scanner", "--no-daemon", "--scanner-id", "11226DS"],
    )

    assert result.exit_code == 0, result.output
    assert start_scanner_mock.call_args.kwargs["auto_update"] is auto_update


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenAutoUpdateIsSet_updatesBeforeStartingTheScanner(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    calls = mocker.Mock()
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value=None
    )
    calls.attach_mock(get_update_mock, "get_available_update")
    calls.attach_mock(start_scanner_mock, "start_scanner")

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        ["--auto-update", "scanner", "--no-daemon", "--scanner-id", "11226DS"],
    )

    assert result.exit_code == 0, result.output
    assert [call[0] for call in calls.mock_calls] == [
        "get_available_update",
        "start_scanner",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenSnapshotStorageProvided_forwardsItToScanner(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    """The snapshot bucket and service account key reach the scanner."""
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    service_account_file = tmp_path / "service_account.json"
    service_account_file.write_bytes(b'{"type": "service_account"}')

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        [
            "scanner",
            "--no-daemon",
            "--scanner-id",
            "11226DS",
            "--snapshot-bucket",
            "scan-snapshots",
            "--snapshot-service-account",
            str(service_account_file),
        ],
    )

    assert result.exit_code == 0
    scanner_kwargs = start_scanner_mock.call_args.kwargs
    assert scanner_kwargs["snapshot_settings"] == definitions.SnapshotSettings(
        bucket="scan-snapshots", service_account=b'{"type": "service_account"}'
    )


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenNoSnapshotStorage_forwardsNone(
    mocker: plugin.MockerFixture,
) -> None:
    """A scanner without snapshot storage runs scans that cannot be paused."""
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli, ["scanner", "--no-daemon", "--scanner-id", "11226DS"]
    )

    assert result.exit_code == 0
    assert start_scanner_mock.call_args.kwargs["snapshot_settings"] is None


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenOnlySnapshotBucketProvided_exitsWithError(
    mocker: plugin.MockerFixture,
) -> None:
    """The snapshot bucket is useless without its service account."""
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        [
            "scanner",
            "--no-daemon",
            "--scanner-id",
            "11226DS",
            "--snapshot-bucket",
            "scan-snapshots",
        ],
    )

    assert result.exit_code == 2
    assert start_scanner_mock.call_count == 0


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenParallelScanNumberIsNegative_shouldExistAndShowHelpMessage(
    mocker: plugin.MockerFixture,
) -> None:
    """Ensure scanner sub-command handles the case where the number of parallel scans is negative."""
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    runner = click_testing.CliRunner()
    result = runner.invoke(
        rootcli.rootcli,
        ["scanner", "--no-daemon", "--scanner-id", "11226DS", "--parallel", "-42"],
    )

    assert start_scanner_mock.call_count == 0
    assert result.exit_code == 2
    assert (
        "Invalid value for '--parallel': -42 is not in the range x>=1" in result.output
    )


def testConfigureFileLogging_whenLogFileIsProvided_persistsLogs(
    mocker: plugin.MockerFixture,
    tmp_path: pathlib.Path,
) -> None:
    """Ensure scanner logs can be persisted to a file."""
    _remove_scanner_file_handlers()
    root_logger = logging.getLogger()
    original_level = root_logger.level
    log_file = tmp_path / "scanner.log"

    try:
        _start_scanner_sync(mocker, log_file=str(log_file))
        logging.getLogger().info("scanner log message")
    finally:
        _remove_scanner_file_handlers()
        root_logger.setLevel(original_level)

    assert "scanner log message" in log_file.read_text()


def testConfigureFileLogging_whenDebugLevelIsProvided_persistsDebugLogs(
    mocker: plugin.MockerFixture,
    tmp_path: pathlib.Path,
) -> None:
    """Ensure scanner file logs honor the configured log level."""
    _remove_scanner_file_handlers()
    root_logger = logging.getLogger()
    original_level = root_logger.level
    log_file = tmp_path / "scanner.log"

    try:
        root_logger.setLevel(logging.ERROR)
        _start_scanner_sync(mocker, log_file=str(log_file), log_level=logging.DEBUG)
        logging.getLogger().debug("scanner debug log message")
    finally:
        _remove_scanner_file_handlers()
        root_logger.setLevel(original_level)

    assert "scanner debug log message" in log_file.read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenPersistLogsIsProvided_passesLogFileToScanner(
    mocker: plugin.MockerFixture,
    tmp_path: pathlib.Path,
) -> None:
    """Ensure persisted log file path is passed to the scanner."""
    _remove_scanner_file_handlers()
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    log_file = tmp_path / "scanner.log"

    runner = click_testing.CliRunner()
    try:
        result = runner.invoke(
            rootcli.rootcli,
            [
                "scanner",
                "--no-daemon",
                "--scanner-id",
                "11226DS",
                "--persist-logs",
                "--log-file",
                str(log_file),
            ],
        )
    finally:
        _remove_scanner_file_handlers()

    assert result.exit_code == 0
    assert start_scanner_mock.call_count == 1
    scanner_kwargs = start_scanner_mock.call_args.kwargs
    scanner_log_file = scanner_kwargs["log_file"]
    scanner_log_level = scanner_kwargs["log_level"]
    assert scanner_log_file == str(log_file)
    assert scanner_log_level == logging.INFO


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenLogLevelIsProvided_passesLogLevelToScanner(
    mocker: plugin.MockerFixture,
    tmp_path: pathlib.Path,
) -> None:
    """Ensure persisted scanner logs use the requested verbosity."""
    _remove_scanner_file_handlers()
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    log_file = tmp_path / "scanner.log"

    runner = click_testing.CliRunner()
    try:
        result = runner.invoke(
            rootcli.rootcli,
            [
                "scanner",
                "--no-daemon",
                "--scanner-id",
                "11226DS",
                "--persist-logs",
                "--log-file",
                str(log_file),
                "--log-level",
                "DEBUG",
            ],
        )
    finally:
        _remove_scanner_file_handlers()

    assert result.exit_code == 0
    assert start_scanner_mock.call_count == 1
    scanner_kwargs = start_scanner_mock.call_args.kwargs
    scanner_log_file = scanner_kwargs["log_file"]
    scanner_log_level = scanner_kwargs["log_level"]
    assert scanner_log_file == str(log_file)
    assert scanner_log_level == logging.DEBUG


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testStartScanner_whenGcpCredentialProvided_setsUpLabeledCloudLoggingInScanner(
    mocker: plugin.MockerFixture,
) -> None:
    """The scanner must set up its own Cloud Logging handler since the root CLI's does not survive the daemon fork."""
    mocker.patch("google.oauth2.service_account.Credentials.from_service_account_info")
    client_mock = mocker.patch("google.cloud.logging.Client")

    _start_scanner_sync(mocker, gcp_logging_credential='{"project_id": "test-project"}')

    setup_logging_mock = client_mock.return_value.setup_logging
    assert setup_logging_mock.call_count == 1
    labels = setup_logging_mock.call_args.kwargs["labels"]
    assert labels["scanner_id"] == "11226DS"
    assert labels["pid"] == str(os.getpid())
    assert client_mock.call_args.kwargs["_use_grpc"] is False


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testStartScanner_whenNoGcpCredential_doesNotSetUpCloudLogging(
    mocker: plugin.MockerFixture,
) -> None:
    """No Cloud Logging setup should happen when no credential is passed down to the scanner."""
    client_mock = mocker.patch("google.cloud.logging.Client")

    _start_scanner_sync(mocker, gcp_logging_credential=None)

    assert client_mock.call_count == 0


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testStartScanner_whenInheritedCloudLoggingHandlerExists_removesItBeforeSetup(
    mocker: plugin.MockerFixture,
) -> None:
    """The handler inherited from the forked parent has a dead transport and must be dropped."""
    mocker.patch("google.oauth2.service_account.Credentials.from_service_account_info")
    mocker.patch("google.cloud.logging.Client")
    inherited_handler = gcp_logging_handlers.CloudLoggingHandler(
        mocker.Mock(), transport=mocker.Mock()
    )
    root_logger = logging.getLogger()
    root_logger.addHandler(inherited_handler)

    try:
        _start_scanner_sync(
            mocker, gcp_logging_credential='{"project_id": "test-project"}'
        )
    finally:
        root_logger.removeHandler(inherited_handler)

    assert inherited_handler not in root_logger.handlers


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testStartScanner_whenGcpCredentialIsMalformed_doesNotCrashScanner(
    mocker: plugin.MockerFixture,
) -> None:
    """A bad credential must not stop the scanner before the scan loop starts."""
    start_scan_loop_mock = mocker.patch(
        "ostorlab.cli.scanner.scanner.scan_handler.start_scan_loop"
    )

    scanner_cli.start_scanner(
        api_key=None,
        scanner_id="11226DS",
        state_reporter=mocker.Mock(),
        gcp_logging_credential="not-json",
    )

    assert start_scan_loop_mock.call_count == 1


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testCloudLoggingClient_always_acceptsDisablingGrpcTransport() -> None:
    """The scanner disables the fork-unsafe gRPC transport through a private parameter of the client.

    The client is mocked in the tests above, so a mock would happily accept a parameter the library no longer
    supports. Assert against the real signature instead, to fail on upgrade rather than silently dropping logs.
    """
    parameters = inspect.signature(gcp_logging.Client.__init__).parameters

    assert "_use_grpc" in parameters


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenEndpointUrlsProvided_forwardsThemToReporterAndScanner(
    mocker: plugin.MockerFixture,
) -> None:
    """Forward the API and scanner endpoints to the state reporter and the scanner."""
    state_reporter_mock = mocker.patch(
        "ostorlab.utils.scanner_state_reporter.ScannerStateReporter"
    )
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli,
        [
            "scanner",
            "--no-daemon",
            "--scanner-id",
            "11226DS",
            "--api-url",
            "https://re.example.com/apis/graphql",
            "--scanner-url",
            "https://se.example.com/orchestrator/graphql",
        ],
    )

    assert result.exit_code == 0
    assert (
        state_reporter_mock.call_args.kwargs["api_url"]
        == "https://re.example.com/apis/graphql"
    )
    scanner_kwargs = start_scanner_mock.call_args.kwargs
    assert scanner_kwargs["api_url"] == "https://re.example.com/apis/graphql"
    assert (
        scanner_kwargs["scanner_url"] == "https://se.example.com/orchestrator/graphql"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenEndpointUrlIsInvalid_exitsWithUsageError(
    mocker: plugin.MockerFixture,
) -> None:
    """Reject an API or scanner endpoint that is not an http or https URL."""
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli,
        [
            "scanner",
            "--no-daemon",
            "--scanner-id",
            "11226DS",
            "--scanner-url",
            "scanner.example.com",
        ],
    )

    assert result.exit_code == 2
    start_scanner_mock.assert_not_called()


def testStartScanner_whenEndpointUrlsProvided_forwardsThemToScanLoop(
    mocker: plugin.MockerFixture,
) -> None:
    """start_scanner forwards the API and scanner endpoints to the scan loop."""
    mocker.patch.object(scanner_cli, "_configure_file_logging")
    mocker.patch.object(scanner_cli, "_configure_gcp_logging")
    mocker.patch("threading.Thread")
    start_scan_loop_mock = mocker.patch("ostorlab.scanner.scan_handler.start_scan_loop")

    scanner_cli.start_scanner(
        api_key="api-key",
        scanner_id="11226DS",
        state_reporter=mocker.MagicMock(),
        api_url="https://re.example.com/apis/graphql",
        scanner_url="https://se.example.com/orchestrator/graphql",
    )

    assert (
        start_scan_loop_mock.call_args.kwargs["api_url"]
        == "https://re.example.com/apis/graphql"
    )
    assert (
        start_scan_loop_mock.call_args.kwargs["scanner_url"]
        == "https://se.example.com/orchestrator/graphql"
    )


def _run_scanner_command_with_runner(
    mocker: plugin.MockerFixture,
    execute_return_value: Optional[dict[str, Any]] = None,
    execute_side_effect: Optional[BaseException] = None,
) -> tuple[click_testing.Result, plugin.MockType]:
    """Invoke the scanner command with the RE API runner mocked.

    Returns the CLI result and the ``start_scanner`` mock so callers can assert the
    logging credential forwarded to the scanner (``gcp_logging_credential`` keyword).
    """
    mocker.patch.object(scanner_cli, "_configure_file_logging")
    mocker.patch(
        "ostorlab.cli.scanner.scanner.scanner_state_reporter.ScannerStateReporter"
    )
    runner_mock = mocker.patch(_FETCH_RUNNER_TARGET)
    if execute_side_effect is not None:
        runner_mock.return_value.execute.side_effect = execute_side_effect
    else:
        runner_mock.return_value.execute.return_value = execute_return_value
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli,
        [
            "--api-key",
            "reporting-engine-api-key",
            "scanner",
            "--no-daemon",
            "--scanner-id",
            "11226DS",
        ],
    )
    return result, start_scanner_mock


def _forwarded_logging_credential(start_scanner_mock: plugin.MockType) -> Optional[str]:
    """The gcp_logging_credential forwarded to the scanner."""
    return cast(
        Optional[str], start_scanner_mock.call_args.kwargs["gcp_logging_credential"]
    )


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenCredentialReturnedByApi_forwardsItToScanner(
    mocker: plugin.MockerFixture,
) -> None:
    """The logging credential carried by the scanner config reaches the scanner."""
    result, start_scanner_mock = _run_scanner_command_with_runner(
        mocker,
        execute_return_value={
            "data": {
                "scanners": {
                    "scanners": [
                        {"config": {"loggingCredential": '{"project_id": "p"}'}}
                    ]
                }
            }
        },
    )

    assert result.exit_code == 0
    assert _forwarded_logging_credential(start_scanner_mock) == '{"project_id": "p"}'


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenRunnerRaisesResponseError_forwardsNoCredential(
    mocker: plugin.MockerFixture,
) -> None:
    """A runner error is swallowed and no logging credential is forwarded."""
    result, start_scanner_mock = _run_scanner_command_with_runner(
        mocker, execute_side_effect=api_runner.ResponseError("nope")
    )

    assert result.exit_code == 0
    assert _forwarded_logging_credential(start_scanner_mock) is None


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenTransportFails_forwardsNoCredential(
    mocker: plugin.MockerFixture,
) -> None:
    """A transport error is swallowed and no logging credential is forwarded."""
    result, start_scanner_mock = _run_scanner_command_with_runner(
        mocker, execute_side_effect=httpx.ConnectError("boom")
    )

    assert result.exit_code == 0
    assert _forwarded_logging_credential(start_scanner_mock) is None


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenResponseNotJson_forwardsNoCredential(
    mocker: plugin.MockerFixture,
) -> None:
    """A non-JSON response body (ValueError from .json()) is swallowed."""
    result, start_scanner_mock = _run_scanner_command_with_runner(
        mocker, execute_side_effect=ValueError("No JSON object could be decoded")
    )

    assert result.exit_code == 0
    assert _forwarded_logging_credential(start_scanner_mock) is None


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenScannerMissing_forwardsNoCredential(
    mocker: plugin.MockerFixture,
) -> None:
    """An empty scanners list forwards no logging credential."""
    result, start_scanner_mock = _run_scanner_command_with_runner(
        mocker, execute_return_value={"data": {"scanners": {"scanners": []}}}
    )

    assert result.exit_code == 0
    assert _forwarded_logging_credential(start_scanner_mock) is None


@pytest.mark.skipif(sys.platform == "win32", reason="does not run on windows")
def testScannerCommandInvocation_whenCredentialMissing_forwardsNoCredential(
    mocker: plugin.MockerFixture,
) -> None:
    """A config without a logging credential forwards no logging credential."""
    result, start_scanner_mock = _run_scanner_command_with_runner(
        mocker,
        execute_return_value={
            "data": {
                "scanners": {"scanners": [{"config": {"loggingCredential": None}}]}
            }
        },
    )

    assert result.exit_code == 0
    assert _forwarded_logging_credential(start_scanner_mock) is None


def testScannerCommandInvocation_withoutScannerId_exitsWithUsageError(
    mocker: plugin.MockerFixture,
) -> None:
    start_scanner_mock = mocker.patch("ostorlab.cli.scanner.scanner.start_scanner")
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["scanner", "--no-daemon"])

    assert result.exit_code == 2
    assert "Missing option '--scanner-id'" in result.output
    start_scanner_mock.assert_not_called()


@pytest.mark.parametrize(
    "options",
    [
        ["--scanner-id", "scanner-1"],
        ["--parallel", "4"],
        ["--daemon"],
        ["--no-daemon"],
        ["--persist-logs"],
        ["--log-file", "example.log"],
        ["--log-level", "INFO"],
        ["--snapshot-bucket", "example"],
        ["--snapshot-service-account", __file__],
        ["--api-url", "https://example.com/api"],
        ["--scanner-url", "https://example.com/scanner"],
    ],
)
def testScannerCommandInvocation_whenOptionsBeforeDoctor_exitsWithUsageError(
    mocker: plugin.MockerFixture,
    options: list[str],
) -> None:
    doctor_mock = mocker.patch("ostorlab.cli.doctor.doctor.doctor_runner.run_checks")
    runner = click_testing.CliRunner()

    result = runner.invoke(
        rootcli.rootcli,
        [
            "scanner",
            *options,
            "doctor",
            "--scanner-id",
            "scanner-1",
            "--api-key",
            "key",
        ],
    )

    assert result.exit_code == 2
    assert "Put the options after the sub-command" in result.output
    doctor_mock.assert_not_called()
