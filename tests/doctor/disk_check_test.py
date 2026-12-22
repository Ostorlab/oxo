"""Unit tests for the Disk doctor check."""

import collections

import pytest
from docker import errors
from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import disk_check

_Usage = collections.namedtuple("_Usage", ["total", "used", "free"])
GIB = 1024**3


def _mock_docker_root(
    mocker: plugin.MockerFixture, root: str = "/var/lib/docker"
) -> None:
    client = mocker.MagicMock()
    client.info.return_value = {"DockerRootDir": root}
    mocker.patch("ostorlab.doctor.disk_check.docker.from_env", return_value=client)


def _mock_free(
    mocker: plugin.MockerFixture, free_gib: int, total_gib: int = 500
) -> None:
    mocker.patch(
        "ostorlab.doctor.disk_check.shutil.disk_usage",
        return_value=_Usage(
            total_gib * GIB, (total_gib - free_gib) * GIB, free_gib * GIB
        ),
    )


def testCheckDisk_whenEnoughSpace_returnsOk(mocker: plugin.MockerFixture) -> None:
    _mock_docker_root(mocker)
    _mock_free(mocker, free_gib=200)

    result = disk_check.check_disk(check.Context())

    assert result is not None
    assert result.status == check.Status.OK
    assert result.summary == "200 GB free of 500 GB in /var/lib/docker"


def testCheckDisk_whenBelowMinimum_returnsErrorWithFix(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_docker_root(mocker)
    _mock_free(mocker, free_gib=18)

    result = disk_check.check_disk(check.Context())

    assert result is not None
    assert result.status == check.Status.ERROR
    assert result.summary == "18 GB free of 500 GB in /var/lib/docker"
    assert result.details == ["Scans need at least 30 GB free to download the agents."]
    assert (
        result.fix == "Free 12 GB on the disk holding /var/lib/docker, or grow it. "
        "A scanner should have 250 GB for Docker images."
    )


def testCheckDisk_whenBelowRecommended_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_docker_root(mocker)
    _mock_free(mocker, free_gib=60)

    result = disk_check.check_disk(check.Context())

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.summary == "60 GB free of 500 GB in /var/lib/docker"
    assert result.details == ["Large scans may need up to 100 GB free."]
    assert result.fix == (
        "Free 40 GB on the disk holding /var/lib/docker, or grow it. "
        "A scanner should have 250 GB for Docker images."
    )


def testCheckDisk_whenDockerRootUnreadable_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_docker_root(mocker, root="/var/lib/docker")
    mocker.patch(
        "ostorlab.doctor.disk_check.shutil.disk_usage", side_effect=FileNotFoundError()
    )

    result = disk_check.check_disk(check.Context())

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.summary == "could not read the free space of /var/lib/docker"
    assert result.fix == (
        "Check that the disk holding /var/lib/docker has at least 100 GB free: "
        "df -h /var/lib/docker on the Docker host, or the disk image size in Docker Desktop settings."
    )


def testCheckDisk_whenDockerDoesNotAnswer_isLeftOut(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.disk_check.docker.from_env",
        side_effect=errors.DockerException("down"),
    )

    result = disk_check.check_disk(check.Context())

    assert result is None


@pytest.mark.parametrize("info", [{}, {"DockerRootDir": ""}])
def testCheckDisk_whenDockerAnswersWithoutItsRootDir_returnsWarning(
    mocker: plugin.MockerFixture, info: dict[str, str]
) -> None:
    client = mocker.MagicMock()
    client.info.return_value = info
    mocker.patch("ostorlab.doctor.disk_check.docker.from_env", return_value=client)

    result = disk_check.check_disk(check.Context())

    assert result is not None
    assert result.status == check.Status.WARNING
    assert result.summary == "Docker does not say where it stores its images"
    assert result.fix == (
        "Check that the Docker data disk has at least 100 GB free: docker info shows the Docker Root Dir, "
        "then df -h on it, or the disk image size in Docker Desktop settings."
    )
    assert result.details == []
