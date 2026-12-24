"""Doctor check of the CPUs and memory available to run the agents of a scan."""

import math

import psutil

from ostorlab.doctor import check
from ostorlab.doctor import network

NAME = "Host size"
GIB = 1024**3
RECOMMENDED_CPUS = 8
RECOMMENDED_MEMORY_GIB = 32
# The kernel and firmware keep part of the memory: a 32 GB machine reports about 31 GB.
MEMORY_MARGIN = 0.9
# Compared in whole GB, the number the client sees: 32 * 0.9 = 28.8, so 29 GB and more is OK.
MIN_MEMORY_GIB = math.ceil(RECOMMENDED_MEMORY_GIB * MEMORY_MARGIN)
_FIX = (
    f"Use a machine with at least {RECOMMENDED_CPUS} CPUs and {RECOMMENDED_MEMORY_GIB} GB of memory. "
    "Smaller machines work but run fewer agents at a time, so scans take longer."
)


def check_host_size(context: check.Context) -> check.CheckResult:
    """Warn when the machine is smaller than recommended. Never blocks scans."""
    try:
        cpus = psutil.cpu_count() or 0
        memory = psutil.virtual_memory().total
    except (psutil.Error, OSError, NotImplementedError) as e:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="could not read the CPUs and memory",
            details=[network.describe(e)],
            fix="Check the CPUs and memory of the machine by hand: nproc and free -h.",
        )
    # Truncated like the disk check: rounding up would show 29 GB for 28.6 GB, a warning that looks wrong.
    memory_gib = memory // GIB
    summary = f"{cpus} CPUs, {memory_gib} GB of memory"
    details = []
    if cpus < RECOMMENDED_CPUS:
        details.append(f"{cpus} CPUs, {RECOMMENDED_CPUS} recommended.")
    if memory_gib < MIN_MEMORY_GIB:
        details.append(
            f"{memory_gib} GB of memory, {RECOMMENDED_MEMORY_GIB} GB recommended."
        )
    if len(details) > 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary=summary,
            details=details,
            fix=_FIX,
        )
    return check.CheckResult(name=NAME, status=check.Status.OK, summary=summary)
