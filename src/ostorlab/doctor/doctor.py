"""Run the doctor checks and collect their results."""

import logging
from collections.abc import Sequence

from ostorlab.doctor import account_check
from ostorlab.doctor import check
from ostorlab.doctor import container_network_check
from ostorlab.doctor import disk_check
from ostorlab.doctor import docker_check
from ostorlab.doctor import host_size_check
from ostorlab.doctor import logs_check
from ostorlab.doctor import ostorlab_services_check
from ostorlab.doctor import scanner_check

logger = logging.getLogger(__name__)

DEFAULT_CHECKS: list[check.Check] = [
    scanner_check.check_scanner,
    account_check.check_account,
    docker_check.check_docker,
    disk_check.check_disk,
    host_size_check.check_host_size,
    ostorlab_services_check.check_ostorlab_services,
    container_network_check.check_container_network,
    logs_check.check_logs,
]


def run_checks(
    context: check.Context | None = None,
    checks: Sequence[check.Check] | None = None,
) -> list[check.CheckResult]:
    """Run the checks one by one.

    A check that crashes is reported as an error instead of stopping the other checks. Checks that do not apply
    to this machine are left out.
    """
    if context is None:
        context = check.Context()
    if checks is None:
        checks = DEFAULT_CHECKS
    results = []
    for run_check in checks:
        name = getattr(run_check, "__name__", type(run_check).__name__)
        try:
            result = run_check(context)
            if result is not None:
                results.append(result)
        # A broken check must not hide the results of the others.
        except Exception as e:
            logger.exception("Doctor check %s crashed.", name)
            message = str(e)
            if len(message) == 0:
                # e.g. AssertionError() or KeyError() carry no message.
                message = type(e).__name__
            results.append(
                check.CheckResult(
                    name=name,
                    status=check.Status.ERROR,
                    summary="the check could not run",
                    details=[message],
                )
            )
    return results


def has_errors(results: Sequence[check.CheckResult]) -> bool:
    """Whether at least one check found a problem that blocks scans."""
    return any(result.status == check.Status.ERROR for result in results)
