"""Unit tests for the Docker doctor check."""

from typing import Any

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


def testCheckDocker_whenInfoFails_returnsErrorWithDetail(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_requirements(mocker)
    client = mocker.MagicMock()
    client.info.side_effect = errors.DockerException("socket closed")
    mocker.patch("ostorlab.doctor.docker_check.docker.from_env", return_value=client)

    result = docker_check.check_docker(check.Context())

    assert result.status == check.Status.ERROR
    assert result.details == ["socket closed"]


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
