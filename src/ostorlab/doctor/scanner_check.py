"""Doctor check of the installed scanner: its version, and whether it is running."""

from importlib import metadata

import psutil

from ostorlab import auto_updater
from ostorlab.doctor import check
from ostorlab.doctor import network

NAME = "Scanner"
_UPGRADE_FIX = 'Upgrade: pip install -U "ostorlab[scanner]", then restart the scanner.'
_IMAGE_UPGRADE_FIX = (
    "Upgrade: pull the latest ostorlab/oxo image, then restart the scanner container."
)
_RUN_FIX = (
    "Start the scanner and keep it running as a service, so it comes back after a reboot: "
    "https://docs.ostorlab.co/onprem_scanner/#keep-the-scanner-running"
)
_IN_CONTAINER_FIX = (
    "To check that the scanner runs, run the doctor on the machine, "
    "or in the scanner's container: docker exec <container> oxo scanner doctor --api-key <api-key> --scanner-id <scanner-id>."
)


def _get_installed_version() -> str:
    try:
        return metadata.version(auto_updater.PACKAGE_NAME)
    except metadata.PackageNotFoundError:
        return "unknown"


def _is_scanner_running(scanner_id: str) -> bool:
    """Whether an `ostorlab scanner` process for this scanner is visible from here.

    On the machine, this sees the scanner in a container or not. In a container, only the container's processes.
    """
    if len(scanner_id) == 0:
        return False
    for process in psutil.process_iter(["cmdline"]):
        cmdline = process.info.get("cmdline") or []
        if "scanner" not in cmdline:
            continue
        # `oxo scanner doctor --scanner-id <id>` carries the id too, it is not the scanner.
        scanner_index = cmdline.index("scanner")
        if cmdline[scanner_index + 1 : scanner_index + 2] == ["doctor"]:
            continue
        if _has_scanner_id(cmdline, scanner_id) is True:
            return True
    return False


def _has_scanner_id(cmdline: list[str], scanner_id: str) -> bool:
    """Whether the command line passes exactly this scanner id, as --scanner-id=<id> or --scanner-id <id>."""
    for index, argument in enumerate(cmdline):
        if argument == f"--scanner-id={scanner_id}":
            return True
        if (
            argument == "--scanner-id"
            and index + 1 < len(cmdline)
            and cmdline[index + 1] == scanner_id
        ):
            return True
    return False


_PYPI_FIX = (
    "Allow HTTPS to pypi.org from this machine, or compare the oxo version by hand: "
    "pip index versions ostorlab."
)


def check_scanner(context: check.Context) -> check.CheckResult:
    """Check that oxo is up to date and, with a scanner id, that the scanner is running."""
    version = _get_installed_version()
    details = []
    fixes = []
    status = check.Status.OK

    updater = auto_updater.AutoUpdater()
    latest = updater.get_available_update()
    if latest is None and updater.pypi_unreachable is True:
        status = check.Status.WARNING
        details.append("could not check PyPI for a newer oxo version")
        fixes.append(_PYPI_FIX)
    if latest is not None:
        status = check.Status.WARNING
        details.append(f"oxo {latest} is available, fixes made since are missing.")
        if updater.is_running_in_official_docker_image() is True:
            fixes.append(_IMAGE_UPGRADE_FIX)
        else:
            fixes.append(_UPGRADE_FIX)

    # The oxo running the doctor: a scanner in another container, or not restarted since an upgrade, can run another.
    summary = f"oxo {version} installed here"
    if context.scanner_id is not None:
        if _is_scanner_running(context.scanner_id) is True:
            summary += f", scanner {context.scanner_id} running"
        elif network.is_in_container() is True:
            # A container only sees its own processes: a scanner in another one, or on the machine, is invisible.
            status = check.Status.WARNING
            summary += f", scanner {context.scanner_id} not checked from this container"
            fixes.append(_IN_CONTAINER_FIX)
        else:
            status = check.Status.WARNING
            summary += f", scanner {context.scanner_id} not running on this machine"
            fixes.append(_RUN_FIX)

    return check.CheckResult(
        name=NAME,
        status=status,
        summary=summary,
        details=details,
        fix=" ".join(fixes) if len(fixes) > 0 else None,
    )
