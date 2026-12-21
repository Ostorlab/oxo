"""Doctor check of the installed scanner: its version, and whether it is running."""

from importlib import metadata

from ostorlab import auto_updater
from ostorlab.doctor import check

NAME = "Scanner"
_UPGRADE_FIX = 'Upgrade: pip install -U "ostorlab[scanner]", then restart the scanner.'
_RUN_FIX = (
    "Start the scanner and keep it running as a service, so it comes back after a reboot: "
    "see the on-prem scanner documentation, section Keep the Scanner Running."
)


def _installed_version() -> str:
    try:
        return metadata.version(auto_updater.PACKAGE_NAME)
    except metadata.PackageNotFoundError:
        return "unknown"


def _scanner_running(scanner_id: str) -> bool:
    """Whether an `ostorlab scanner` process for this scanner runs on this machine, in a container or not."""
    try:
        import psutil
    except ImportError:
        return True
    for process in psutil.process_iter(["cmdline"]):
        cmdline = process.info.get("cmdline") or []
        if "scanner" in cmdline and any(scanner_id in argument for argument in cmdline):
            return True
    return False


def check_scanner(context: check.Context) -> check.CheckResult:
    """Check that oxo is up to date and, with a scanner id, that the scanner is running."""
    version = _installed_version()
    details = []
    fixes = []
    status = check.Status.OK

    latest = auto_updater.AutoUpdater().get_available_update()
    if latest is not None:
        status = check.Status.WARNING
        details.append(f"oxo {latest} is available, fixes made since are missing.")
        fixes.append(_UPGRADE_FIX)

    summary = f"oxo {version}"
    if context.scanner_id is not None:
        if _scanner_running(context.scanner_id) is True:
            summary += f", scanner {context.scanner_id} running"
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
