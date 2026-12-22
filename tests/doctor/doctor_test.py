"""Unit tests for running the doctor checks."""

import functools

from ostorlab.doctor import check
from ostorlab.doctor import doctor


def _ok(context: check.Context | None = None) -> check.CheckResult:
    return check.CheckResult(name="Disk", status=check.Status.OK, summary="fine")


def _crash(context: check.Context) -> check.CheckResult:
    raise RuntimeError("boom")


def testRunChecks_whenOneCheckCrashes_reportsItAsErrorAndRunsTheOthers() -> None:
    checks = [_crash, _ok]

    results = doctor.run_checks(check.Context(), checks)

    assert len(results) == 2
    assert results[0].status == check.Status.ERROR
    assert results[0].details == ["boom"]
    assert results[1].status == check.Status.OK


def testHasErrors_whenOnlyWarnings_returnsFalse() -> None:
    results = [
        check.CheckResult(name="Host", status=check.Status.WARNING, summary="small"),
        _ok(),
    ]

    has_errors = doctor.has_errors(results)

    assert has_errors is False


def testHasErrors_whenOneError_returnsTrue() -> None:
    results = [
        check.CheckResult(name="Disk", status=check.Status.ERROR, summary="full"),
        _ok(),
    ]

    has_errors = doctor.has_errors(results)

    assert has_errors is True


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

    assert results[0].details == ["AssertionError"]
