"""Doctor check of the CPUs and memory available to run the agents of a scan."""

from ostorlab.doctor import check

NAME = "Host size"
GIB = 1024**3
RECOMMENDED_CPUS = 8
RECOMMENDED_MEMORY_GIB = 32
_FIX = (
    f"Use a machine with at least {RECOMMENDED_CPUS} CPUs and {RECOMMENDED_MEMORY_GIB} GB of memory. "
    "Smaller machines work but run fewer agents at a time, so scans take longer."
)


def check_host_size(context: check.Context) -> check.CheckResult:
    """Warn when the machine is smaller than recommended. Never blocks scans."""
    try:
        import psutil
    except ImportError:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="could not read the CPUs and memory",
            fix='Install the scanner dependencies: pip install "ostorlab[scanner]"',
        )

    cpus = psutil.cpu_count() or 0
    memory_gib = round(psutil.virtual_memory().total / GIB)
    summary = f"{cpus} CPUs, {memory_gib} GB of memory"
    details = []
    if cpus < RECOMMENDED_CPUS:
        details.append(f"{cpus} CPUs, {RECOMMENDED_CPUS} recommended.")
    if memory_gib < RECOMMENDED_MEMORY_GIB:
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
