"""Fixtures of the local runtime tests."""

import threading
import typing

import pytest
from pytest_mock import plugin

from ostorlab.runtimes import definitions
from ostorlab.runtimes.local import agent_runtime
from ostorlab.runtimes.local import runtime as local_runtime
from ostorlab.runtimes.local import snapshot
from ostorlab.runtimes.local.models import models


class FakeSwarm:
    """Docker Swarm that records, in order, the agents started and the agents seen running."""

    def __init__(self, mocker: plugin.MockerFixture) -> None:
        self.events: list[str] = []
        # Checks an agent takes to be running, the first one by default.
        self.checks_before_running: dict[str, int] = {}
        self.waited_seconds: float = 0
        self._mocker = mocker
        self._services: list[typing.Any] = []
        self._lock = threading.Lock()

    def create_agent_runtime(
        self, agent_settings: definitions.AgentSettings, **_: typing.Any
    ) -> typing.Any:
        """Stand-in for `AgentRuntime`, its service is created in this swarm."""
        agent = self._mocker.Mock()
        agent.create_agent_service.side_effect = lambda **_: self._start(agent_settings)
        return agent

    def list_services(self, **_: typing.Any) -> list[typing.Any]:
        """Stand-in for `docker_client.services.list`."""
        return list(self._services)

    def wait(self, seconds: float) -> None:
        """Stand-in for `time.sleep`, it records the wait and returns at once."""
        with self._lock:
            self.waited_seconds += seconds

    def _start(self, agent_settings: definitions.AgentSettings) -> typing.Any:
        key = agent_settings.key
        service: typing.Any = self._mocker.Mock()
        service.name = (
            agent_settings.service_name or f"agent_{key.rsplit('/', maxsplit=1)[-1]}_7"
        )
        service.attrs = {
            "Spec": {
                "Mode": {"Replicated": {"Replicas": 1}},
                "TaskTemplate": {"RestartPolicy": {"Condition": "on-failure"}},
            }
        }
        service.tasks.side_effect = lambda: self._list_tasks(key)
        with self._lock:
            self.events.append(f"start {key}")
            self._services.append(service)
        return service

    def _list_tasks(self, key: str) -> list[dict[str, typing.Any]]:
        remaining_checks = self.checks_before_running.get(key, 0)
        if remaining_checks > 0:
            self.checks_before_running[key] = remaining_checks - 1
            return [{"Status": {"State": "starting"}}]
        self.events.append(f"running {key}")
        return [{"Status": {"State": "running"}}]


@pytest.fixture
def fake_swarm(mocker: plugin.MockerFixture) -> FakeSwarm:
    """Swarm where the agents of `swarm_runtime` are started."""
    return FakeSwarm(mocker)


@pytest.fixture
def swarm_runtime(
    mocker: plugin.MockerFixture, db_engine_path: str, fake_swarm: FakeSwarm
) -> local_runtime.LocalRuntime:
    """Runtime of a scanner that starts its agents in `fake_swarm`, without its services nor the asset injection."""
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    mocker.patch("time.sleep", side_effect=fake_swarm.wait)
    docker_client = mocker.Mock()
    docker_client.services.list.side_effect = fake_swarm.list_services
    mocker.patch.object(local_runtime, "_has_container_image", return_value=True)
    mocker.patch.object(
        agent_runtime, "AgentRuntime", side_effect=fake_swarm.create_agent_runtime
    )
    mocker.patch.object(snapshot, "load", return_value=None)
    runtime = local_runtime.LocalRuntime(
        scan_id="7",
        run_default_agents=False,
        snapshot_settings=definitions.SnapshotSettings(
            bucket="scan-snapshots", service_account=b"{}"
        ),
    )
    runtime._docker_client = docker_client
    for name in [
        "_create_network",
        "_start_services",
        "_check_services_healthy",
        "_restore_snapshot",
        "_inject_assets",
        "_wait_log_streamer",
        "cleanup",
    ]:
        mocker.patch.object(runtime, name)
    return runtime
