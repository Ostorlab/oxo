"""Run the doctor checks and collect their results."""

import logging
import sys
from collections.abc import Sequence

from ostorlab.doctor import account_check
from ostorlab.doctor import check
from ostorlab.doctor import container_network_check
from ostorlab.doctor import disk_check
from ostorlab.doctor import docker_check
from ostorlab.doctor import host_size_check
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
]


def _get_display_name(run_check: check.Check) -> str:
    """The name the check reports under, e.g. Host size, from the NAME of its module."""
    module = sys.modules.get(getattr(run_check, "__module__", ""))
    name = getattr(module, "NAME", None)
    if isinstance(name, str) is True:
        return str(name)
    return str(getattr(run_check, "__name__", type(run_check).__name__))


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
        name = _get_display_name(run_check)
        try:
            result = run_check(context)
            if result is not None:
                results.append(result)
        # A broken check must not hide the results of the others.
        except Exception as e:
            # Debug only: the root logger writes to stdout, where a traceback would break the --json output.
            logger.debug("Doctor check %s crashed.", name, exc_info=True)
            # e.g. AssertionError() or KeyError() carry no message.
            reason = f"{type(e).__name__} {e}".strip()
            results.append(
                check.CheckResult(
                    name=name,
                    status=check.Status.ERROR,
                    summary=f"could not run: {reason}",
                    fix="Run oxo -d scanner doctor --api-key <key> --scanner-id <id>. Remove credentials and private URLs from the output before sharing it with Ostorlab support.",
                )
            )
    return results
