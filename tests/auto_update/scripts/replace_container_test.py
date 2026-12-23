"""Unit tests for the replace container script."""

from click import testing as click_testing
from docker import errors as docker_errors
from pytest_mock import plugin

from ostorlab.auto_update.scripts import replace_container

CONTAINER_ID = "a" * 64


def testReplaceContainer_whenNewContainerRuns_recreatesItWithTheSameConfigurationAndRemovesTheOldOne(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.auto_update.scripts.replace_container.time.sleep")
    docker_client = mocker.MagicMock()
    docker_client.api.api_version = "1.44"
    docker_client.images.get.return_value.attrs = {
        "Config": {
            "Env": ["PATH=/usr/local/bin", "OXO_DOCKER_IMAGE=true"],
            "Entrypoint": ["ostorlab"],
            "Cmd": ["python3"],
            "Labels": None,
        }
    }
    old_container = mocker.MagicMock()
    old_container.id = CONTAINER_ID
    old_container.name = "oxo-scanner"
    old_container.attrs = {
        "Image": "sha256:old",
        "Config": {
            "Image": "ostorlab/oxo:latest",
            "Hostname": CONTAINER_ID[:12],
            "Env": ["PATH=/usr/local/bin", "OXO_DOCKER_IMAGE=true", "MODE=scanner"],
            "Entrypoint": ["ostorlab"],
            "Cmd": ["--auto-update", "scanner", "--no-daemon"],
            "Labels": {"owner": "security"},
        },
        "HostConfig": {"NetworkMode": "scanners", "RestartPolicy": {"Name": "always"}},
        "NetworkSettings": {
            "Networks": {
                "scanners": {"Aliases": ["scanner", CONTAINER_ID[:12]]},
                "monitoring": {"Aliases": None},
            }
        },
    }
    new_container = mocker.MagicMock()
    new_container.status = "running"
    docker_client.containers.get.side_effect = [old_container, new_container]
    docker_client.api.create_container.return_value = {"Id": "new-id"}
    calls = mocker.MagicMock()
    calls.attach_mock(old_container.rename, "rename")
    calls.attach_mock(old_container.stop, "stop")
    calls.attach_mock(docker_client.api.create_container, "create_container")

    replaced = replace_container.ContainerReplacer(
        docker_client=docker_client
    ).replace_container(container_id=CONTAINER_ID)

    assert replaced is True
    assert [call[0] for call in calls.mock_calls] == [
        "rename",
        "stop",
        "create_container",
    ]
    docker_client.images.get.assert_called_once_with(name="sha256:old")
    old_container.rename.assert_called_once_with(name="oxo-scanner-replaced")
    create_arguments = docker_client.api.create_container.call_args.kwargs
    assert create_arguments["image"] == "ostorlab/oxo:latest"
    assert create_arguments["name"] == "oxo-scanner"
    assert create_arguments["environment"] == ["MODE=scanner"]
    assert create_arguments["command"] == ["--auto-update", "scanner", "--no-daemon"]
    assert create_arguments["labels"] == {"owner": "security"}
    assert create_arguments["host_config"] == old_container.attrs["HostConfig"]
    assert "entrypoint" not in create_arguments
    assert "hostname" not in create_arguments
    assert create_arguments["networking_config"]["EndpointsConfig"]["scanners"][
        "Aliases"
    ] == ["scanner"]
    docker_client.api.connect_container_to_network.assert_called_once_with(
        container="new-id",
        net_id="monitoring",
        aliases=None,
        ipv4_address=None,
        ipv6_address=None,
    )
    new_container.start.assert_called_once()
    old_container.remove.assert_called_once_with(force=True)


def testReplaceContainer_whenNewContainerDoesNotRun_restoresTheOldOne(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.auto_update.scripts.replace_container.time.sleep")
    docker_client = mocker.MagicMock()
    docker_client.images.get.return_value.attrs = {"Config": {}}
    old_container = mocker.MagicMock()
    old_container.id = CONTAINER_ID
    old_container.name = "oxo-scanner"
    old_container.attrs = {
        "Image": "sha256:old",
        "Config": {"Image": "ostorlab/oxo:latest"},
        "HostConfig": {"NetworkMode": "default"},
        "NetworkSettings": {"Networks": {"bridge": {"Aliases": None}}},
    }
    new_container = mocker.MagicMock()
    new_container.status = "exited"
    docker_client.containers.get.side_effect = [old_container, new_container]
    docker_client.api.create_container.return_value = {"Id": "new-id"}

    replaced = replace_container.ContainerReplacer(
        docker_client=docker_client
    ).replace_container(container_id=CONTAINER_ID)

    assert replaced is False
    new_container.remove.assert_called_once_with(force=True)
    assert old_container.rename.call_args_list == [
        mocker.call(name="oxo-scanner-replaced"),
        mocker.call(name="oxo-scanner"),
    ]
    old_container.start.assert_called_once()
    old_container.remove.assert_not_called()


def testReplaceContainer_whenNewContainerFailsToStart_removesItAndRestoresTheOldOne(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.auto_update.scripts.replace_container.time.sleep")
    docker_client = mocker.MagicMock()
    docker_client.images.get.return_value.attrs = {"Config": {}}
    old_container = mocker.MagicMock()
    old_container.id = CONTAINER_ID
    old_container.name = "oxo-scanner"
    old_container.attrs = {
        "Image": "sha256:old",
        "Config": {"Image": "ostorlab/oxo:latest"},
        "HostConfig": {"NetworkMode": "default"},
        "NetworkSettings": {"Networks": {"bridge": {"Aliases": None}}},
    }
    new_container = mocker.MagicMock()
    new_container.start.side_effect = docker_errors.APIError(
        "port is already allocated"
    )
    docker_client.containers.get.side_effect = [old_container, new_container]
    docker_client.api.create_container.return_value = {"Id": "new-id"}
    calls = mocker.MagicMock()
    calls.attach_mock(docker_client.api.remove_container, "remove_container")
    calls.attach_mock(old_container.rename, "rename")

    replaced = replace_container.ContainerReplacer(
        docker_client=docker_client
    ).replace_container(container_id=CONTAINER_ID)

    assert replaced is False
    docker_client.api.remove_container.assert_called_once_with(
        container="new-id", force=True
    )
    assert [call[0] for call in calls.mock_calls] == [
        "rename",
        "remove_container",
        "rename",
    ]
    assert old_container.rename.call_args_list == [
        mocker.call(name="oxo-scanner-replaced"),
        mocker.call(name="oxo-scanner"),
    ]
    old_container.start.assert_called_once()


def testReplaceContainer_whenNewContainerIsAutoRemovedAfterExiting_restoresTheOldOne(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.auto_update.scripts.replace_container.time.sleep")
    docker_client = mocker.MagicMock()
    docker_client.images.get.return_value.attrs = {"Config": {}}
    old_container = mocker.MagicMock()
    old_container.id = CONTAINER_ID
    old_container.name = "oxo-scanner"
    old_container.attrs = {
        "Image": "sha256:old",
        "Config": {"Image": "ostorlab/oxo:latest"},
        "HostConfig": {"NetworkMode": "default", "AutoRemove": True},
        "NetworkSettings": {"Networks": {"bridge": {"Aliases": None}}},
    }
    new_container = mocker.MagicMock()
    new_container.reload.side_effect = docker_errors.NotFound("No such container")
    new_container.remove.side_effect = docker_errors.NotFound("No such container")
    docker_client.containers.get.side_effect = [old_container, new_container]
    docker_client.api.create_container.return_value = {"Id": "new-id"}

    replaced = replace_container.ContainerReplacer(
        docker_client=docker_client
    ).replace_container(container_id=CONTAINER_ID)

    assert replaced is False
    assert old_container.rename.call_args_list == [
        mocker.call(name="oxo-scanner-replaced"),
        mocker.call(name="oxo-scanner"),
    ]
    old_container.start.assert_called_once()
    old_container.remove.assert_not_called()


def testReplaceContainer_whenOldContainerWasRemovedOnStop_recreatesItOnTheOldImage(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.auto_update.scripts.replace_container.time.sleep")
    docker_client = mocker.MagicMock()
    docker_client.images.get.return_value.attrs = {"Config": {}}
    old_container = mocker.MagicMock()
    old_container.id = CONTAINER_ID
    old_container.name = "oxo-scanner"
    old_container.attrs = {
        "Image": "sha256:old",
        "Config": {"Image": "ostorlab/oxo:latest"},
        "HostConfig": {"NetworkMode": "default", "AutoRemove": True},
        "NetworkSettings": {"Networks": {"bridge": {"Aliases": None}}},
    }
    old_container.rename.side_effect = [None, docker_errors.NotFound("removed")]
    new_container = mocker.MagicMock()
    new_container.status = "exited"
    restored_container = mocker.MagicMock()
    docker_client.containers.get.side_effect = [
        old_container,
        new_container,
        restored_container,
    ]
    docker_client.api.create_container.return_value = {"Id": "new-id"}

    replaced = replace_container.ContainerReplacer(
        docker_client=docker_client
    ).replace_container(container_id=CONTAINER_ID)

    assert replaced is False
    assert [
        call.kwargs["image"]
        for call in docker_client.api.create_container.call_args_list
    ] == ["ostorlab/oxo:latest", "sha256:old"]
    restored_container.start.assert_called_once()


def testMain_whenContainerIsRestored_exitsWithOne(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.auto_update.scripts.replace_container.docker.from_env")
    replace_mock = mocker.patch.object(
        replace_container.ContainerReplacer, "replace_container", return_value=False
    )

    result = click_testing.CliRunner().invoke(
        replace_container.main, ["--container-id", CONTAINER_ID]
    )

    assert result.exit_code == 1
    replace_mock.assert_called_once_with(container_id=CONTAINER_ID)


def testMain_whenContainerIsReplaced_exitsWithoutError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("ostorlab.auto_update.scripts.replace_container.docker.from_env")
    mocker.patch.object(
        replace_container.ContainerReplacer, "replace_container", return_value=True
    )

    result = click_testing.CliRunner().invoke(
        replace_container.main, ["--container-id", CONTAINER_ID]
    )

    assert result.exit_code == 0, result.output


def testMain_whenContainerIdIsMissing_exitsWithAUsageError(
    mocker: plugin.MockerFixture,
) -> None:
    replace_mock = mocker.patch.object(
        replace_container.ContainerReplacer, "replace_container"
    )

    result = click_testing.CliRunner().invoke(replace_container.main, [])

    assert result.exit_code == 2
    replace_mock.assert_not_called()
