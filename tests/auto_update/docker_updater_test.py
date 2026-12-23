"""Unit tests for the Docker updater."""

import pathlib

import pytest
from docker import errors as docker_errors
from pytest_mock import plugin

from ostorlab.auto_update import docker_updater

CONTAINER_ID = "a" * 64


def testIsRunningInOfficialDockerImage_whenImageVariableIsNotSet_returnsFalse(
    installed_with_pip: None,
) -> None:
    assert docker_updater.is_running_in_official_docker_image() is False


@pytest.mark.parametrize("value", ["false", ""])
def testIsRunningInOfficialDockerImage_whenImageVariableIsNotTrue_returnsFalse(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("OXO_DOCKER_IMAGE", value)

    assert docker_updater.is_running_in_official_docker_image() is False


def testIsRunningInOfficialDockerImage_whenImageVariableIsSet_returnsTrue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OXO_DOCKER_IMAGE", "true")

    assert docker_updater.is_running_in_official_docker_image() is True


def testIsRunningInDockerContainer_whenDockerEnvironmentFileExists_returnsTrue(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    docker_environment_file = tmp_path / ".dockerenv"
    docker_environment_file.touch()
    mocker.patch(
        "ostorlab.auto_update.docker_updater.DOCKER_ENVIRONMENT_FILE",
        str(docker_environment_file),
    )

    assert docker_updater.is_running_in_docker_container() is True


def testIsRunningInDockerContainer_whenDockerEnvironmentFileIsMissing_returnsFalse(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    mocker.patch(
        "ostorlab.auto_update.docker_updater.DOCKER_ENVIRONMENT_FILE",
        str(tmp_path / ".dockerenv"),
    )

    assert docker_updater.is_running_in_docker_container() is False


def testCurrentContainer_whenMountinfoHasTheContainerHostnameMount_getsThatContainer(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    mountinfo_file = tmp_path / "mountinfo"
    mountinfo_file.write_text(
        f"1 2 0:3 /var/lib/docker/containers/{'b' * 64}/data /data rw\n"
        f"4 2 0:3 /var/lib/docker/containers/{CONTAINER_ID}/hostname /etc/hostname rw\n"
    )
    mocker.patch(
        "ostorlab.auto_update.docker_updater.MOUNTINFO_FILE", str(mountinfo_file)
    )
    docker_client = mocker.MagicMock()

    container = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).current_container

    docker_client.containers.get.assert_called_once_with(container_id=CONTAINER_ID)
    assert container is docker_client.containers.get.return_value


def testCurrentContainer_whenReadTwice_looksUpTheContainerOnce(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    mountinfo_file = tmp_path / "mountinfo"
    mountinfo_file.write_text(
        f"4 2 0:3 /var/lib/docker/containers/{CONTAINER_ID}/hostname /etc/hostname rw\n"
    )
    mocker.patch(
        "ostorlab.auto_update.docker_updater.MOUNTINFO_FILE", str(mountinfo_file)
    )
    docker_client = mocker.MagicMock()
    updater = docker_updater.DockerUpdater(docker_client=docker_client)

    first_container = updater.current_container
    second_container = updater.current_container

    assert first_container is second_container
    docker_client.containers.get.assert_called_once()


def testCurrentContainer_whenMountinfoCannotBeRead_returnsNoneWithoutAskingDocker(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    mocker.patch(
        "ostorlab.auto_update.docker_updater.MOUNTINFO_FILE", str(tmp_path / "absent")
    )
    docker_client = mocker.MagicMock()

    container = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).current_container

    assert container is None
    docker_client.containers.get.assert_not_called()


def testCurrentContainer_whenMountinfoHasNoContainerHostnameMount_returnsNone(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    mountinfo_file = tmp_path / "mountinfo"
    mountinfo_file.write_text("1 2 0:3 / / rw\n")
    mocker.patch(
        "ostorlab.auto_update.docker_updater.MOUNTINFO_FILE", str(mountinfo_file)
    )
    docker_client = mocker.MagicMock()

    container = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).current_container

    assert container is None
    docker_client.containers.get.assert_not_called()


def testCurrentContainer_whenDockerCannotFindIt_returnsNone(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    mountinfo_file = tmp_path / "mountinfo"
    mountinfo_file.write_text(
        f"4 2 0:3 /var/lib/docker/containers/{CONTAINER_ID}/hostname /etc/hostname rw\n"
    )
    mocker.patch(
        "ostorlab.auto_update.docker_updater.MOUNTINFO_FILE", str(mountinfo_file)
    )
    docker_client = mocker.MagicMock()
    docker_client.containers.get.side_effect = docker_errors.NotFound("absent")

    container = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).current_container

    assert container is None


def testCanUpdateCurrentContainer_whenContainerIsStandalone_returnsTrue(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    container = mocker.MagicMock()
    container.labels = {}
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    can_update = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).can_update_current_container()

    assert can_update is True


def testCanUpdateCurrentContainer_whenContainerIsASwarmTask_returnsTrue(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    container = mocker.MagicMock()
    container.labels = {
        "com.docker.swarm.service.id": "service-id",
        "com.docker.stack.namespace": "oxo",
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    can_update = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).can_update_current_container()

    assert can_update is True


def testCanUpdateCurrentContainer_whenStartedByCompose_returnsFalse(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    container = mocker.MagicMock()
    container.labels = {"com.docker.compose.project": "oxo"}
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    can_update = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).can_update_current_container()

    assert can_update is False


def testCanUpdateCurrentContainer_whenContainerIsNotFound_returnsFalse(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=None,
    )

    can_update = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).can_update_current_container()

    assert can_update is False


def testPullLatestImage_whenTagPointsToANewerImage_pullsItAndReturnsTrue(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.images.pull.return_value.id = "sha256:new"
    container = mocker.MagicMock()
    container.attrs = {
        "Image": "sha256:old",
        "Config": {"Image": "ostorlab/oxo:latest"},
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    pulled = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).pull_latest_image()

    assert pulled is True
    docker_client.images.pull.assert_called_once_with(
        repository="ostorlab/oxo", tag="latest"
    )


def testPullLatestImage_whenImageHasNoTag_pullsTheLatestTag(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.images.pull.return_value.id = "sha256:same"
    container = mocker.MagicMock()
    container.attrs = {
        "Image": "sha256:same",
        "Config": {"Image": "ostorlab/oxo"},
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    pulled = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).pull_latest_image()

    assert pulled is False
    docker_client.images.pull.assert_called_once_with(
        repository="ostorlab/oxo", tag="latest"
    )


def testPullLatestImage_whenImageIsPinnedToADigest_doesNotPull(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    container = mocker.MagicMock()
    container.attrs = {
        "Image": "sha256:pinned",
        "Config": {"Image": "ostorlab/oxo@sha256:pinned"},
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    pulled = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).pull_latest_image()

    assert pulled is False
    docker_client.images.pull.assert_not_called()


def testUpdateCurrentContainer_whenSwarmServiceTagHasANewDigest_updatesTheServiceImage(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    container = mocker.MagicMock()
    container.labels = {"com.docker.swarm.service.id": "service-id"}
    service = docker_client.services.get.return_value
    service.id = "service-id"
    service.version = 7
    service.attrs = {
        "Spec": {
            "TaskTemplate": {
                "ContainerSpec": {"Image": "ostorlab/oxo:latest@sha256:old"}
            }
        }
    }
    docker_client.api.inspect_distribution.return_value = {
        "Descriptor": {"digest": "sha256:new"}
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    updated = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).update_current_container()

    assert updated is True
    docker_client.api.inspect_distribution.assert_called_once_with(
        image="ostorlab/oxo:latest"
    )
    docker_client.api.update_service.assert_called_once_with(
        service="service-id",
        version=7,
        task_template={"ContainerSpec": {"Image": "ostorlab/oxo:latest@sha256:new"}},
        fetch_current_spec=True,
    )
    docker_client.images.pull.assert_not_called()
    docker_client.containers.run.assert_not_called()


@pytest.mark.parametrize(
    "service_image", ["ostorlab/oxo@sha256:old", "localhost:5000/oxo@sha256:old"]
)
def testUpdateCurrentContainer_whenSwarmServiceImageIsPinnedToADigest_doesNotUpdateTheService(
    mocker: plugin.MockerFixture, service_image: str
) -> None:
    docker_client = mocker.MagicMock()
    container = mocker.MagicMock()
    container.labels = {"com.docker.swarm.service.id": "service-id"}
    docker_client.services.get.return_value.attrs = {
        "Spec": {"TaskTemplate": {"ContainerSpec": {"Image": service_image}}}
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    updated = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).update_current_container()

    assert updated is False
    docker_client.api.inspect_distribution.assert_not_called()
    docker_client.api.update_service.assert_not_called()


def testUpdateCurrentContainer_whenSwarmServiceRunsTheLatestDigest_doesNotUpdateTheService(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    container = mocker.MagicMock()
    container.labels = {"com.docker.swarm.service.id": "service-id"}
    docker_client.services.get.return_value.attrs = {
        "Spec": {
            "TaskTemplate": {
                "ContainerSpec": {"Image": "ostorlab/oxo:latest@sha256:same"}
            }
        }
    }
    docker_client.api.inspect_distribution.return_value = {
        "Descriptor": {"digest": "sha256:same"}
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    updated = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).update_current_container()

    assert updated is False
    docker_client.api.update_service.assert_not_called()


def testUpdateCurrentContainer_whenStandaloneContainerHasANewerImage_startsTheReplacementScriptInAHelper(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.images.pull.return_value.id = "sha256:new"
    container = mocker.MagicMock()
    container.id = CONTAINER_ID
    container.labels = {}
    container.attrs = {
        "Image": "sha256:old",
        "Config": {"Image": "ostorlab/oxo:latest"},
        "Mounts": [
            {
                "Source": "/run/docker.sock",
                "Destination": "/var/run/docker.sock",
            }
        ],
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )
    sleep_mock = mocker.patch("ostorlab.auto_update.docker_updater.time.sleep")

    updated = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).update_current_container()

    assert updated is False
    sleep_mock.assert_called_once_with(
        docker_updater.CONTAINER_REPLACEMENT_WAIT.total_seconds()
    )
    run_arguments = docker_client.containers.run.call_args.kwargs
    assert run_arguments["image"] == "sha256:old"
    assert run_arguments["entrypoint"][:2] == ["python", "-c"]
    assert "class ContainerReplacer" in run_arguments["entrypoint"][2]
    assert run_arguments["command"] == ["--container-id", CONTAINER_ID]
    assert run_arguments["volumes"] == {
        "/run/docker.sock": {"bind": "/var/run/docker.sock", "mode": "rw"}
    }
    assert run_arguments["auto_remove"] is True


def testUpdateCurrentContainer_whenDockerSocketIsNotMounted_doesNotStartTheHelper(
    mocker: plugin.MockerFixture,
) -> None:
    docker_client = mocker.MagicMock()
    docker_client.images.pull.return_value.id = "sha256:new"
    container = mocker.MagicMock()
    container.labels = {}
    container.attrs = {
        "Image": "sha256:old",
        "Config": {"Image": "ostorlab/oxo:latest"},
        "Mounts": [],
    }
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=container,
    )

    updated = docker_updater.DockerUpdater(
        docker_client=docker_client
    ).update_current_container()

    assert updated is False
    docker_client.containers.run.assert_not_called()
