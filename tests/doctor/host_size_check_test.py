"""Unit tests for the Host size doctor check."""

import collections

from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import host_size_check

GIB = 1024**3
_Memory = collections.namedtuple("_Memory", ["total"])


def _mock_host(mocker: plugin.MockerFixture, cpus: int, memory_gib: float) -> None:
    mocker.patch("psutil.cpu_count", return_value=cpus)
    mocker.patch(
        "psutil.virtual_memory", return_value=_Memory(total=int(memory_gib * GIB))
    )


def testCheckHostSize_whenLargeEnough_returnsOk(mocker: plugin.MockerFixture) -> None:
    _mock_host(mocker, cpus=16, memory_gib=64)

    result = host_size_check.check_host_size(check.Context())

    assert result.status == check.Status.OK
    assert result.summary == "16 CPUs, 64 GB of memory"


def testCheckHostSize_whenSmall_returnsWarningNeverError(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_host(mocker, cpus=4, memory_gib=16)

    result = host_size_check.check_host_size(check.Context())

    assert result.status == check.Status.WARNING
    assert result.details == [
        "4 CPUs, 8 recommended.",
        "16 GB of memory, 32 GB recommended.",
    ]


def testCheckHostSize_whenA32GbMachineReportsSlightlyLess_returnsOk(
    mocker: plugin.MockerFixture,
) -> None:
    _mock_host(mocker, cpus=8, memory_gib=30.6)

    result = host_size_check.check_host_size(check.Context())

    assert result.status == check.Status.OK


def testCheckHostSize_whenMemoryCannotBeRead_returnsWarning(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("psutil.cpu_count", return_value=8)
    mocker.patch("psutil.virtual_memory", side_effect=OSError("no /proc/meminfo"))

    result = host_size_check.check_host_size(check.Context())

    assert result.status == check.Status.WARNING
    assert result.details == ["no /proc/meminfo"]
