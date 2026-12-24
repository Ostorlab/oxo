"""Unit tests for the Docker doctor check."""

import datetime
from typing import Any

import pytest
from docker import errors
from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import docker_check

_CHECKER = "ostorlab.doctor.docker_check.docker_requirements_checker"


def _mock_requirements(
    mocker: plugin.MockerFixture,
    arch: bool = True,
    installed: bool = True,
    permitted: bool = True,
    working: bool = True,
) -> None:
    mocker.patch(
        "ostorlab.doctor.docker_check.shutil.which", return_value="/usr/bin/docker"
    )
    mocker.patch(f"{_CHECKER}.is_sys_arch_supported", return_value=arch)
    mocker.patch(f"{_CHECKER}.is_docker_installed", return_value=installed)
    mocker.patch(f"{_CHECKER}.is_user_permitted", return_value=permitted)
    mocker.patch(f"{_CHECKER}.is_docker_working", return_value=working)


def _mock_info(mocker: plugin.MockerFixture, info: dict[str, Any]) -> None:
    client = mocker.MagicMock()
    client.info.return_value = info
    mocker.patch("ostorlab.doctor.docker_check.docker.from_env", return_value=client)


def testCheckDocker_whenSwarmManagerActive_returnsOk(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_info(
        mocker,
        {
            "ServerVersion": "27.3.1",
            "Swarm": {"LocalNodeState": "active", "ControlAvailable": True},
        },
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK
    assert result.summary == "Docker 27.3.1, swarm mode active"
    assert result.details == []


def testCheckDocker_whenDockerNotInstalled_returnsErrorWithInstallFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker, working=False)
    mocker.patch("ostorlab.doctor.docker_check.shutil.which", return_value=None)

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.summary == "Docker is not installed"
    assert result.fix is not None and "install" in result.fix.lower()


def testCheckDocker_whenDockerNotRunning_returnsErrorWithStartFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker, installed=False)

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.summary == "Docker is not running"
    assert result.fix is not None and "systemctl start docker" in result.fix


def testCheckDocker_whenUserNotPermitted_returnsErrorWithDockerGroupFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker, permitted=False)

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.fix is not None and "usermod -aG docker" in result.fix


def testCheckDocker_whenNoDockerCliAndDaemonStopped_returnsNotRunning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker, installed=False, working=False)
    mocker.patch("ostorlab.doctor.docker_check.shutil.which", return_value=None)

    result = docker_check.check_docker(check.Context())

    assert result.summary == "Docker is not running"


def testCheckDocker_whenNoDockerCliAndSocketNotAllowed_returnsDockerGroupFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker, permitted=False, working=False)
    mocker.patch("ostorlab.doctor.docker_check.shutil.which", return_value=None)

    result = docker_check.check_docker(check.Context())

    assert result.summary == "the current user is not allowed to use Docker"
    assert result.fix is not None and "usermod -aG docker" in result.fix


def testCheckDocker_whenArchNotSupported_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker, arch=False)

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.summary == "CPU architecture not supported"


def testCheckDocker_whenSwarmInactive_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_info(
        mocker, {"ServerVersion": "27.3.1", "Swarm": {"LocalNodeState": "inactive"}}
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.WARNING
    assert result.fix is not None and "docker swarm init" in result.fix


def testCheckDocker_whenNodeIsSwarmWorker_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_info(
        mocker,
        {
            "ServerVersion": "27.3.1",
            "Swarm": {"LocalNodeState": "active", "ControlAvailable": False},
        },
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.summary == "Docker 27.3.1, this node is not a swarm manager"


@pytest.mark.parametrize(
    "message,detail",
    [
        ("socket closed", "socket closed"),
        (
            (
                "Error while fetching server API version: HTTPConnectionPool(host='localhost', port=2375): "
                "Max retries exceeded with url: /version (Caused by NewConnectionError("
                "'<urllib3.connection.HTTPConnection object at 0x7f0>: Failed to establish a new connection: "
                "[Errno 111] Connection refused'))"
            ),
            "the connection is refused",
        ),
    ],
)
def testCheckDocker_whenInfoFails_returnsErrorWithDetail(
    mocker: plugin.MockerFixture, message: str, detail: str
) -> None:
    _mock_requirements(mocker)
    client = mocker.MagicMock()
    client.info.side_effect = errors.DockerException(message)
    mocker.patch("ostorlab.doctor.docker_check.docker.from_env", return_value=client)

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.details == [detail]


def testCheckDocker_whenDockerDoesNotAnswer_returnsError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker, working=False)

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.summary == "Docker does not answer"


def testCheckDocker_whenSwarmLocked_returnsErrorWithUnlockFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_info(
        mocker, {"ServerVersion": "27.3.1", "Swarm": {"LocalNodeState": "locked"}}
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.fix is not None and "docker swarm unlock" in result.fix


def testCheckDocker_whenSwarmInError_returnsErrorWithTheSwarmError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_info(
        mocker,
        {
            "ServerVersion": "27.3.1",
            "Swarm": {"LocalNodeState": "error", "Error": "manager unreachable"},
        },
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.summary == "Docker 27.3.1, swarm is in the error state"
    assert "manager unreachable" in result.details


def testCheckDocker_whenNoDockerCliButSocketMounted_returnsOk(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    mocker.patch("ostorlab.doctor.docker_check.shutil.which", return_value=None)
    _mock_info(
        mocker,
        {
            "ServerVersion": "27.3.1",
            "Swarm": {"LocalNodeState": "active", "ControlAvailable": True},
        },
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK


_ACTIVE_SWARM = {
    "ServerVersion": "27.3.1",
    "Swarm": {"LocalNodeState": "active", "ControlAvailable": True},
}


# Older than docker_check.RECENT, whatever the date the tests run on.
_LONG_AGO = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=1)).strftime(
    "%Y-%m-%dT%H:%M:%S.123456789Z"
)


def _service(
    mocker: plugin.MockerFixture,
    name: str,
    universe: str,
    state: str,
    network: str | None = None,
    created: str = _LONG_AGO,
) -> Any:
    service = mocker.MagicMock()
    service.name = name
    spec: dict[str, Any] = {"Labels": {"ostorlab.universe": universe}}
    if network is not None:
        spec["TaskTemplate"] = {"Networks": [{"Target": network}]}
    service.attrs = {"Spec": spec, "CreatedAt": created}
    service.tasks.return_value = [{"Status": {"State": state}}]
    return service


def _network(
    mocker: plugin.MockerFixture,
    name: str,
    containers: dict[str, Any] | None = None,
    created: str = _LONG_AGO,
) -> Any:
    network = mocker.MagicMock()
    network.name = name
    network.id = f"id-{name}"
    network.attrs = {"Created": created, "Containers": containers or {}}
    return network


def _mock_swarm(
    mocker: plugin.MockerFixture, services: list[Any], networks: list[Any]
) -> Any:
    client = mocker.MagicMock()
    client.info.return_value = _ACTIVE_SWARM
    client.services.list.return_value = services
    client.networks.list.return_value = networks
    mocker.patch("ostorlab.doctor.docker_check.docker.from_env", return_value=client)
    return client


def testCheckDocker_whenAScanIsRunning_doesNotReportItAsLeftover(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_swarm(
        mocker,
        [
            _service(mocker, "mq_42", "42", "running"),
            _service(mocker, "agent_nmap_42", "42", "complete"),
        ],
        [_network(mocker, "ostorlab_local_network_42")],
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK
    assert result.summary == "Docker 27.3.1, swarm mode active"


def testCheckDocker_whenANetworkHasNoService_reportsItWithItsRemoveCommand(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_swarm(mocker, [], [_network(mocker, "ostorlab_local_network_41")])

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.WARNING
    assert "Networks of finished scans: ostorlab_local_network_41" in result.details
    assert result.fix is not None
    assert "docker network rm ostorlab_local_network_41" in result.fix
    assert "prune" not in result.fix


def testCheckDocker_whenNoServiceOfAScanRuns_reportsThemWithTheirRemoveCommand(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_swarm(
        mocker,
        [
            _service(mocker, "mq_40", "40", "failed"),
            _service(mocker, "agent_nmap_40", "40", "shutdown"),
            _service(mocker, "mq_42", "42", "running"),
        ],
        [
            _network(mocker, "ostorlab_local_network_40"),
            _network(mocker, "ostorlab_local_network_42"),
        ],
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.WARNING
    assert "Services of finished scans: mq_40, agent_nmap_40" in result.details
    assert result.fix is not None
    assert "docker service rm mq_40 agent_nmap_40" in result.fix
    assert "docker network rm ostorlab_local_network_40" in result.fix
    assert "mq_42" not in result.fix
    assert "ostorlab_local_network_42" not in result.fix


def testCheckDocker_whenListingServicesFails_skipsTheLeftovers(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    client = _mock_swarm(mocker, [], [])
    client.services.list.side_effect = errors.APIError("not a swarm manager")

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK


def testCheckDocker_whenARunningScanUsesTheNetworkUnderAnotherLabel_doesNotReportIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    agent = _service(
        mocker,
        "agent_nuclei",
        "other",
        "running",
        network="id-ostorlab_local_network_468",
    )
    agent.attrs["Spec"]["Labels"] = {}
    _mock_swarm(mocker, [agent], [_network(mocker, "ostorlab_local_network_468")])

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK


def testCheckDocker_whenContainersAreAttachedToTheNetwork_doesNotReportIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    _mock_swarm(
        mocker,
        [],
        [
            _network(
                mocker,
                "ostorlab_local_network_469",
                containers={"c1": {"Name": "agent"}},
            )
        ],
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK


def testCheckDocker_whenTheScanWasCreatedRecently_doesNotReportIt(
    mocker: plugin.MockerFixture,
) -> None:
    now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.000000000Z")
    _mock_requirements(mocker)
    _mock_swarm(
        mocker,
        [_service(mocker, "mq_470", "470", "complete", created=now)],
        [_network(mocker, "ostorlab_local_network_470", created=now)],
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK


@pytest.mark.parametrize("created", [None, "", "yesterday"])
def testIsRecent_whenTheCreationTimeIsUnknown_treatsItAsRecent(
    created: str | None,
) -> None:
    now = datetime.datetime.now(datetime.UTC)

    result = docker_check._is_recent(created, now)

    assert result is True


def testIsRecent_withAnOffset_comparesInUtc() -> None:
    # 12:30+02:00 is 10:30 UTC, two and a half hours before: not recent. Read as UTC it would be.
    now = datetime.datetime(2026, 1, 1, 13, 0, tzinfo=datetime.UTC)

    result = docker_check._is_recent("2026-01-01T12:30:00.123456789+02:00", now)

    assert result is False


def testCheckDocker_whenARunningServiceNamesTheNetwork_doesNotReportIt(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    agent = _service(
        mocker, "agent_nuclei", "other", "running", network="ostorlab_local_network_471"
    )
    agent.attrs["Spec"]["Labels"] = {}
    _mock_swarm(mocker, [agent], [_network(mocker, "ostorlab_local_network_471")])

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.OK


def testCheckDocker_whenAServiceIsRemovedWhileListed_stillReportsTheOtherLeftovers(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    removed = _service(mocker, "mq_50", "50", "running")
    removed.tasks.side_effect = errors.NotFound("service not found")
    _mock_swarm(
        mocker,
        [removed, _service(mocker, "mq_40", "40", "failed")],
        [_network(mocker, "ostorlab_local_network_40")],
    )

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.WARNING
    assert result.fix is not None
    assert "docker service rm mq_40" in result.fix
    assert "mq_50" not in result.fix
