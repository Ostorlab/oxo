"""Unit tests for running the doctor checks."""

import functools
import logging

import pytest
from pytest_mock import plugin

from ostorlab.doctor import account_check
from ostorlab.doctor import check
from ostorlab.doctor import container_network_check
from ostorlab.doctor import disk_check
from ostorlab.doctor import docker_check
from ostorlab.doctor import doctor
from ostorlab.doctor import host_size_check
from ostorlab.doctor import logs_check
from ostorlab.doctor import ostorlab_services_check
from ostorlab.doctor import scanner_check


def _ok(context: check.Context | None = None) -> check.CheckResult:
    return check.CheckResult(name="Disk", status=check.Status.OK, summary="fine")


def _crash(context: check.Context) -> check.CheckResult:
    raise RuntimeError("boom")


def testRunChecks_whenOneCheckCrashes_reportsItAsErrorAndRunsTheOthers() -> None:
    checks = [_crash, _ok]

    results = doctor.run_checks(check.Context(), checks)

    assert len(results) == 2
    assert results[0].status == check.Status.ERROR
    assert results[0].summary == "could not run: RuntimeError boom"
    assert (
        results[0].fix
        == "Send the output of oxo -d scanner doctor to Ostorlab support."
    )
    assert results[1].status == check.Status.OK


def _not_applicable(context: check.Context) -> check.CheckResult | None:
    return None


def testRunChecks_whenACheckDoesNotApply_leavesItOut() -> None:
    checks = [_not_applicable, _ok]

    results = doctor.run_checks(check.Context(), checks)

    assert [result.name for result in results] == ["Disk"]


def testRunChecks_whenACheckWithoutNameCrashes_reportsItUnderItsTypeName() -> None:
    checks = [functools.partial(_crash)]

    results = doctor.run_checks(check.Context(), checks)

    assert len(results) == 1
    assert results[0].name == "partial"
    assert results[0].status == check.Status.ERROR


def _crash_without_message(context: check.Context) -> check.CheckResult:
    raise AssertionError()


def testRunChecks_whenACheckCrashesWithoutMessage_reportsTheExceptionType() -> None:
    checks = [_crash_without_message]

    results = doctor.run_checks(check.Context(), checks)

    assert results[0].summary == "could not run: AssertionError"


def testDefaultChecks_always_runsTheDiskCheckAfterTheDockerCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert disk_check.check_disk in checks
    # The disk check leaves out the Docker failure the Docker check reports first.
    assert checks.index(docker_check.check_docker) < checks.index(disk_check.check_disk)


def testDefaultChecks_always_includesTheHostSizeCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert host_size_check.check_host_size in checks


def testRunChecks_whenACheckCrashes_logsTheTracebackOnlyAtDebugLevel(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="ostorlab.doctor.doctor")

    doctor.run_checks(check.Context(), [_crash])

    assert [record.levelno for record in caplog.records] == [logging.DEBUG]
    assert caplog.records[0].exc_info is not None


def testDefaultChecks_always_includesTheOstorlabServicesCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert ostorlab_services_check.check_ostorlab_services in checks


def testDefaultChecks_always_includesTheDockerCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert docker_check.check_docker in checks


def testDefaultChecks_always_includesTheContainerNetworkCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert container_network_check.check_container_network in checks


def testDefaultChecks_always_includesTheAccountCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert account_check.check_account in checks


def testDefaultChecks_always_includesTheLogsCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert logs_check.check_logs in checks


def testRunChecks_whenARealCheckCrashes_reportsItUnderItsDisplayNameWithTheReason(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.doctor.host_size_check.psutil.virtual_memory",
        side_effect=KeyError("MemTotal"),
    )

    results = doctor.run_checks(check.Context(), [host_size_check.check_host_size])

    assert results[0].name == "Host size"
    assert results[0].summary == "could not run: KeyError 'MemTotal'"


def testDefaultChecks_always_includesTheScannerCheck() -> None:
    checks = doctor.DEFAULT_CHECKS

    assert scanner_check.check_scanner in checks
