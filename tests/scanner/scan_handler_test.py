"""Unit tests for scan handler module."""

import datetime
import json
import logging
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
from ostorlab.scanner import pre_scan_check
from ostorlab.scanner import scan_handler
from ostorlab.utils import scanner_state_reporter

# The autouse fixture below replaces it: kept to run the real checks with mocked parts.
_REAL_PRE_SCAN_CHECK_RUN = pre_scan_check.run


@pytest.fixture(autouse=True)
def _no_pre_scan_check(mocker: plugin.MockerFixture) -> None:
    """The pre-scan check calls the API and Docker: tested on its own."""
    mocker.patch("ostorlab.scanner.scan_handler.pre_scan_check.run", return_value=[])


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


def testTriggerScanWithRollback_whenPreScanCheckCrashes_stillStartsTheScan(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=mocker.MagicMock()
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.pre_scan_check.run",
        side_effect=RuntimeError("check broke"),
    )
    start_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan", return_value=42
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter)

    scan_id = handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan={"id": "42"}, api_key="key"
    )

    assert scan_id == 42
    start_mock.assert_called_once()


def testTriggerScanWithRollback_withPreScanProblems_logsThemAndSendsNothingToThePlatform(
    mocker: plugin.MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    from ostorlab.doctor import check as doctor_check

    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=mocker.MagicMock()
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.pre_scan_check.run",
        side_effect=_REAL_PRE_SCAN_CHECK_RUN,
    )
    ok = doctor_check.CheckResult(name="x", status=doctor_check.Status.OK, summary="ok")
    mocker.patch(
        "ostorlab.scanner.pre_scan_check.check_agents",
        return_value=doctor_check.CheckResult(
            name="Scan agents",
            status=doctor_check.Status.ERROR,
            summary="1 of 3 agents not found",
            details=["✗ agent/ostorlab/missing"],
            fix="Contact support.",
        ),
    )
    mocker.patch("ostorlab.scanner.pre_scan_check.check_leftovers", return_value=ok)
    mocker.patch(
        "ostorlab.scanner.pre_scan_check.disk_check.check_disk", return_value=ok
    )
    mocker.patch(
        "ostorlab.scanner.pre_scan_check.container_network_check.check_container_network",
        return_value=ok,
    )
    api_mock = mocker.patch(
        "ostorlab.utils.scanner_state_reporter.authenticated_runner.AuthenticatedAPIRunner"
    )
    start_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan", return_value=42
    )
    runner = mocker.MagicMock()
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter)

    with caplog.at_level(logging.WARNING):
        scan_id = handler._trigger_scan_with_rollback(
            runner=runner, reserved_scan={"id": "42"}, api_key="key"
        )

    assert scan_id == 42
    start_mock.assert_called_once()
    assert (
        "Scan 42: Scan agents: 1 of 3 agents not found (agent/ostorlab/missing). Fix: Contact support."
        in caplog.text
    )
    api_mock.assert_not_called()
    runner.execute.assert_not_called()


def testTriggerScanWithRollback_whenThePreScanCheckIsSlow_startsTheScanWithoutWaitingForIt(
    mocker: plugin.MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    release = threading.Event()
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=mocker.MagicMock()
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.pre_scan_check.run",
        side_effect=lambda **kwargs: release.wait(5),
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.PRE_SCAN_CHECK_MAX_WAIT",
        datetime.timedelta(milliseconds=50),
    )
    start_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan", return_value=42
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter)

    with caplog.at_level(logging.WARNING):
        scan_id = handler._trigger_scan_with_rollback(
            runner=mocker.MagicMock(), reserved_scan={"id": "42"}, api_key="key"
        )

    release.set()
    assert scan_id == 42
    start_mock.assert_called_once()
    assert "starting the scan without waiting for it" in caplog.text


def testTriggerScanWithRollback_whenTheSameScanIsRetried_checksItOnce(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=mocker.MagicMock()
    )
    check_mock = mocker.patch(
        "ostorlab.scanner.scan_handler.pre_scan_check.run", return_value=[]
    )
    mocker.patch("ostorlab.scanner.scan_handler.callbacks.start_scan", return_value=42)
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    handler = scan_handler.ScanHandler(state_reporter=state_reporter)
    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan={"id": "42"}, api_key="key"
    )

    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan={"id": "42"}, api_key="key"
    )

    assert check_mock.call_count == 1


def _failing_start_handler(
    mocker: plugin.MockerFixture,
) -> tuple[scan_handler.ScanHandler, scanner_state_reporter.ScannerStateReporter]:
    mocker.patch(
        "ostorlab.scanner.scan_handler.docker.from_env", return_value=mocker.MagicMock()
    )
    mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan",
        side_effect=RuntimeError("image not found"),
    )
    state_reporter = scanner_state_reporter.ScannerStateReporter(
        scanner_id="GGBD-DJJD-DKJK-DJDD", hostname="test-host", ip="192.168.0.1"
    )
    return scan_handler.ScanHandler(state_reporter=state_reporter), state_reporter


def testTriggerScanWithRollback_whenStartFails_showsOnlyTheReasonOnTheScan(
    mocker: plugin.MockerFixture,
) -> None:
    from ostorlab.doctor import check as doctor_check

    handler, state_reporter = _failing_start_handler(mocker)
    mocker.patch(
        "ostorlab.scanner.scan_handler.pre_scan_check.run",
        return_value=[
            doctor_check.CheckResult(
                name="Disk",
                status=doctor_check.Status.WARNING,
                summary="3 GB free",
                fix="Free space.",
            ),
            doctor_check.CheckResult(
                name="Scan leftovers", status=doctor_check.Status.OK, summary="none"
            ),
        ],
    )
    report_mock = mocker.patch.object(
        state_reporter, "report_scan_problem", return_value=True
    )

    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(),
        reserved_scan={"id": "42", "referenceScanId": "7"},
        api_key="key",
    )

    report_mock.assert_called_once_with(
        scan_id=7,
        message=(
            "The scan failed to start: RuntimeError: image not found. It will be tried again."
        ),
    )


def testTriggerScanWithRollback_whenTheSameProblemRepeats_showsItOnce(
    mocker: plugin.MockerFixture,
) -> None:
    handler, state_reporter = _failing_start_handler(mocker)
    report_mock = mocker.patch.object(
        state_reporter, "report_scan_problem", return_value=True
    )
    scan = {"id": "42", "referenceScanId": "7"}
    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan=scan, api_key="key"
    )

    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan=scan, api_key="key"
    )

    assert report_mock.call_count == 1


def testTriggerScanWithRollback_whenThePlatformRefusedTheProblem_triesAgainNextTime(
    mocker: plugin.MockerFixture,
) -> None:
    handler, state_reporter = _failing_start_handler(mocker)
    report_mock = mocker.patch.object(
        state_reporter, "report_scan_problem", return_value=False
    )
    scan = {"id": "42", "referenceScanId": "7"}
    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan=scan, api_key="key"
    )

    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan=scan, api_key="key"
    )

    assert report_mock.call_count == 2


def testTriggerScanWithRollback_withoutAPlatformScanId_showsNothing(
    mocker: plugin.MockerFixture,
) -> None:
    handler, state_reporter = _failing_start_handler(mocker)
    report_mock = mocker.patch.object(state_reporter, "report_scan_problem")

    handler._trigger_scan_with_rollback(
        runner=mocker.MagicMock(), reserved_scan={"id": "42"}, api_key="key"
    )

    report_mock.assert_not_called()


def testTriggerScanWithRollback_whenTwoReasonsAlternate_showsEachOnce(
    mocker: plugin.MockerFixture,
) -> None:
    handler, state_reporter = _failing_start_handler(mocker)
    mocker.patch(
        "ostorlab.scanner.scan_handler.callbacks.start_scan",
        side_effect=[RuntimeError("a"), RuntimeError("b")] * 3,
    )
    report_mock = mocker.patch.object(
        state_reporter, "report_scan_problem", return_value=True
    )
    scan = {"id": "42", "referenceScanId": "7"}

    for _ in range(6):
        handler._trigger_scan_with_rollback(
            runner=mocker.MagicMock(), reserved_scan=scan, api_key="key"
        )

    assert report_mock.call_count == 2
