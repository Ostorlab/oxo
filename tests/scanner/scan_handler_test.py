"""Unit tests for scan handler module."""

import contextlib
import datetime
import json
import threading
from typing import Any

import docker
import httpx
import pytest
import tenacity
from pytest_mock import plugin

from ostorlab import auto_updater
from ostorlab.apis.runners import runner as base_runner
from ostorlab.runtimes import definitions
from ostorlab.runtimes.local import runtime as local_runtime
from ostorlab.runtimes.local import snapshot
from ostorlab.scanner import scan_handler
from ostorlab.scanner import task_handler
from ostorlab.utils import scanner_state_reporter


def testHandleMessages_whenApiKeyProvided_forwardsApiKeyToStartScan(
    mocker: plugin.MockerFixture,
) -> None:
    """handle_messages should forward the api_key to _trigger_scan_with_rollback
    so the image pull uses a short-lived registry token."""
    trigger_mock = mocker.patch.object(
        scan_handler.ScanHandler,
        "_trigger_scan_with_rollback",
        return_value="scan-id",
    )
    mocker.patch.object(
        scan_handler.ScanHandler,
        "_fetch_available_scans",
        return_value=[{"id": 1}],
    )
    mocker.patch.object(
        scan_handler.ScanHandler,
        "_reserve_single_scan",
        return_value={"id": 42, "agentGroup": {"key": "test/group"}},
    )
    mocker.patch.object(
        scan_handler.ScanHandler,
        "_count_running_universes",
        side_effect=[0, 1],
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep",
        side_effect=RuntimeError("stop"),
    )

    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)
    runner = mocker.MagicMock()

    with pytest.raises(RuntimeError, match="stop"):
        scan_handler_instance.handle_messages(runner, api_key="test_api_key")

    trigger_mock.assert_called_once()
    assert trigger_mock.call_args.kwargs["api_key"] == "test_api_key"


def testCountRunningUniverses_whenServicesShareUniverses_countsDistinctValues(
    mocker: plugin.MockerFixture,
) -> None:
    """_count_running_universes should count distinct universes, not services."""
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)
    docker_client_mock = mocker.MagicMock()
    scan_handler_instance._docker_client = docker_client_mock
    docker_client_mock.services.list.return_value = [
        mocker.MagicMock(attrs={"Spec": {"Labels": {"ostorlab.universe": "42"}}}),
        mocker.MagicMock(attrs={"Spec": {"Labels": {"ostorlab.universe": "42"}}}),
        mocker.MagicMock(attrs={"Spec": {"Labels": {"ostorlab.universe": "43"}}}),
        mocker.MagicMock(attrs={"Spec": {"Labels": {}}}),
    ]

    result = scan_handler_instance._count_running_universes()

    assert result == 2


def testCountRunningUniverses_whenDockerFails_returnsLimitSoHostLooksFull(
    mocker: plugin.MockerFixture,
) -> None:
    """A Docker error must not let the host claim more scans."""
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(
        state_reporter=state_reporter, max_concurrent_scans=3
    )
    docker_client_mock = mocker.MagicMock()
    scan_handler_instance._docker_client = docker_client_mock
    docker_client_mock.services.list.side_effect = docker.errors.DockerException("boom")

    result = scan_handler_instance._count_running_universes()

    assert result == 3


def testReserveSingleScan_whenFirstScanSucceeds_returnsScanData(
    mocker: plugin.MockerFixture,
) -> None:
    """_reserve_single_scan should return scan data when the first reservation succeeds."""
    runner = mocker.MagicMock()
    runner.execute.return_value = {
        "data": {
            "updateScan": {
                "success": True,
                "scan": {"id": 42, "progress": "locked"},
            }
        }
    }
    scans_list = [{"id": 42}, {"id": 99}]

    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)

    result = scan_handler_instance._reserve_single_scan(runner, scans_list)

    assert result == {"id": 42, "progress": "locked"}
    runner.execute.assert_called_once()
    request_arg = runner.execute.call_args.kwargs["request"]
    assert request_arg._scanner_id == "GGBD-DJJD-DKJK-DJDD"


def testReserveSingleScan_whenReservationFails_skipsAndTriesNext(
    mocker: plugin.MockerFixture,
) -> None:
    """_reserve_single_scan should try the next scan when reservation fails."""
    mocker.patch("random.shuffle", return_value=None)

    runner = mocker.MagicMock()
    runner.execute.side_effect = [
        {
            "data": {
                "updateScan": {
                    "success": False,
                    "scan": None,
                }
            }
        },
        {
            "data": {
                "updateScan": {
                    "success": True,
                    "scan": {"id": 99, "progress": "locked"},
                }
            }
        },
    ]
    scans_list = [{"id": 42}, {"id": 99}]

    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)

    result = scan_handler_instance._reserve_single_scan(runner, scans_list)

    assert result == {"id": 99, "progress": "locked"}
    assert runner.execute.call_count == 2
    for call in runner.execute.call_args_list:
        assert call.kwargs["request"]._scanner_id == "GGBD-DJJD-DKJK-DJDD"


def testReserveSingleScan_whenAllFail_returnsNone(
    mocker: plugin.MockerFixture,
) -> None:
    """_reserve_single_scan should return None when all reservations fail."""
    runner = mocker.MagicMock()
    runner.execute.return_value = {
        "data": {
            "updateScan": {
                "success": False,
                "scan": None,
            }
        }
    }
    scans_list = [{"id": 42}, {"id": 99}]

    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)

    result = scan_handler_instance._reserve_single_scan(runner, scans_list)

    assert result is None


def testTriggerScanWithRollback_whenStartScanFails_rollsBack(
    mocker: plugin.MockerFixture,
) -> None:
    """_trigger_scan_with_rollback should rollback scan state when callbacks.start_scan raises."""
    runner = mocker.MagicMock()
    runner.execute.return_value = {"data": {"updateScan": {"success": True}}}
    mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan",
        side_effect=Exception("scan failed"),
    )
    reserved_scan = {"id": 42, "agentGroup": {"key": "test/group"}}

    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)

    result = scan_handler_instance._trigger_scan_with_rollback(
        runner, reserved_scan, api_key="test_key"
    )

    assert result is None
    assert runner.execute.call_count == 1
    call_arg = runner.execute.call_args.kwargs["request"]
    assert call_arg.__class__.__name__ == "ScanUpdateStateAPIRequest"


def _mock_reserved_scan(mocker: plugin.MockerFixture) -> Any:
    """Make the API return one scan, reserve it, then stop the polling loop on its next sleep."""
    docker_client = mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env"
    ).return_value
    docker_client.services.list.side_effect = [
        [],
        [mocker.MagicMock(attrs={"Spec": {"Labels": {"ostorlab.universe": "42"}}})],
    ]
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep",
        side_effect=RuntimeError("stop"),
    )
    runner = mocker.MagicMock()
    runner.execute.side_effect = [
        {"data": {"scans": {"scans": [{"id": 42}]}}},
        {
            "data": {
                "updateScan": {
                    "success": True,
                    "scan": {"id": 42, "agentGroup": {"key": "test/group"}},
                }
            }
        },
        {"data": {"updateScan": {"success": True}}},
    ]
    return runner


def testHandleMessages_whenSnapshotRestoreFails_reportsScanPaused(
    mocker: plugin.MockerFixture,
) -> None:
    """A scan that cannot resume from its snapshot goes back to paused instead of not_started."""
    runner = _mock_reserved_scan(mocker)
    mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan",
        side_effect=local_runtime.SnapshotRestoreError("broken snapshot"),
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)

    with pytest.raises(RuntimeError, match="stop"):
        scan_handler_instance.handle_messages(runner, api_key="test_key")

    assert runner.execute.call_count == 3
    variables = json.loads(runner.execute.call_args.kwargs["request"].data["variables"])
    assert variables["scanId"] == 42
    assert variables["progress"] == "paused"


def testHandleMessages_whenSnapshotBucketCannotBeRead_reportsScanNotStarted(
    mocker: plugin.MockerFixture,
) -> None:
    """A bucket that cannot be read puts the scan back to not_started, another attempt looks its snapshot up again."""
    runner = _mock_reserved_scan(mocker)
    mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan",
        side_effect=snapshot.StorageError("bucket unreachable"),
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)

    with pytest.raises(RuntimeError, match="stop"):
        scan_handler_instance.handle_messages(runner, api_key="test_key")

    assert runner.execute.call_count == 3
    variables = json.loads(runner.execute.call_args.kwargs["request"].data["variables"])
    assert variables["scanId"] == 42
    assert variables["progress"] == "not_started"


def testHandleMessages_whenSnapshotSettingsProvided_forwardsThemToStartScan(
    mocker: plugin.MockerFixture,
) -> None:
    """The scanner snapshot storage reaches the runtime of each scan."""
    runner = _mock_reserved_scan(mocker)
    settings = definitions.SnapshotSettings(
        bucket="scan-snapshots", service_account=b"{}"
    )
    start_scan_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan", return_value="42"
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(
        state_reporter=state_reporter, snapshot_settings=settings
    )

    with pytest.raises(RuntimeError, match="stop"):
        scan_handler_instance.handle_messages(runner, api_key="test_key")

    start_scan_mock.assert_called_once()
    assert start_scan_mock.call_args.kwargs["snapshot_settings"] == settings


def testHandleMessages_whenGcpCredentialProvided_forwardsItToStartScan(
    mocker: plugin.MockerFixture,
) -> None:
    """Forward GCP logging credentials when starting a reserved scan."""
    docker_client = mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env"
    ).return_value
    docker_client.services.list.side_effect = [
        [],
        [mocker.MagicMock(attrs={"Spec": {"Labels": {"ostorlab.universe": "42"}}})],
    ]
    start_scan_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan", return_value="42"
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep",
        side_effect=RuntimeError("stop"),
    )
    runner = mocker.MagicMock()
    runner.execute.side_effect = [
        {"data": {"scans": {"scans": [{"id": 42}]}}},
        {
            "data": {
                "updateScan": {
                    "success": True,
                    "scan": {"id": 42, "agentGroup": {"key": "test/group"}},
                }
            }
        },
    ]
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(
        state_reporter=state_reporter,
        gcp_logging_credential="gcp-credential",
    )

    with pytest.raises(RuntimeError, match="stop"):
        scan_handler_instance.handle_messages(runner, api_key="test-key")

    start_scan_mock.assert_called_once_with(
        request={"id": 42, "agentGroup": {"key": "test/group"}},
        state_reporter=state_reporter,
        api_key="test-key",
        gcp_logging_credential="gcp-credential",
        snapshot_settings=None,
        api_url=None,
    )


def testReserveSingleScan_whenEntryHasNoId_skipsEntry(
    mocker: plugin.MockerFixture,
) -> None:
    """_reserve_single_scan should skip entries with no id."""
    runner = mocker.MagicMock()
    runner.execute.return_value = {
        "data": {
            "updateScan": {
                "success": True,
                "scan": {"id": 99, "progress": "locked"},
            }
        }
    }
    scans_list: list[dict[str, Any]] = [{"no_id": True}, {"id": 99}]

    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(state_reporter=state_reporter)

    result = scan_handler_instance._reserve_single_scan(runner, scans_list)

    assert result == {"id": 99, "progress": "locked"}
    runner.execute.assert_called_once()


def testStartScanLoop_whenEndpointUrlsProvided_buildsRunnersWithThem(
    mocker: plugin.MockerFixture,
) -> None:
    """The scan loop fetches the config from the API and polls the scanner."""
    authenticated_runner_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.authenticated_runner.AuthenticatedAPIRunner"
    )
    scanner_runner_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.scanner_runner.ScannerAPIRunner"
    )
    config = mocker.MagicMock(api_key="scanner-key", scan_resource_requirements={})
    mocker.patch(
        "ostorlab.scanner.scan_handler.scanner_conf.ScannerConfig.from_json",
        return_value=config,
    )
    mocker.patch("docker.from_env")
    handle_messages_mock = mocker.patch.object(
        scan_handler.ScanHandler, "handle_messages"
    )

    scan_handler.start_scan_loop(
        api_key="api-key",
        scanner_id="scanner-id",
        state_reporter=mocker.MagicMock(),
        api_url="https://re.example.com/apis/graphql",
        scanner_url="https://se.example.com/orchestrator/graphql",
    )

    authenticated_runner_mock.assert_called_once_with(
        api_key="api-key", endpoint="https://re.example.com/apis/graphql"
    )
    scanner_runner_mock.assert_called_once_with(
        api_key="scanner-key", endpoint="https://se.example.com/orchestrator/graphql"
    )
    handle_messages_mock.assert_called_once()


def testTriggerScanWithRollback_whenApiUrlSet_forwardsItToStartScan(
    mocker: plugin.MockerFixture,
) -> None:
    """The API endpoint reaches the scan start to install the agents."""
    mocker.patch("docker.from_env")
    start_scan_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan", return_value="local"
    )
    handler = scan_handler.ScanHandler(
        state_reporter=mocker.MagicMock(),
        api_url="https://re.example.com/apis/graphql",
    )

    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan={"id": 42}, api_key="api-key"
    )

    assert (
        start_scan_mock.call_args.kwargs["api_url"]
        == "https://re.example.com/apis/graphql"
    )


def _fetch_handler(
    mocker: plugin.MockerFixture,
) -> tuple[Any, scan_handler.ScanHandler]:
    """Builds a scan handler with backoff disabled and returns it with a mocked runner."""
    runner = mocker.MagicMock()
    handler = scan_handler.ScanHandler(
        state_reporter=scanner_state_reporter.ScannerStateReporter(
            scanner_id="GGBD-DJJD-DKJK-DJDD",
            hostname="test-host",
            ip="192.168.0.1",
        ),
        retry_wait=tenacity.wait_fixed(0),
    )
    return runner, handler


def testFetchAvailableScans_whenSuccess_returnsScansWithoutRetry(
    mocker: plugin.MockerFixture,
) -> None:
    """A successful fetch returns the scan list with a single request."""
    runner, handler = _fetch_handler(mocker)
    runner.execute.return_value = {"data": {"scans": {"scans": [{"id": 1}]}}}

    result = handler._fetch_available_scans(runner)

    assert result == [{"id": 1}]
    runner.execute.assert_called_once()


def testFetchAvailableScans_whenTransientServerErrorThenSuccess_retriesAndReturnsScans(
    mocker: plugin.MockerFixture,
) -> None:
    """A transient server error (5xx) is retried and the scan list is returned on success."""
    runner, handler = _fetch_handler(mocker)
    runner.execute.side_effect = [
        base_runner.ResponseError(
            "Response status code is 502: temporary", status_code=502
        ),
        {"data": {"scans": {"scans": [{"id": 42}]}}},
    ]

    result = handler._fetch_available_scans(runner)

    assert result == [{"id": 42}]
    assert runner.execute.call_count == 2


def testFetchAvailableScans_whenTransportErrorThenSuccess_retriesAndReturnsScans(
    mocker: plugin.MockerFixture,
) -> None:
    """A transient transport error is retried and the scan list is returned on success."""
    runner, handler = _fetch_handler(mocker)
    runner.execute.side_effect = [
        httpx.ConnectError("connection refused"),
        {"data": {"scans": {"scans": [{"id": 7}]}}},
    ]

    result = handler._fetch_available_scans(runner)

    assert result == [{"id": 7}]
    assert runner.execute.call_count == 2


def testFetchAvailableScans_whenPersistentFailure_returnsEmptyList(
    mocker: plugin.MockerFixture,
) -> None:
    """A fetch that keeps failing retries up to the budget then returns an empty list."""
    runner, handler = _fetch_handler(mocker)
    runner.execute.side_effect = base_runner.ResponseError(
        "Response status code is 502: temporary", status_code=502
    )

    result = handler._fetch_available_scans(runner)

    assert result == []
    assert runner.execute.call_count == scan_handler.SCANNER_FETCH_ATTEMPTS


def testFetchAvailableScans_whenClientError_doesNotRetryAndReturnsEmptyList(
    mocker: plugin.MockerFixture,
) -> None:
    """A client error (4xx) is not transient and is not retried."""
    runner, handler = _fetch_handler(mocker)
    runner.execute.side_effect = base_runner.ResponseError(
        "Response status code is 401: unauthorized", status_code=401
    )

    result = handler._fetch_available_scans(runner)

    assert result == []
    runner.execute.assert_called_once()


def testFetchAvailableScans_whenGraphQLError_doesNotRetryAndReturnsEmptyList(
    mocker: plugin.MockerFixture,
) -> None:
    """A GraphQL error has no HTTP status and is not retried."""
    runner, handler = _fetch_handler(mocker)
    runner.execute.side_effect = base_runner.ResponseError(
        "Response errors: not authorized"
    )

    result = handler._fetch_available_scans(runner)

    assert result == []
    runner.execute.assert_called_once()


@pytest.mark.parametrize(
    "error",
    [
        httpx.UnsupportedProtocol("unsupported URL scheme"),
        httpx.TooManyRedirects("redirect limit"),
    ],
)
def testFetchAvailableScans_whenPermanentHttpxFailure_doesNotRetry(
    mocker: plugin.MockerFixture, error: httpx.HTTPError
) -> None:
    """Permanent request failures wait for the next poll without retrying."""
    runner, handler = _fetch_handler(mocker)
    runner.execute.side_effect = error

    assert handler._fetch_available_scans(runner) == []
    runner.execute.assert_called_once()


def testHandleMessages_whenAutoUpdateAndHostIsIdle_updatesBeforePollingAndRestarts(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value="2.26.0"
    )
    install_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "install_version", return_value=True
    )
    restart_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "restart", side_effect=SystemExit
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter, auto_update=True)
    runner = mocker.MagicMock()

    with pytest.raises(SystemExit):
        handler.handle_messages(runner=runner)

    get_update_mock.assert_called_once()
    install_mock.assert_called_once_with(target_version="2.26.0")
    restart_mock.assert_called_once()
    runner.execute.assert_not_called()


def testHandleMessages_whenAutoUpdateAndScansAreRunning_doesNotUpdate(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = [
        mocker.MagicMock(attrs={"Spec": {"Labels": {"ostorlab.universe": "42"}}})
    ]
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep", side_effect=RuntimeError("stop")
    )
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update"
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter, auto_update=True)

    with pytest.raises(RuntimeError, match="stop"):
        handler.handle_messages(runner=mocker.MagicMock())

    get_update_mock.assert_not_called()
    docker_client.services.list.assert_called_once()


def testHandleMessages_whenAutoUpdateAndAScannerTaskRuns_doesNotUpdate(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep", side_effect=RuntimeError("stop")
    )
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value="2.26.0"
    )
    install_mock = mocker.patch.object(auto_updater.AutoUpdater, "install_version")
    restart_mock = mocker.patch.object(auto_updater.AutoUpdater, "restart")
    scanner_task_handler = mocker.MagicMock()
    scanner_task_handler.pause.return_value.__enter__.return_value = False
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(
        state_reporter=state_reporter,
        auto_update=True,
        scanner_task_handler=scanner_task_handler,
    )
    runner = mocker.MagicMock()
    runner.execute.return_value = {"data": {"scans": {"scans": []}}}

    with pytest.raises(RuntimeError, match="stop"):
        handler.handle_messages(runner=runner)

    get_update_mock.assert_not_called()
    install_mock.assert_not_called()
    restart_mock.assert_not_called()


def testHandleMessages_whenScannerTasksAreOnlyBeingFetched_updates(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep", side_effect=RuntimeError("stop")
    )
    mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value="2.26.0"
    )
    mocker.patch.object(auto_updater.AutoUpdater, "install_version", return_value=True)
    mocker.patch.object(auto_updater.AutoUpdater, "restart", side_effect=SystemExit)
    fetching = threading.Event()
    fetched = threading.Event()

    def _fetch_tasks(request: Any) -> dict[str, Any]:
        fetching.set()
        fetched.wait(timeout=5)
        return {"data": {"scannerTasks": []}}

    pause = task_handler.TaskHandler.pause

    def _pause_during_the_fetch(
        paused_handler: task_handler.TaskHandler,
    ) -> contextlib.AbstractContextManager[bool]:
        assert fetching.wait(timeout=5) is True
        return pause(paused_handler)

    mocker.patch.object(task_handler.TaskHandler, "pause", _pause_during_the_fetch)

    tasks_runner = mocker.MagicMock()
    tasks_runner.execute.side_effect = _fetch_tasks
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(
        state_reporter=state_reporter,
        auto_update=True,
        scanner_task_handler=task_handler.TaskHandler(
            runner=tasks_runner, platform_endpoints={}
        ),
    )
    runner = mocker.MagicMock()
    runner.execute.return_value = {"data": {"scans": {"scans": []}}}

    with pytest.raises(SystemExit):
        handler.handle_messages(runner=runner)
    fetched.set()


@pytest.mark.parametrize("available_update", [None, "2.26.0"])
def testHandleMessages_whenNothingIsInstalled_resumesTheScannerTasks(
    mocker: plugin.MockerFixture,
    outside_official_docker_image: None,
    available_update: str | None,
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep", side_effect=RuntimeError("stop")
    )
    mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value=available_update
    )
    mocker.patch.object(auto_updater.AutoUpdater, "install_version", return_value=False)
    scanner_task_handler = task_handler.TaskHandler(
        runner=mocker.MagicMock(), platform_endpoints={}
    )
    mocker.patch.object(scanner_task_handler, "start")
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(
        state_reporter=state_reporter,
        auto_update=True,
        scanner_task_handler=scanner_task_handler,
    )
    runner = mocker.MagicMock()
    runner.execute.return_value = {"data": {"scans": {"scans": []}}}

    with pytest.raises(RuntimeError, match="stop"):
        handler.handle_messages(runner=runner)

    with scanner_task_handler.pause() as paused:
        assert paused is True


def testHandleMessages_whenAutoUpdateIsDisabled_doesNotUpdate(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep", side_effect=RuntimeError("stop")
    )
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update"
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter, auto_update=False)

    with pytest.raises(RuntimeError, match="stop"):
        handler.handle_messages(runner=mocker.MagicMock())

    get_update_mock.assert_not_called()


def testHandleMessages_whenInstallFails_keepsPollingWithoutRestarting(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep", side_effect=RuntimeError("stop")
    )
    mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value="2.26.0"
    )
    mocker.patch.object(auto_updater.AutoUpdater, "install_version", return_value=False)
    restart_mock = mocker.patch.object(auto_updater.AutoUpdater, "restart")
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter, auto_update=True)
    runner = mocker.MagicMock()
    runner.execute.return_value = {"data": {"scans": {"scans": []}}}

    with pytest.raises(RuntimeError, match="stop"):
        handler.handle_messages(runner=runner)

    restart_mock.assert_not_called()
    runner.execute.assert_called_once()


def testHandleMessages_afterAnUpdateCheck_waitsAnHourForTheNextOne(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    """The first check runs at 1000s, so the next one is due at 4600s, not at 4599s."""
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    time_mock = mocker.patch("ostorlab.scanner.scan_handler.time")
    time_mock.monotonic.side_effect = [1000.0, 1000.0, 1000.0, 4599.0, 4600.0, 4600.0]
    time_mock.sleep.side_effect = [None, None, RuntimeError("stop")]
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value=None
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter, auto_update=True)
    runner = mocker.MagicMock()
    runner.execute.return_value = {"data": {"scans": {"scans": []}}}

    with pytest.raises(RuntimeError, match="stop"):
        handler.handle_messages(runner=runner)

    assert get_update_mock.call_count == 2


def testHandleMessages_whenAutoUpdateRunsInTheOfficialDockerImage_neverChecksForUpdates(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.services.list.return_value = []
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=docker_client
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep", side_effect=RuntimeError("stop")
    )
    mocker.patch.object(
        auto_updater.AutoUpdater,
        "is_running_in_official_docker_image",
        return_value=True,
    )
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update"
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter, auto_update=True)
    runner = mocker.MagicMock()
    runner.execute.return_value = {"data": {"scans": {"scans": []}}}

    with pytest.raises(RuntimeError, match="stop"):
        handler.handle_messages(runner=runner)

    get_update_mock.assert_not_called()
    runner.execute.assert_called_once()


def testHandleMessages_whenHostIsFull_keepsTheScannerTasksPolled(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        scan_handler.ScanHandler, "_count_running_universes", return_value=1
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.time.sleep",
        side_effect=[None, RuntimeError("stop")],
    )
    fetch_scans = mocker.patch.object(
        scan_handler.ScanHandler, "_fetch_available_scans"
    )
    scanner_task_handler = mocker.MagicMock()
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD",
        hostname="test-host",
        ip="192.168.0.1",
    )
    scan_handler_instance = scan_handler.ScanHandler(
        state_reporter=state_reporter,
        max_concurrent_scans=1,
        scanner_task_handler=scanner_task_handler,
    )

    with pytest.raises(RuntimeError, match="stop"):
        scan_handler_instance.handle_messages(mocker.MagicMock())

    assert scanner_task_handler.start.call_count == 2
    fetch_scans.assert_not_called()


def testHandleMessages_whileAScanIsStarting_keepsPollingScannerTasks(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(task_handler, "POLL_INTERVAL", datetime.timedelta(0))
    mocker.patch.object(
        scan_handler.ScanHandler, "_count_running_universes", return_value=0
    )
    mocker.patch.object(
        scan_handler.ScanHandler, "_fetch_available_scans", return_value=[{"id": "1"}]
    )
    mocker.patch.object(
        scan_handler.ScanHandler, "_reserve_single_scan", return_value={"id": "1"}
    )
    scan_starting = threading.Event()
    polled_twice_meanwhile = threading.Event()
    polls_meanwhile: list[Any] = []

    def _fetch_tasks(request: Any) -> dict[str, Any]:
        if scan_starting.is_set() is True:
            polls_meanwhile.append(request)
        if len(polls_meanwhile) == 2:
            polled_twice_meanwhile.set()
        return {"data": {"scannerTasks": []}}

    def _start_scan(**kwargs: Any) -> None:
        scan_starting.set()
        polled_twice_meanwhile.wait(timeout=5)
        raise KeyboardInterrupt

    mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan", side_effect=_start_scan
    )
    tasks_runner = mocker.MagicMock()
    tasks_runner.execute.side_effect = _fetch_tasks
    scanner_task_handler = task_handler.TaskHandler(
        runner=tasks_runner, platform_endpoints={}
    )
    handler = scan_handler.ScanHandler(
        state_reporter=mocker.MagicMock(), scanner_task_handler=scanner_task_handler
    )

    with pytest.raises(KeyboardInterrupt):
        handler.handle_messages(runner=mocker.MagicMock())
    handler.close()

    assert polled_twice_meanwhile.is_set() is True


def testStartScanLoop_whenStarted_checksTheEndpointsItUsesInReachabilityTasks(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.scanner.scan_handler.authenticated_runner.AuthenticatedAPIRunner"
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.scanner_conf.ScannerConfig.from_json",
        return_value=mocker.MagicMock(
            api_key="scanner-key", scan_resource_requirements={}
        ),
    )
    mocker.patch("docker.from_env")
    mocker.patch.object(scan_handler.ScanHandler, "handle_messages")
    task_handler_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.task_handler.TaskHandler"
    )

    scan_handler.start_scan_loop(
        api_key="api-key",
        scanner_id="scanner-id",
        state_reporter=mocker.MagicMock(),
        api_url="https://re.example.com/apis/graphql",
        scanner_url="https://se.example.com/orchestrator/graphql",
    )

    assert task_handler_mock.call_args.kwargs["platform_endpoints"] == {
        "reporting_engine_api": "https://re.example.com/apis/graphql",
        "scanning_engine_api": "https://se.example.com/orchestrator/graphql",
        "container_registry": "https://registry-1.docker.io/v2/",
    }
