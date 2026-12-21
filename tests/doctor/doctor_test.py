"""Unit tests for running the doctor checks."""

from ostorlab.doctor import check
from ostorlab.doctor import doctor


def _ok() -> check.CheckResult:
    return check.CheckResult(name="Disk", status=check.Status.OK, summary="fine")


def _crash() -> check.CheckResult:
    raise RuntimeError("boom")


def testRunChecks_whenOneCheckCrashes_reportsItAsErrorAndRunsTheOthers() -> None:
    checks = [_crash, _ok]

    results = doctor.run_checks(checks)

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
