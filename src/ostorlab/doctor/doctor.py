"""Run the doctor checks and collect their results."""

import logging
from collections.abc import Sequence

from ostorlab.doctor import check
from ostorlab.doctor import docker_check

logger = logging.getLogger(__name__)

DEFAULT_CHECKS: list[check.Check] = [docker_check.check_docker]


def run_checks(checks: Sequence[check.Check] | None = None) -> list[check.CheckResult]:
    """Run the checks one by one.

    A check that crashes is reported as an error instead of stopping the other checks.
    """
    if checks is None:
        checks = DEFAULT_CHECKS
    results = []
    for run_check in checks:
        try:
            results.append(run_check())
        # A broken check must not hide the results of the others.
        except Exception as e:
            logger.exception("Doctor check %s crashed.", run_check.__name__)
            results.append(
                check.CheckResult(
                    name=run_check.__name__,
                    status=check.Status.ERROR,
                    summary="the check could not run",
                    details=[str(e)],
                )
            )
    return results


def has_errors(results: Sequence[check.CheckResult]) -> bool:
    """Whether at least one check found a problem that blocks scans."""
    return any(result.status == check.Status.ERROR for result in results)
