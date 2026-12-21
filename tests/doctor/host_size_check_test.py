"""Unit tests for the Host size doctor check."""

from pytest_mock import plugin

from ostorlab.doctor import check
from ostorlab.doctor import host_size_check

GIB = 1024**3


def _mock_host(mocker: plugin.MockerFixture, cpus: int, memory_gib: float) -> None:
    mocker.patch("psutil.cpu_count", return_value=cpus)
    memory = mocker.MagicMock()
    memory.total = int(memory_gib * GIB)
    mocker.patch("psutil.virtual_memory", return_value=memory)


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
